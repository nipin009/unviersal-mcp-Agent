import { ArrowRight, Blocks, ShieldCheck, Sparkles } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { api, GOOGLE_SIGNIN_URL } from "../api/client";
import { Logo } from "../components/shell/Logo";
import { Button, Spinner } from "../components/ui";
import { useAuth } from "../hooks/useAuth";

export function LoginPage() {
  const { login, loginError } = useAuth();
  // Until /auth/providers answers, show the password form (the long-standing default).
  const [providers, setProviders] = useState({ password: true, google: false });
  useEffect(() => {
    api.authProviders().then(setProviders).catch(() => {});
  }, []);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const shownError = error ?? loginError;
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email, password);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Login failed");
    } finally {
      setBusy(false);
    }
  }

  const input =
    "h-10 w-full rounded-lg border border-border-strong bg-surface-1 px-3 text-[14px] text-fg outline-none transition-[border-color,box-shadow] placeholder:text-fg-subtle focus:border-accent focus:shadow-[0_0_0_4px_var(--c-accent-soft)]";

  return (
    <div className="relative flex h-full items-center justify-center overflow-hidden p-6">
      {/* Quiet backdrop: a soft accent glow over a faint grid. */}
      <div
        className="pointer-events-none absolute inset-0 opacity-[0.35] [mask-image:radial-gradient(ellipse_at_center,black_20%,transparent_70%)]"
        style={{
          backgroundImage: "linear-gradient(var(--c-border) 1px, transparent 1px), linear-gradient(90deg, var(--c-border) 1px, transparent 1px)",
          backgroundSize: "44px 44px",
        }}
        aria-hidden
      />
      <div className="pointer-events-none absolute top-[-20%] left-1/2 h-[520px] w-[820px] -translate-x-1/2 rounded-full bg-accent/20 blur-[120px]" aria-hidden />

      <div className="relative w-full max-w-[380px] animate-rise-in">
        <div className="mb-8 flex flex-col items-center text-center">
          <Logo size={44} />
          <h1 className="mt-5 text-[24px] font-semibold tracking-[-0.025em] text-fg">Sign in to Nexus</h1>
          <p className="mt-1.5 text-[14px] text-fg-muted">Your self-hosted agent workspace</p>
        </div>
        <div className="space-y-4 rounded-2xl border border-border-strong bg-surface-1/80 p-6 shadow-[var(--shadow-pop)] backdrop-blur-xl">
          {providers.google && (
            <a
              href={GOOGLE_SIGNIN_URL}
              className="flex h-11 w-full items-center justify-center gap-2.5 rounded-lg border border-border-strong bg-surface-0 text-[14px] font-medium text-fg transition-colors hover:bg-surface-2"
            >
              <GoogleMark /> Continue with Google
            </a>
          )}
          {providers.google && providers.password && (
            <div className="flex items-center gap-3 text-[11.5px] text-fg-subtle" aria-hidden>
              <span className="h-px flex-1 bg-border" /> or with email <span className="h-px flex-1 bg-border" />
            </div>
          )}
          {!providers.password && shownError && <ErrorNote text={shownError} />}
          {providers.password && (
        <form onSubmit={submit} className="space-y-4">
          <label className="block space-y-1.5">
            <span className="text-[12.5px] font-medium text-fg-muted">Email</span>
            <input className={input} type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus />
          </label>
          <label className="block space-y-1.5">
            <span className="text-[12.5px] font-medium text-fg-muted">Password</span>
            <input className={input} type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
          </label>
          {shownError && <ErrorNote text={shownError} />}
          <Button variant="primary" size="lg" type="submit" className="w-full" disabled={busy}>
            {busy ? <Spinner /> : null} Sign in {!busy && <ArrowRight size={15} />}
          </Button>
        </form>
          )}
        </div>
        <ul className="mt-8 grid grid-cols-3 gap-2 text-center text-[11.5px] text-fg-subtle">
          <li className="flex flex-col items-center gap-1.5">
            <Blocks size={15} className="text-fg-muted" /> Works through MCP
          </li>
          <li className="flex flex-col items-center gap-1.5">
            <ShieldCheck size={15} className="text-fg-muted" /> Asks before acting
          </li>
          <li className="flex flex-col items-center gap-1.5">
            <Sparkles size={15} className="text-fg-muted" /> Runs on your machine
          </li>
        </ul>
      </div>
    </div>
  );
}

function ErrorNote({ text }: { text: string }) {
  return (
    <p className="animate-fade-in rounded-lg bg-danger-soft px-3 py-2 text-[13px] text-danger" role="alert">
      {text}
    </p>
  );
}

/** Google's "G" mark, as its sign-in button guidelines ask. */
function GoogleMark() {
  return (
    <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden>
      <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
      <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
      <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
    </svg>
  );
}
