import * as D from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from "react";
import { Button, IconButton } from "./button";

/** A centered modal dialog. */
export function Dialog({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  width = "max-w-md",
  testId,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
  width?: string;
  testId?: string;
}) {
  return (
    <D.Root open={open} onOpenChange={onOpenChange}>
      <D.Portal>
        <D.Overlay className="fixed inset-0 z-40 animate-fade-in bg-overlay backdrop-blur-[2px]" />
        <D.Content
          data-testid={testId}
          className={`fixed top-1/2 left-1/2 z-50 w-[calc(100vw-2rem)] ${width} -translate-x-1/2 -translate-y-1/2 animate-scale-in rounded-2xl border border-border-strong bg-surface-1 shadow-[var(--shadow-pop)] focus:outline-none`}
        >
          <div className="flex items-start gap-3 px-5 pt-5">
            <div className="min-w-0 flex-1">
              <D.Title className="text-[15px] font-semibold text-fg">{title}</D.Title>
              {description ? (
                <D.Description className="mt-1 text-[13px] text-fg-muted">{description}</D.Description>
              ) : (
                <D.Description className="sr-only">{title}</D.Description>
              )}
            </div>
            <D.Close asChild>
              <IconButton label="Close" size="sm" tooltip={false} className="-mt-1 -mr-1">
                <X size={15} />
              </IconButton>
            </D.Close>
          </div>
          {children && <div className="px-5 pt-4">{children}</div>}
          <div className="flex justify-end gap-2 px-5 pt-5 pb-5">{footer}</div>
        </D.Content>
      </D.Portal>
    </D.Root>
  );
}

/** A panel that slides in from the right, over the content. */
export function Sheet({
  open,
  onOpenChange,
  title,
  description,
  children,
  width = "max-w-md",
  testId,
  actions,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: ReactNode;
  children: ReactNode;
  width?: string;
  testId?: string;
  actions?: ReactNode;
}) {
  return (
    <D.Root open={open} onOpenChange={onOpenChange}>
      <D.Portal>
        <D.Overlay className="fixed inset-0 z-40 animate-fade-in bg-overlay" />
        <D.Content
          data-testid={testId}
          className={`fixed inset-y-0 right-0 z-50 flex w-full ${width} animate-slide-in-right flex-col border-l border-border-strong bg-surface-1 shadow-[var(--shadow-pop)] focus:outline-none`}
        >
          <div className="flex items-start gap-3 border-b border-border px-5 py-4">
            <div className="min-w-0 flex-1">
              <D.Title className="text-[15px] font-semibold text-fg">{title}</D.Title>
              {description ? (
                <D.Description className="mt-0.5 text-[12.5px] text-fg-muted">{description}</D.Description>
              ) : (
                <D.Description className="sr-only">{title}</D.Description>
              )}
            </div>
            {actions}
            <D.Close asChild>
              <IconButton label="Close" size="sm" tooltip={false}>
                <X size={15} />
              </IconButton>
            </D.Close>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto">{children}</div>
        </D.Content>
      </D.Portal>
    </D.Root>
  );
}

interface ConfirmOptions {
  title: string;
  description?: ReactNode;
  confirm?: string;
  danger?: boolean;
}

const ConfirmContext = createContext<(o: ConfirmOptions) => Promise<boolean>>(async () => false);

/** `const ok = await confirm({...})`: an in-app replacement for window.confirm. */
export function ConfirmProvider({ children }: { children: ReactNode }) {
  const [opts, setOpts] = useState<ConfirmOptions | null>(null);
  const resolver = useRef<((v: boolean) => void) | null>(null);
  const ask = useCallback((o: ConfirmOptions) => {
    resolver.current?.(false);
    setOpts(o);
    return new Promise<boolean>((resolve) => (resolver.current = resolve));
  }, []);
  const close = (v: boolean) => {
    resolver.current?.(v);
    resolver.current = null;
    setOpts(null);
  };
  return (
    <ConfirmContext value={ask}>
      {children}
      <Dialog
        open={opts !== null}
        onOpenChange={(o) => !o && close(false)}
        title={opts?.title ?? ""}
        description={opts?.description}
        testId="confirm-dialog"
        footer={
          <>
            <Button variant="ghost" onClick={() => close(false)}>
              Cancel
            </Button>
            <Button variant={opts?.danger ? "danger" : "primary"} onClick={() => close(true)} autoFocus>
              {opts?.confirm ?? "Confirm"}
            </Button>
          </>
        }
      />
    </ConfirmContext>
  );
}

export const useConfirm = () => useContext(ConfirmContext);
