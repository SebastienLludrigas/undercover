import {
  startTransition,
  useActionState,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { failure } from "./api";

/** The dashboard's own dialog to confirm an action that changes the agent or a
 * setting. Escape or Cancel closes it without doing anything. */
export function ConfirmDialog({
  open,
  title,
  confirm,
  onConfirm,
  onCancel,
  children,
}: Readonly<{
  open: boolean;
  title: string;
  confirm: string;
  onConfirm: () => void;
  onCancel: () => void;
  children: ReactNode;
}>) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);

  return (
    <dialog
      ref={ref}
      className="confirm"
      aria-labelledby={titleId}
      onClose={onCancel}
    >
      {open && (
        <>
          <h2 id={titleId}>{title}</h2>
          {children}
          <div className="actions">
            <button type="button" className="secondary" onClick={onCancel}>
              Cancel
            </button>
            <button type="button" className="primary" onClick={onConfirm}>
              {confirm}
            </button>
          </div>
        </>
      )}
    </dialog>
  );
}

/** A button whose action runs only once the handler confirms it in the dialog,
 * and that says why the action failed when it does. */
export function ConfirmedAction({
  label,
  title,
  confirm,
  className,
  disabled,
  action,
  children,
}: Readonly<{
  label: string;
  title: string;
  confirm: string;
  className: "primary" | "secondary";
  disabled: boolean;
  action: () => Promise<unknown>;
  children: ReactNode;
}>) {
  const [confirming, setConfirming] = useState(false);
  const [error, send, sending] = useActionState<
    string | null,
    () => Promise<unknown>
  >(failure, null);
  const run = () => {
    setConfirming(false);
    startTransition(() => {
      send(action);
    });
  };
  return (
    <>
      <button
        type="button"
        className={className}
        disabled={disabled || sending}
        onClick={() => {
          setConfirming(true);
        }}
      >
        {label}
      </button>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <ConfirmDialog
        open={confirming}
        title={title}
        confirm={confirm}
        onConfirm={run}
        onCancel={() => {
          setConfirming(false);
        }}
      >
        {children}
      </ConfirmDialog>
    </>
  );
}
