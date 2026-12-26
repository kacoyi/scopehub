import type { ReactNode, Ref } from 'react';
import { t } from './i18n';
import { WorkspaceIcon } from './workspace-icons';

export function WorkspaceSidebar({ ref, children, open, pending, onOpen, onClose }: {
  ref?: Ref<HTMLElement>;
  children?: ReactNode;
  open: boolean;
  pending?: boolean;
  onOpen: (opener: HTMLButtonElement) => void;
  onClose: () => void;
}) {
  const label = t('AI conversation');
  return <nav className="side-tools" aria-label={t('Workspace panels')} ref={ref}>
    {children}
    <button type="button" className="icon-button conversation-toggle" title={label} aria-label={label}
      aria-expanded={open} aria-pressed={open} aria-controls={open ? 'ai-conversation' : undefined}
      disabled={!open && pending} onClick={event => open ? onClose() : onOpen(event.currentTarget)}>
      <WorkspaceIcon name="conversation" />
    </button>
  </nav>;
}
