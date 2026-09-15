import { useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { CloseIcon } from './Icons';

/** Bottom sheet on phones, centred dialog on wider screens. */
export function Modal({ open, title, description, onClose, children, footer }) {
  const sheetRef = useRef(null);

  // Opening is the only thing that should move focus or lock the page. Keeping
  // this on `open` alone matters: an inline `onClose` changes identity on every
  // parent render, and a modal whose fields live in that same parent would then
  // re-run this between two keystrokes and drag focus back to the close button.
  useEffect(() => {
    if (!open) return undefined;
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    sheetRef.current?.querySelector('input, select, textarea, button')?.focus();
    return () => {
      document.body.style.overflow = previous;
    };
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    const onKeyDown = (event) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  return createPortal(
    <div className="overlay" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <div className="sheet" role="dialog" aria-modal="true" aria-label={title} ref={sheetRef}>
        <div className="sheet-head">
          <div>
            <h2>{title}</h2>
            {description && <p className="faint" style={{ marginTop: 3 }}>{description}</p>}
          </div>
          <button className="btn btn-ghost btn-sm" onClick={onClose} aria-label="Close">
            <CloseIcon style={{ width: 18, height: 18 }} />
          </button>
        </div>
        {children}
        {footer && <div style={{ marginTop: 16 }}>{footer}</div>}
      </div>
    </div>,
    document.body,
  );
}
