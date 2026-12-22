"use client";

import { useEffect, useId, useRef } from "react";
import { Button } from "./Button";

/**
 * Modal confirm built on the native <dialog>: showModal() makes the rest of the page inert
 * (focus stays inside), Escape fires `cancel`, and focus goes back to the element that opened
 * it. Focus starts on Cancel, so a stray Enter never takes an action.
 */
export function ConfirmDialog({
  open,
  title,
  body,
  confirmLabel,
  tone = "ops",
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  body: string;
  confirmLabel: string;
  tone?: "ops" | "secondary";
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const cancelRef = useRef<HTMLButtonElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  const titleId = useId();
  const bodyId = useId();

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) {
      opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      d.showModal();
      cancelRef.current?.focus();
    } else if (!open && d.open) {
      d.close();
      opener.current?.focus({ preventScroll: true });
    }
  }, [open]);

  return (
    <dialog
      ref={ref}
      className="dialog"
      aria-labelledby={titleId}
      aria-describedby={bodyId}
      onCancel={(e) => {
        e.preventDefault(); // keep React in charge of `open`
        onCancel();
      }}
      onClick={(e) => {
        // A click on the backdrop (the dialog element itself, outside the panel) cancels.
        if (e.target === ref.current) onCancel();
      }}
    >
      <div className="dialog__panel">
        <h2 id={titleId} className="dialog__title">
          {title}
        </h2>
        <p id={bodyId} className="dialog__body">
          {body}
        </p>
        <div className="dialog__actions">
          <Button variant="quiet" ref={cancelRef} onClick={onCancel}>
            Cancel
          </Button>
          <Button variant={tone} onClick={onConfirm}>
            {confirmLabel}
          </Button>
        </div>
      </div>
    </dialog>
  );
}
