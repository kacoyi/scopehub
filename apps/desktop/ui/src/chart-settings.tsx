import { useId, useLayoutEffect, useRef, useState } from 'react';
import { isTauri } from '@tauri-apps/api/core';
import { LocalApiSettings } from './local-api-settings';
import { t } from './i18n';
import { WorkspaceIcon } from './workspace-icons';
import type { LocalSourceActions } from './workspace-panels';

export function ChartSettings({ localActions }: {
  localActions: LocalSourceActions | undefined;
}) {
  const trigger = useRef<HTMLButtonElement>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const folder = useRef<HTMLButtonElement>(null);
  const location = useRef<HTMLButtonElement>(null);
  const apiEntry = useRef<HTMLButtonElement>(null);
  const heading = useId();
  const category = useId();
  const [apiOpen, setApiOpen] = useState(false);
  const choosing = localActions?.choosing ?? false;

  useLayoutEffect(() => {
    if (dialog.current?.open) (apiOpen ? location.current : apiEntry.current)?.focus();
  }, [apiOpen]);

  async function choose() {
    if (!localActions || choosing || !trigger.current) return;
    if (await localActions.choose(trigger.current)) dialog.current?.close();
    else folder.current?.focus();
  }

  function openSettings() {
    dialog.current?.showModal();
    (folder.current ?? location.current)?.focus();
  }

  return <>
    <button type="button" ref={trigger} className="icon-button" aria-haspopup="dialog"
      aria-label={t('Settings')} title={t('Settings')} onClick={openSettings}>
      <WorkspaceIcon name="settings" />
    </button>
    <dialog ref={dialog} className="symbol-dialog workspace-dialog chart-settings"
      aria-labelledby={heading} onCancel={event => { if (choosing) event.preventDefault(); }}
      onClose={event => {
        if (event.currentTarget.open) return;
        setApiOpen(false);
        trigger.current?.focus({ preventScroll: true });
      }}>
      <div className="dialog-heading">
        <h2 id={heading}>{t('Settings')}</h2>
        <button type="button" className="icon-button" aria-label={t('Close')} disabled={choosing}
          onClick={() => dialog.current?.close()}><WorkspaceIcon name="close" /></button>
      </div>
      <div className="chart-settings-body">
        <nav className="settings-nav" aria-labelledby={category}>
          <span id={category}><WorkspaceIcon name="database" />{t('Data sources')}</span>
          <button type="button" ref={location} aria-current={apiOpen ? undefined : 'page'} disabled={choosing}
            onClick={() => { if (apiOpen) setApiOpen(false); else folder.current?.focus(); }}>
            {t('My data sources')}
          </button>
        </nav>
        <div className="settings-content">
          {apiOpen ? <LocalApiSettings /> : <>
            <h3>{t('Local CSV folder')}</h3>
            {localActions ? <>
              {localActions.folderName !== undefined && <strong className="csv-folder-name">{localActions.folderName}</strong>}
              <p role="status">{choosing ? t('Waiting for folder selection…') : localActions.resume
                ? t('Folder available in this session') : t('No CSV folder selected')}</p>
              <div className="local-source-actions">
                <button type="button" ref={folder} className="primary" aria-disabled={choosing} onClick={() => void choose()}>
                  {t('Choose local CSV folder')}
                </button>
                {localActions.resume && <button type="button" className="secondary-button" disabled={choosing} onClick={() => {
                  if (!trigger.current) return;
                  dialog.current?.close();
                  localActions.resume?.(trigger.current);
                }}>{t('Resume CSV review')}</button>}
                {localActions.error && <p role="alert">{localActions.error}</p>}
              </div>
            </> : <p>{t('Local CSV selection is available in the desktop app.')}</p>}
            {isTauri() && <div className="settings-api-entry">
              <button type="button" ref={apiEntry} disabled={choosing} onClick={() => setApiOpen(true)}>
                {t('Local API connection')}<WorkspaceIcon name="arrow" />
              </button>
            </div>}
          </>}
        </div>
      </div>
    </dialog>
  </>;
}
