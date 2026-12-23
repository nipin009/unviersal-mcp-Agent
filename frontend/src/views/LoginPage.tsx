import { ArrowRight } from "lucide-react";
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
    "h-11 w-full rounded-xl border-[1.5px] border-border-strong bg-surface-1 px-3 text-[14px] text-fg outline-none transition-colors placeholder:text-fg-subtle focus:border-accent";

  return (
    <div className="relative flex h-full flex-col items-center justify-center overflow-x-hidden overflow-y-auto p-6">
      <svg viewBox="0 0 1000 230" preserveAspectRatio="none" className="absolute inset-x-0 top-[6vh] h-[180px] w-full max-md:hidden" aria-hidden>
        <path d="M0 70C50 70 80 130 140 130S260 56 320 56 430 140 500 140 610 62 680 62 790 126 860 126 950 80 1000 80" fill="none" stroke="var(--c-accent)" strokeWidth="3" vectorEffect="non-scaling-stroke" />
      </svg>
      <div className="relative w-full max-w-[380px] animate-rise-in">
        <div className="mb-8 flex flex-col items-center text-center">
          <Logo size={56} className="bg-bg" />
          <h1 className="display-type mt-4 text-[38px] leading-tight text-fg">Sign in to Nexus</h1>
          <p className="mt-1.5 text-[14px] text-fg-muted">Your self-hosted agent workspace</p>
        </div>
        <div className="space-y-4 rounded-[18px] bg-surface-1 p-6">
          {providers.google && (
            <a
              href={GOOGLE_SIGNIN_URL}
              className="flex h-11 w-full items-center justify-center gap-2.5 rounded-xl bg-surface-2 text-[16px] font-semibold text-fg transition-colors hover:bg-surface-3"
            >
              <GoogleMark /> Continue with Google
            </a>
          )}
          {providers.google && providers.password && (
            <div className="flex items-center gap-3 text-[13.5px] text-fg-subtle" aria-hidden>
              <span className="h-px flex-1 bg-border" /> or with email <span className="h-px flex-1 bg-border" />
            </div>
          )}
          {!providers.password && shownError && <ErrorNote text={shownError} />}
          {providers.password && (
        <form onSubmit={submit} className="space-y-4">
          <label className="block space-y-1.5">
            <span className="text-[14px] font-medium text-fg-muted">Email</span>
            <input className={input} type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus />
          </label>
          <label className="block space-y-1.5">
            <span className="text-[14px] font-medium text-fg-muted">Password</span>
            <input className={input} type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
          </label>
          {shownError && <ErrorNote text={shownError} />}
          <Button variant="primary" size="lg" type="submit" className="w-full" disabled={busy}>
            {busy ? <Spinner /> : null} Sign in {!busy && <ArrowRight size={15} />}
          </Button>
        </form>
          )}
        </div>
        <p className="mt-6 text-center text-[15px] text-fg-muted">Runs on your machine and asks before it acts.</p>
      </div>
    </div>
  );
}

function ErrorNote({ text }: { text: string }) {
  return (
    <p className="animate-fade-in rounded-lg bg-danger-soft px-3 py-2 text-[15px] text-danger" role="alert">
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
