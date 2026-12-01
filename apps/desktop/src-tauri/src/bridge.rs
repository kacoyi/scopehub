#[cfg(any(scopehub_desktop_host, test))]
use std::sync::Mutex as SyncMutex;
use std::{
    future::Future,
    path::{Path, PathBuf},
    sync::atomic::Ordering,
    time::Duration,
};

use scopehub_application::{
    AI_TEXT_CONNECTION, Actor, INDICATOR_CONFIRMATION, LIST_LOCAL_FOLDER_REVISIONS,
    LIST_LOCAL_IMPORT_REVISIONS, LOAD_LOCAL_IMPORT_MAPPING, LOCAL_API_CONNECTION,
    LOCAL_WORKSPACE_OPERATIONS, LocalApiAdmission, MarketRegistry,
    PREPARE_LOCAL_FOLDER_PUBLICATION, PREVIEW_LOCAL_FOLDER_REFRESH, PREVIEW_LOCAL_IMPORT,
    PUBLISH_LOCAL_FOLDER_REFRESH, PUBLISH_LOCAL_IMPORT, READ_LOCAL_FOLDER_REVISION,
    READ_LOCAL_FOLDER_SOURCE_ROW, READ_LOCAL_IMPORT_REVISION, READ_LOCAL_IMPORT_SOURCE_ROW,
    REVOKE_LOCAL_FOLDER_REVISION, REVOKE_LOCAL_IMPORT_REVISION, RUN_INDICATOR_PREVIEW,
    SAVE_LOCAL_IMPORT_MAPPING, SELECT_EVIDENCE, TextModelProvider, TextModelWork, failure,
    is_sample_evidence_selection, is_sample_indicator_preview,
};
#[cfg(any(scopehub_desktop_host, test))]
use scopehub_application::{MarketLifecycle, MarketPort};
use scopehub_domain::{
    protocol::{Error, ErrorCode},
    wire::indicator_timeout,
};
use scopehub_platform::local_folder::LocalFolderHost;
use scopehub_platform::model_credentials::OpenAiCredentials;
use scopehub_worker_host::market::{MarketWorker, WorkerConfig};
use scopehub_worker_host::text_model;
use serde_json::Value;
#[cfg(scopehub_desktop_host)]
use tauri::ipc::Channel;
use tokio::sync::Mutex;
#[cfg(any(scopehub_desktop_host, test))]
use tokio::sync::{MutexGuard, oneshot};
#[cfg(scopehub_desktop_host)]
use {scopehub_worker_host::market::run_subscription, serde_json::json};

use crate::{
    local_import::LocalImport,
    workspace::{WorkspaceBridge, credential_failure},
};

pub struct State {
    reads: Mutex<MarketRegistry<MarketWorker>>,
    local_import: LocalImport,
    workspace: WorkspaceBridge,
    local_api_trial: Mutex<()>,
    trusted_jobs: Mutex<tokio::task::JoinSet<()>>,
    #[cfg(any(scopehub_desktop_host, test))]
    replay: Mutex<()>,
    #[cfg(any(scopehub_desktop_host, test))]
    cancellation: SyncMutex<Cancellation>,
}

#[cfg(any(scopehub_desktop_host, test))]
#[derive(Default)]
struct Cancellation {
    closing: bool,
    active: Option<(ReplayTask, oneshot::Sender<()>)>,
}

#[cfg(any(scopehub_desktop_host, test))]
#[derive(PartialEq, Eq)]
enum ReplayTask {
    Preparation(String),
    Subscription(String),
}

#[cfg(any(scopehub_desktop_host, test))]
struct ReplaySlot<'a> {
    _lock: MutexGuard<'a, ()>,
    cancellation: &'a SyncMutex<Cancellation>,
}

#[cfg(any(scopehub_desktop_host, test))]
impl Drop for ReplaySlot<'_> {
    fn drop(&mut self) {
        // Clear the sender before releasing admission for the next request.
        self.cancellation.lock().expect("cancellation state").active = None;
    }
}

fn development_config() -> Option<WorkerConfig> {
    // Never ship a release executable that searches for development Python.
    // Bundled worker discovery and clean-machine acceptance belong to M5.
    #[cfg(debug_assertions)]
    return Some(WorkerConfig::development(
        &std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../.."),
    ));
    #[cfg(not(debug_assertions))]
    None
}

fn development_indicator_config() -> Option<WorkerConfig> {
    development_config().map(|mut config| {
        config.deadline = indicator_timeout();
        config
    })
}

#[cfg(all(test, debug_assertions))]
#[test]
fn development_indicator_and_market_use_their_own_deadlines() {
    let market = development_config().unwrap();
    let indicator = development_indicator_config().unwrap();
    assert_eq!(market.deadline, Duration::from_secs(5));
    assert_eq!(indicator.deadline, Duration::from_secs(10));
    assert_eq!(indicator.python, market.python);
}

/// Selects the local workspace for the source development launcher.
pub fn development_workspace_enabled(setting: Option<&std::ffi::OsStr>) -> bool {
    cfg!(debug_assertions)
        && match setting {
            Some(value) => value == std::ffi::OsStr::new("1"),
            None => cfg!(all(target_os = "linux", feature = "ubuntu-desktop")),
        }
}

pub fn state() -> State {
    state_with_local_profile(None)
}

/// Only the native desktop launcher supplies the trusted local app-data root.
pub fn state_with_local_profile(app_local_data: Option<&Path>) -> State {
    state_with_profile(app_local_data, false)
}

/// The native launcher explicitly opts this session into private workspace actions.
pub fn state_with_development_workspace(app_local_data: Option<&Path>) -> State {
    state_with_profile(app_local_data, true)
}

fn state_with_profile(app_local_data: Option<&Path>, enable_workspace: bool) -> State {
    State {
        reads: Mutex::new(MarketRegistry::new(MarketWorker::new(development_config()))),
        local_import: LocalImport::new(development_config()),
        workspace: WorkspaceBridge::local(
            app_local_data,
            enable_workspace && cfg!(debug_assertions),
        ),
        local_api_trial: Mutex::new(()),
        trusted_jobs: Mutex::new(tokio::task::JoinSet::new()),
        #[cfg(any(scopehub_desktop_host, test))]
        replay: Mutex::new(()),
        #[cfg(any(scopehub_desktop_host, test))]
        cancellation: SyncMutex::default(),
    }
}

impl State {
    #[cfg(feature = "portable-test-bridge")]
    pub async fn execute_test_window_operation(
        &self,
        operation: Option<&str>,
        payload: Value,
        request_id: Option<&str>,
    ) -> Result<Value, Error> {
        self.execute("main", operation, payload, request_id).await
    }

    async fn execute(
        &self,
        window_label: &str,
        operation: Option<&str>,
        payload: Value,
        request_id: Option<&str>,
    ) -> Result<Value, Error> {
        authorize_window(window_label)?;
        match operation {
            None => self.workspace.dispatch(operation, payload).await,
            Some(LOCAL_API_CONNECTION) => match self.workspace.local_api_connection(payload).await?
            {
                LocalApiAdmission::Complete(result) => Ok(result),
                LocalApiAdmission::Trial(trial) => {
                    let _permit = self
                        .local_api_trial
                        .try_lock()
                        .map_err(|_| failure(ErrorCode::BUSY))?;
                    let sample = scopehub_worker_host::read_local_api_sample(&trial).await?;
                    self.workspace.complete_local_api_trial(trial, sample).await
                }
            },
            Some(AI_TEXT_CONNECTION) => {
                // Serialize job registration with shutdown. The worker never
                // holds the SQLite admission slot while awaiting the network.
                let mut jobs = self.trusted_jobs.lock().await;
                let (reply, work) = self.workspace.dispatch_text_connection(payload).await?;
                if let Some((profile_id, work)) = work {
                    while jobs.try_join_next().is_some() {}
                    let credentials = self.workspace.openai_credentials();
                    jobs.spawn(async move {
                        let response = complete_text_work(&work, &credentials, &profile_id).await;
                        work.finish(response);
                    });
                }
                Ok(reply)
            }
            Some(INDICATOR_CONFIRMATION) if payload["operation"] == INDICATOR_CONFIRMATION => {
                let (reply, approved) = self.workspace.dispatch_indicator_decision(payload).await?;
                if let Some(work) = approved {
                    let workspace = self.workspace.clone();
                    let mut jobs = self.trusted_jobs.lock().await;
                    while jobs.try_join_next().is_some() {}
                    jobs.spawn(async move {
                        let task = work.request.task_id.clone();
                        let response = if let Some(config) = development_indicator_config() {
                            scopehub_worker_host::indicator::compute(
                                &config,
                                &work.request,
                                async {
                                    while !work.cancelled.load(Ordering::Acquire) {
                                        tokio::time::sleep(Duration::from_millis(25)).await;
                                    }
                                },
                            )
                            .await
                            .and_then(|result| {
                                serde_json::to_value(result)
                                    .map_err(|_| failure(ErrorCode::OUTPUTINVALID))
                            })
                        } else {
                            Err(failure(ErrorCode::PROVIDERNOTCONFIGURED))
                        };
                        let _ = workspace.finish_trusted_python(task, response).await;
                    });
                }
                Ok(reply)
            }
            Some(SELECT_EVIDENCE) if is_sample_evidence_selection(&payload) => {
                let request = payload.clone();
                self.workspace
                    .dispatch_sample_selection(payload, async {
                        let mut market = self
                            .reads
                            .try_lock()
                            .map_err(|_| failure(ErrorCode::BUSY))?;
                        market.read_sample_evidence_history(&request).await
                    })
                    .await
            }
            Some(RUN_INDICATOR_PREVIEW) if is_sample_indicator_preview(&payload) => {
                let request = payload.clone();
                self.workspace
                    .dispatch_sample_preview(payload, async {
                        let mut market = self
                            .reads
                            .try_lock()
                            .map_err(|_| failure(ErrorCode::BUSY))?;
                        market.read_sample_indicator_history(request).await
                    })
                    .await
            }
            Some(name) if LOCAL_WORKSPACE_OPERATIONS.contains(&name) => {
                self.workspace.dispatch(operation, payload).await
            }
            Some(name) => {
                self.execute_local_operation(name, payload, request_id)
                    .await
            }
        }
    }

    #[cfg(any(scopehub_desktop_host, test))]
    async fn configure_openai_credential(
        &self,
        window_label: &str,
        action: String,
        secret: Option<String>,
    ) -> Result<Value, Error> {
        authorize_window(window_label)?;
        self.workspace
            .configure_openai_credential(action, secret)
            .await
    }

    /// Native launcher/picker entry. Webview operation payloads have no access
    /// to directory adoption or this host instance.
    pub fn local_folders(&self) -> &LocalFolderHost {
        &self.local_import.folders
    }

    pub fn cancel_local_import(&self, request_id: &str) {
        self.local_import.cancel(request_id);
    }

    /// The Rust host supplies the picker. WebView callers receive catalog metadata.
    pub async fn choose_local_csv_folder<F>(
        &self,
        pick: impl FnOnce() -> F,
    ) -> Result<Option<Value>, Error>
    where
        F: Future<Output = Option<PathBuf>>,
    {
        self.local_import.choose_folder(pick).await
    }

    pub async fn execute_local_operation(
        &self,
        operation: &str,
        payload: Value,
        request_id: Option<&str>,
    ) -> Result<Value, Error> {
        match operation {
            PREVIEW_LOCAL_IMPORT => return self.local_import.preview(payload, request_id).await,
            LOAD_LOCAL_IMPORT_MAPPING => {
                return self
                    .local_import
                    .load_mapping(&self.workspace, payload, request_id)
                    .await;
            }
            SAVE_LOCAL_IMPORT_MAPPING => {
                return self
                    .local_import
                    .save_mapping(&self.workspace, payload, request_id)
                    .await;
            }
            PUBLISH_LOCAL_IMPORT => {
                return self
                    .local_import
                    .publish(&self.workspace, payload, request_id)
                    .await;
            }
            PREVIEW_LOCAL_FOLDER_REFRESH => {
                return self
                    .local_import
                    .preview_folder_refresh(&self.workspace, payload, request_id)
                    .await;
            }
            PREPARE_LOCAL_FOLDER_PUBLICATION => {
                return self
                    .local_import
                    .prepare_folder_publication(&self.workspace, payload, request_id)
                    .await;
            }
            PUBLISH_LOCAL_FOLDER_REFRESH => {
                return self
                    .local_import
                    .publish_folder_refresh(&self.workspace, payload, request_id)
                    .await;
            }
            LIST_LOCAL_FOLDER_REVISIONS => {
                self.local_import.reject_reused_request(request_id)?;
                return self.workspace.list_local_folder_revisions(payload).await;
            }
            READ_LOCAL_FOLDER_REVISION => {
                self.local_import.reject_reused_request(request_id)?;
                return self.workspace.read_local_folder_revision(payload).await;
            }
            READ_LOCAL_FOLDER_SOURCE_ROW => {
                return self
                    .local_import
                    .read_frozen_folder_source_row(&self.workspace, payload, request_id)
                    .await;
            }
            REVOKE_LOCAL_FOLDER_REVISION => {
                self.local_import.reject_reused_request(request_id)?;
                return self.workspace.revoke_local_folder_revision(payload).await;
            }
            LIST_LOCAL_IMPORT_REVISIONS => {
                self.local_import.reject_reused_request(request_id)?;
                return self.workspace.list_local_revisions(payload).await;
            }
            READ_LOCAL_IMPORT_REVISION => {
                self.local_import.reject_reused_request(request_id)?;
                return self.workspace.read_local_revision(payload).await;
            }
            READ_LOCAL_IMPORT_SOURCE_ROW => {
                return self
                    .local_import
                    .read_frozen_source_row(&self.workspace, payload, request_id)
                    .await;
            }
            REVOKE_LOCAL_IMPORT_REVISION => {
                self.local_import.reject_reused_request(request_id)?;
                return self.workspace.revoke_local_revision(payload).await;
            }
            _ => {}
        }
        // Do not create an unbounded queue of requests in the native process.
        let mut registry = self
            .reads
            .try_lock()
            .map_err(|_| failure(ErrorCode::BUSY))?;
        registry.execute(Actor::LocalUser, operation, payload).await
    }

    #[cfg(any(scopehub_desktop_host, test))]
    fn begin_replay(
        &self,
        task: ReplayTask,
    ) -> Result<(ReplaySlot<'_>, oneshot::Receiver<()>), Error> {
        let id = match &task {
            ReplayTask::Preparation(id) | ReplayTask::Subscription(id) => id,
        };
        if id.len() != 36 {
            return Err(failure(ErrorCode::INVALIDARGUMENT));
        }
        let lock = self
            .replay
            .try_lock()
            .map_err(|_| failure(ErrorCode::BUSY))?;
        let mut cancellation = self.cancellation.lock().expect("cancellation state");
        if cancellation.closing {
            return Err(failure(ErrorCode::CANCELLED));
        }
        let (send, receive) = oneshot::channel();
        cancellation.active = Some((task, send));
        Ok((
            ReplaySlot {
                _lock: lock,
                cancellation: &self.cancellation,
            },
            receive,
        ))
    }

    #[cfg(any(scopehub_desktop_host, test))]
    fn cancel_replay(&self, task: ReplayTask) {
        let mut cancellation = self.cancellation.lock().expect("cancellation state");
        if let Some((_, send)) = cancellation.active.take_if(|(active, _)| *active == task) {
            let _ = send.send(());
        }
    }

    #[cfg(any(scopehub_desktop_host, test))]
    async fn prepare<P: MarketPort + MarketLifecycle>(
        &self,
        id: String,
        payload: Value,
        mut registry: MarketRegistry<P>,
        started: impl FnOnce() -> Result<(), Error>,
    ) -> Result<Value, Error> {
        if payload["include_stream_position"] != true
            || payload["page_size"] != 1
            || !payload["snapshot"].is_object()
            || payload.get("cursor").is_some()
        {
            return Err(failure(ErrorCode::INVALIDARGUMENT));
        }
        let (_slot, cancelled) = self.begin_replay(ReplayTask::Preparation(id))?;
        started()?;
        let result = tokio::select! {
            biased;
            _ = cancelled => Err(failure(ErrorCode::CANCELLED)),
            result = tokio::time::timeout(Duration::from_secs(5), registry.execute(Actor::User, "market.readHistoryPage", payload)) =>
                result.unwrap_or_else(|_| Err(failure(ErrorCode::TIMEOUT))),
        };
        // A cancelled partial exchange is never reused. Keep admission through cleanup.
        let cleanup = registry.shutdown().await;
        result.and_then(|value| cleanup.map(|()| value))
    }

    pub async fn shutdown(&self) {
        self.local_import.shutdown().await;
        #[cfg(any(scopehub_desktop_host, test))]
        {
            let mut cancellation = self.cancellation.lock().expect("cancellation state");
            cancellation.closing = true;
            if let Some((_, sender)) = cancellation.active.take() {
                let _ = sender.send(());
            }
        }
        self.workspace.shutdown().await;
        while self.trusted_jobs.lock().await.join_next().await.is_some() {}
        #[cfg(any(scopehub_desktop_host, test))]
        let _replay = self.replay.lock().await;
        let _ = self.reads.lock().await.shutdown().await;
    }
}

async fn complete_text_work(
    work: &TextModelWork,
    credentials: &OpenAiCredentials,
    profile_id: &str,
) -> Result<Value, Error> {
    let cancelled = async {
        while !work.is_cancelled() {
            tokio::time::sleep(Duration::from_millis(25)).await;
        }
    };
    match work.provider() {
        TextModelProvider::Ollama => {
            let mut config =
                development_config().ok_or_else(|| failure(ErrorCode::PROVIDERNOTCONFIGURED))?;
            config.deadline = text_model::TURN_DEADLINE;
            text_model::complete(&config, work.destination(), work.request(), cancelled).await
        }
        TextModelProvider::OpenAiResponses {
            credential_revision,
        } => {
            if work.is_cancelled() {
                return Err(failure(ErrorCode::CANCELLED));
            }
            let credential = credentials
                .resolve(profile_id, &credential_revision.to_string())
                .map_err(credential_failure)?
                .ok_or_else(|| failure(ErrorCode::PROVIDERNOTCONFIGURED))?;
            text_model::complete_openai(work.request(), credential.as_bearer_token(), cancelled)
                .await
        }
    }
}

fn authorize_window(label: &str) -> Result<(), Error> {
    if label == "main" {
        Ok(())
    } else {
        Err(failure(ErrorCode::PERMISSIONDENIED))
    }
}

#[cfg(scopehub_desktop_host)]
#[tauri::command]
pub async fn configure_openai_credential(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, State>,
    action: String,
    secret: Option<String>,
) -> Result<Value, Error> {
    state
        .configure_openai_credential(window.label(), action, secret)
        .await
}

#[cfg(scopehub_desktop_host)]
#[tauri::command]
pub async fn execute_operation(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, State>,
    operation: Option<String>,
    payload: Value,
    request_id: Option<String>,
) -> Result<Value, Error> {
    state
        .execute(
            window.label(),
            operation.as_deref(),
            payload,
            request_id.as_deref(),
        )
        .await
}

#[cfg(scopehub_desktop_host)]
#[tauri::command]
pub fn cancel_local_import_preview(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, State>,
    request_id: String,
) -> Result<(), Error> {
    authorize_window(window.label())?;
    state.cancel_local_import(&request_id);
    Ok(())
}

#[cfg(scopehub_desktop_host)]
#[tauri::command]
pub async fn choose_local_csv_folder(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, State>,
    locale: Option<String>,
) -> Result<Option<Value>, Error> {
    authorize_window(window.label())?;
    let languages: Vec<Value> =
        serde_json::from_str(include_str!("../../ui/src/i18n/languages.json"))
            .expect("embedded desktop languages");
    let title = languages
        .iter()
        .find(|language| language["tag"].as_str() == Some(locale.as_deref().unwrap_or("en")))
        .and_then(|language| language["folderPickerTitle"].as_str())
        .unwrap_or("Choose local CSV folder");
    state
        .choose_local_csv_folder(|| async {
            rfd::AsyncFileDialog::new()
                .set_title(title)
                .set_parent(&window)
                .pick_folder()
                .await
                .map(|folder| folder.path().to_path_buf())
        })
        .await
}

#[cfg(scopehub_desktop_host)]
#[tauri::command]
pub async fn prepare_market_subscription(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, State>,
    preparation_id: String,
    payload: Value,
    progress: Channel<Value>,
) -> Result<Value, Error> {
    authorize_window(window.label())?;
    state
        .prepare(
            preparation_id,
            payload,
            MarketRegistry::new(MarketWorker::new(development_config())),
            || {
                progress
                    .send(json!({"started": true}))
                    .map_err(|_| failure(ErrorCode::CANCELLED))
            },
        )
        .await
}

#[cfg(scopehub_desktop_host)]
#[tauri::command]
pub fn cancel_market_preparation(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, State>,
    preparation_id: String,
) -> Result<(), Error> {
    authorize_window(window.label())?;
    state.cancel_replay(ReplayTask::Preparation(preparation_id));
    Ok(())
}

#[cfg(scopehub_desktop_host)]
#[tauri::command]
pub async fn execute_market_subscription(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, State>,
    subscription_id: String,
    payload: Value,
    progress: Channel<Value>,
) -> Result<(), Error> {
    authorize_window(window.label())?;
    let (_slot, receive) = state.begin_replay(ReplayTask::Subscription(subscription_id))?;
    let publish = |frame| {
        progress
            .send(frame)
            .map_err(|_| failure(ErrorCode::CANCELLED))
    };
    publish(json!({"started": true}))?;
    let result = run_subscription(
        development_config(),
        Actor::User,
        payload,
        async {
            let _ = receive.await;
        },
        &publish,
    )
    .await;
    // Send the terminal frame on the progress channel as well, so the
    // WebView observes it after the final bar even if invoke resolves earlier.
    publish(match result {
        Ok(result) => json!({"ok": true, "result": result}),
        Err(error) => json!({"ok": false, "error": error}),
    })
}

#[cfg(scopehub_desktop_host)]
#[tauri::command]
pub fn cancel_market_subscription(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, State>,
    subscription_id: String,
) -> Result<(), Error> {
    authorize_window(window.label())?;
    state.cancel_replay(ReplayTask::Subscription(subscription_id));
    Ok(())
}

#[cfg(test)]
#[path = "bridge_tests.rs"]
mod tests;
