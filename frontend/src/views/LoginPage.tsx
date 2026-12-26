import { ArrowRight } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import type { AuthProviders } from "../api/types";
import { api, GOOGLE_SIGNIN_URL } from "../api/client";
import { DemoRun } from "../components/login/DemoRun";
import { SketchStreet } from "../components/login/SketchStreet";
import { HugoFace } from "../components/shell/HugoFace";
import { Button, Skeleton, Spinner } from "../components/ui";
import { useAuth } from "../hooks/useAuth";

/** Sign-in: Google first. The password form stays behind a link (or is the only way in when
 * Google isn't set up), so a problem with Google never locks the owner out. */
export function LoginPage() {
  const { loginError } = useAuth();
  const [providers, setProviders] = useState<AuthProviders | null>(null);
  const [byPassword, setByPassword] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const [example, setExample] = useState("Calendar");
  useEffect(() => {
    api.authProviders().then(setProviders, () => setProviders({ password: true, google: false, visitors: false, free_plan: false, admin_sees_private: true }));
    // Back from Google with the browser's back button: the page may be restored as it was left.
    const back = () => setLeaving(false);
    window.addEventListener("pageshow", back);
    return () => window.removeEventListener("pageshow", back);
  }, []);
  const form = providers?.password && (byPassword || !(providers.google || providers.visitors));

  return (
    <div className="relative h-full overflow-x-hidden overflow-y-auto bg-bg lg:grid lg:grid-cols-[minmax(0,1fr)_minmax(0,1.08fr)]">
      <main className="flex min-h-[calc(100svh-104px)] flex-col px-6 py-7 lg:min-h-full sm:px-12 lg:px-[clamp(48px,6vw,104px)]">
        <div className="my-auto w-full max-w-[370px] animate-rise-in py-12">
          <HugoFace size={64} alive className="mb-6" />
          <h1 className="display-type text-[clamp(30px,3vw,41px)] leading-[1.07] !tracking-[-0.02em] text-fg">
            <span className="block sm:whitespace-nowrap">Say what you need.</span> <span className="block sm:whitespace-nowrap">Hugo gets it done.</span>
          </h1>
          <p className="mt-4 text-[14.5px] leading-[1.5] text-fg-muted">{providers?.visitors ? "Ask a question: it searches the web, checks the weather, finds places, does the maths and draws charts." : "It works through your mail, calendar, files and the web, and asks you before it sends or changes anything."}</p>
          <div className="mt-7">
            {loginError && <ErrorNote text={loginError} />}
            {providers === null && <Skeleton className="h-11 w-full !rounded-2xl" />}
            {providers?.visitors && <VisitorStart />}
            {providers?.google && (
              <a
                href={GOOGLE_SIGNIN_URL}
                onClick={() => setLeaving(true)}
                aria-busy={leaving}
                className="group flex h-11 w-full items-center gap-3 rounded-xl bg-fg pr-4 pl-1.5 text-[14px] font-semibold text-bg transition-transform duration-200 ease-out hover:-translate-y-0.5 active:translate-y-0"
              >
                <span className="grid size-8 place-items-center rounded-lg bg-white">{leaving ? <Spinner className="text-[#17171b]" /> : <GoogleMark />}</span>
                <span className="flex-1">{leaving ? "Opening Google…" : "Continue with Google"}</span>
                <ArrowRight size={16} className="transition-transform duration-200 ease-out group-hover:translate-x-1" aria-hidden />
              </a>
            )}
            {form && <PasswordForm className={providers.google || providers.visitors ? "mt-6" : ""} />}
            {(providers?.google || providers?.visitors) && providers.password && !byPassword && (
              <button type="button" onClick={() => setByPassword(true)} className="mt-4 text-[13px] text-fg-muted underline decoration-border-strong underline-offset-4 transition-colors hover:text-fg">
                {providers.visitors ? "Owner sign-in" : "Use a password instead"}
              </button>
            )}
            {providers && (
              <p className="mt-5 text-[12px] leading-[1.5] text-fg-subtle">
                {providers.free_plan && "Please don't enter private or personal information: Hugo runs on Google's free Gemini plan, so Google may use what you write, and people there may read it, to improve its products. "}
                The person who runs this Hugo can see your questions, the answers and what the tools return
                {providers.admin_sees_private ? ", including from accounts you link and files you upload." : ". What comes from your linked accounts and files is hidden from them."}
              </p>
            )}
          </div>
        </div>
      </main>
      <aside className="on-panel bg-panel px-6 py-8 sm:px-12 lg:px-[clamp(40px,5vw,88px)] lg:py-8">
        <DemoRun onExample={setExample} />
      </aside>
      {/* On a wide screen it runs along the foot of both halves, only where there is room under
          the content (it would lie over the password form). */}
      <div className={`bg-panel lg:pointer-events-none lg:absolute lg:inset-x-0 lg:bottom-0 lg:hidden lg:bg-transparent ${form ? "" : "lg:[@media(min-height:740px)]:block"}`}>
        <div className="on-panel lg:[clip-path:inset(0_0_0_48.077%)]">
          <SketchStreet active={example} />
        </div>
        {/* The same street again for the plain half, in that half's colours. */}
        <div className="absolute inset-0 hidden lg:block lg:[clip-path:inset(0_51.923%_0_0)]">
          <SketchStreet active={example} />
        </div>
      </div>
    </div>
  );
}

function VisitorStart() {
  const { visit } = useAuth();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function start() {
    setBusy(true);
    setError(null);
    try {
      await visit();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start");
      setBusy(false);
    }
  }
  return (
    <div className="mb-3">
      {error && <ErrorNote text={error} />}
      <Button variant="primary" size="lg" className="w-full" onClick={() => void start()} disabled={busy}>
        {busy && <Spinner />} Start chatting
      </Button>
      <p className="mt-2 text-[13px] text-fg-muted">No account needed. Only this browser can open your chats.</p>
    </div>
  );
}

function PasswordForm({ className }: { className: string }) {
  const { login } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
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
    "h-10 w-full rounded-xl border border-border-strong bg-surface-1 px-3.5 text-[13.5px] text-fg outline-none transition-colors placeholder:text-fg-subtle focus:border-fg";
  return (
    <form onSubmit={submit} className={`animate-rise-in space-y-4 ${className}`}>
      <label className="block space-y-1.5">
        <span className="text-[13px] font-medium text-fg-muted">Email</span>
        <input className={input} type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus />
      </label>
      <label className="block space-y-1.5">
        <span className="text-[13px] font-medium text-fg-muted">Password</span>
        <input className={input} type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
      </label>
      {error && <ErrorNote text={error} />}
      <Button variant="primary" size="lg" type="submit" className="w-full" disabled={busy}>
        {busy && <Spinner />} Sign in
      </Button>
    </form>
  );
}

function ErrorNote({ text }: { text: string }) {
  return (
    <p className="mb-4 animate-fade-in rounded-xl bg-danger-soft px-3.5 py-2.5 text-[13.5px] text-danger" role="alert">
      {text}
    </p>
  );
}

/** Google's "G" mark, as its sign-in button guidelines ask. */
function GoogleMark() {
  return (
    <svg width="16" height="16" viewBox="0 0 48 48" aria-hidden>
      <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
      <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
      <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
    </svg>
  );
}
