import { CircleAlert, CircleCheck, Info, X } from "lucide-react";
import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from "react";

type Kind = "success" | "error" | "info";

interface Toast {
  id: number;
  kind: Kind;
  message: ReactNode;
  action?: { label: string; onClick: () => void };
}

interface ToastApi {
  show: (message: ReactNode, opts?: { kind?: Kind; action?: Toast["action"]; duration?: number }) => number;
  dismiss: (id: number) => void;
}

const ToastContext = createContext<ToastApi>({ show: () => 0, dismiss: () => undefined });

/** Short notices in the bottom corner: errors, confirmations, undo. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const seq = useRef(0);

  const dismiss = useCallback((id: number) => setToasts((t) => t.filter((x) => x.id !== id)), []);
  const show = useCallback<ToastApi["show"]>(
    (message, opts = {}) => {
      const id = ++seq.current;
      setToasts((t) => [...t.slice(-3), { id, kind: opts.kind ?? "info", message, action: opts.action }]);
      window.setTimeout(() => dismiss(id), opts.duration ?? (opts.kind === "error" ? 7000 : 4000));
      return id;
    },
    [dismiss],
  );

  const icon = {
    success: <CircleCheck size={16} className="text-ok" />,
    error: <CircleAlert size={16} className="text-danger" />,
    info: <Info size={16} className="text-info" />,
  };

  return (
    <ToastContext value={{ show, dismiss }}>
      {children}
      <div className="pointer-events-none fixed right-4 bottom-4 z-[60] flex w-[min(380px,calc(100vw-2rem))] flex-col gap-2" aria-live="polite">
        {toasts.map((t) => (
          <div
            key={t.id}
            role={t.kind === "error" ? "alert" : "status"}
            className="pointer-events-auto flex animate-rise-in items-start gap-2.5 rounded-xl border border-border-strong bg-surface-1 px-3.5 py-3 text-[15px] text-fg shadow-[var(--shadow-pop)]"
          >
            <span className="mt-px">{icon[t.kind]}</span>
            <div className="min-w-0 flex-1 break-words">{t.message}</div>
            {t.action && (
              <button
                type="button"
                className="shrink-0 rounded-md px-1.5 text-[15px] font-medium text-accent-fg hover:bg-accent-soft"
                onClick={() => {
                  t.action!.onClick();
                  dismiss(t.id);
                }}
              >
                {t.action.label}
              </button>
            )}
            <button type="button" className="shrink-0 text-fg-subtle hover:text-fg" onClick={() => dismiss(t.id)} aria-label="Dismiss">
              <X size={14} />
            </button>
          </div>
        ))}
      </div>
    </ToastContext>
  );
}

export const useToast = () => useContext(ToastContext);
