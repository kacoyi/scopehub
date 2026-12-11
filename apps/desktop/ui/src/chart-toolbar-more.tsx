import { useEffect, useId, useRef, useState, type ReactNode, type RefObject } from 'react';
import { t } from './i18n';

export function ChartToolbarMore({ trigger, children }: { trigger: RefObject<HTMLButtonElement | null>; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const actions = useId();
  const wrapper = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    function dismissOutside(event: PointerEvent) {
      if (event.target instanceof Node && !wrapper.current?.contains(event.target)) setOpen(false);
    }
    window.addEventListener('pointerdown', dismissOutside);
    return () => window.removeEventListener('pointerdown', dismissOutside);
  }, [open]);

  function close() {
    trigger.current?.focus();
    setOpen(false);
  }

  return <div ref={wrapper} className="chart-toolbar-more" onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
  }} onKeyDown={event => {
    if (open && event.key === 'Escape') {
      event.preventDefault();
      close();
    }
  }}>
    <button type="button" ref={trigger} className="period chart-more-trigger" aria-expanded={open} aria-controls={actions}
      onClick={() => setOpen(!open)}>{t('More')}</button>
    <div className="chart-more-actions" id={actions} role="group" aria-label={t('More chart actions')}
      onClickCapture={event => {
        // Restore focus before an action opens a dialog. Dialog controls are outside this disclosure's behavior.
        if (open && event.target instanceof Element && event.target.closest('button')?.parentElement === event.currentTarget) close();
      }}>
      {children}
    </div>
  </div>;
}
