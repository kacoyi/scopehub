#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

#[cfg(not(scopehub_desktop_host))]
compile_error!(
    "Use pnpm desktop:dev on Ubuntu or native Windows x64 to run the ScopeHub desktop host."
);
#[cfg(all(target_os = "linux", scopehub_desktop_host, not(debug_assertions)))]
compile_error!("Use native Windows x64 for ScopeHub release builds.");

#[cfg(scopehub_desktop_host)]
fn main() {
    #[cfg(windows)]
    if let Some(exit) = scopehub_persistence::run_workspace_acl_worker() {
        std::process::exit(exit);
    }
    use scopehub_desktop::bridge;
    use std::ffi::OsStr;
    use tauri::Manager;

    let development_workspace = cfg!(debug_assertions)
        && std::env::var_os("SCOPEHUB_DESKTOP_WORKSPACE_DEV").as_deref() == Some(OsStr::new("1"));
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![
            bridge::execute_operation,
            bridge::configure_openai_credential,
            bridge::execute_market_subscription,
            bridge::cancel_market_subscription,
            bridge::prepare_market_subscription,
            bridge::cancel_market_preparation,
            bridge::cancel_local_import_preview,
            bridge::choose_local_csv_folder
        ])
        .setup(move |app| {
            let local_data = app.path().app_local_data_dir().ok();
            #[cfg(target_os = "linux")]
            if let Some(path) = &local_data
                && !path.try_exists()?
            {
                // WebKit shares this parent with the private workspace. Prepare it
                // before Tauri creates it with the desktop session's umask.
                scopehub_persistence::SqliteWorkspace::prepare_profile_root(path)?;
            }
            let state = if development_workspace {
                bridge::state_with_development_workspace(local_data.as_deref())
            } else {
                bridge::state_with_local_profile(local_data.as_deref())
            };
            app.manage(state);
            let mut window = tauri::WebviewWindowBuilder::from_config(app, &app.config().app.windows[0])?
                .on_navigation(|url| {
                    let local_asset = (url.scheme() == "tauri"
                        && url.host_str() == Some("localhost"))
                        || (matches!(url.scheme(), "http" | "https")
                            && url.host_str() == Some("tauri.localhost"));
                    let dev = cfg!(debug_assertions)
                        && url.scheme() == "http"
                        && url.host_str() == Some("127.0.0.1")
                        && url.port() == Some(1420);
                    local_asset || dev
                });
            if development_workspace {
                window = window.initialization_script(r#"
                    if (window.top === window && [
                        'http://127.0.0.1:1420', 'tauri://localhost',
                        'http://tauri.localhost', 'https://tauri.localhost',
                    ].includes(window.location.origin)) {
                        Object.defineProperty(window, '__SCOPEHUB_DESKTOP_WORKSPACE__', { value: true });
                    }
                "#);
            }
            if local_data.is_some() {
                window = window.initialization_script(r#"
                    if (window.top === window && [
                        'http://127.0.0.1:1420', 'tauri://localhost',
                        'http://tauri.localhost', 'https://tauri.localhost',
                    ].includes(window.location.origin)) {
                        Object.defineProperty(window, '__SCOPEHUB_DESKTOP_TEXT_MODEL__', { value: true });
                    }
                "#);
            }
            window.build()?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("ScopeHub desktop startup failed")
        .run(|app, event| {
            if let tauri::RunEvent::Exit = event {
                let state = app.state::<bridge::State>();
                tauri::async_runtime::block_on(async {
                    state.shutdown().await;
                });
            }
        });
}
