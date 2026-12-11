import { ArrowRight, Blocks, ShieldCheck, Sparkles } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Logo } from "../components/shell/Logo";
import { Button, Spinner } from "../components/ui";
import { useAuth } from "../hooks/useAuth";

export function LoginPage() {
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
        <form onSubmit={submit} className="space-y-4 rounded-2xl border border-border-strong bg-surface-1/80 p-6 shadow-[var(--shadow-pop)] backdrop-blur-xl">
          <label className="block space-y-1.5">
            <span className="text-[12.5px] font-medium text-fg-muted">Email</span>
            <input className={input} type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus />
          </label>
          <label className="block space-y-1.5">
            <span className="text-[12.5px] font-medium text-fg-muted">Password</span>
            <input className={input} type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
          </label>
          {error && (
            <p className="animate-fade-in rounded-lg bg-danger-soft px-3 py-2 text-[13px] text-danger" role="alert">
              {error}
            </p>
          )}
          <Button variant="primary" size="lg" type="submit" className="w-full" disabled={busy}>
            {busy ? <Spinner /> : null} Sign in {!busy && <ArrowRight size={15} />}
          </Button>
        </form>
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
