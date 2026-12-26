import { isVisitor } from "../api/types";
import { Camera, ChevronRight, LogOut, Monitor, Moon, Sun } from "lucide-react";
import { useRef, useState, type ReactNode } from "react";
import { Avatar } from "../components/Avatar";
import { MobileMenuButton } from "../components/shell/ShellContext";
import { Button, Spinner, useToast } from "../components/ui";
import { useAuth } from "../hooks/useAuth";
import { squarePhoto } from "../lib/photo";
import type { ThemePref } from "../lib/theme";

const THEMES = [
  { value: "light", label: "Light", Icon: Sun },
  { value: "dark", label: "Dark", Icon: Moon },
  { value: "system", label: "Same as computer", Icon: Monitor },
] as const;

/** The signed-in user's own name, photo and appearance. */
export function ProfileView({ theme, onTheme, onOpenMemory }: { theme: ThemePref; onTheme: (t: ThemePref) => void; onOpenMemory: () => void }) {
  const { user, updateProfile, logout } = useAuth();
  const toast = useToast();
  const files = useRef<HTMLInputElement>(null);
  const [name, setName] = useState(user?.display_name ?? "");
  const [saving, setSaving] = useState<"name" | "photo" | null>(null);
  if (!user) return null;
  const tidy = name.trim().replace(/\s+/g, " ");
  const changed = tidy !== user.display_name;

  async function save(what: "name" | "photo", change: () => Promise<{ display_name?: string; avatar?: string | null }>, done: string) {
    setSaving(what);
    try {
      await updateProfile(await change());
      toast.show(done, { kind: "success" });
      return true;
    } catch (e) {
      toast.show(e instanceof Error ? e.message : "Couldn't save the change", { kind: "error" });
      return false;
    } finally {
      setSaving(null);
    }
  }
  const usePhoto = (file: File | undefined) => file && void save("photo", async () => ({ avatar: await squarePhoto(file) }), "Photo updated");

  return (
    <div className="h-full min-w-0 flex-1 overflow-y-auto">
      <div className="mx-auto max-w-[540px] animate-rise-in px-5 py-8 sm:px-8 md:py-14">
        <div className="mb-6 md:hidden">
          <MobileMenuButton />
        </div>
        <h1 className="sr-only">Profile</h1>

        <div
          className="flex flex-wrap items-center gap-5"
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            usePhoto(e.dataTransfer.files[0]);
          }}
        >
          <button
            type="button"
            onClick={() => files.current?.click()}
            disabled={saving === "photo"}
            aria-label={user.avatar ? "Change photo" : "Add a photo"}
            className="group relative rounded-full transition-transform duration-200 ease-out hover:scale-[1.03] active:scale-[0.98]"
          >
            <Avatar user={user} size={84} />
            <span className="absolute right-0 bottom-0 grid size-9 place-items-center rounded-full border-[3px] border-bg bg-accent text-on-accent transition-colors group-hover:bg-accent-hover">
              {saving === "photo" ? <Spinner size={14} /> : <Camera size={14} aria-hidden />}
            </span>
          </button>
          <input
            ref={files}
            type="file"
            accept="image/*"
            hidden
            data-testid="photo-input"
            onChange={(e) => {
              usePhoto(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
          <div className="min-w-0 flex-1 basis-60">
            <p className="display-type text-[clamp(21px,2.3vw,27px)] leading-[1.08] break-words text-fg">{tidy || user.email.split("@")[0]}</p>
            <p className="mt-1 text-[13.5px] break-words text-fg-muted">
              {isVisitor(user) ? "Visitor without an account" : user.email}
              {user.is_admin && " · Admin"}
            </p>
            {user.avatar && (
              <button type="button" onClick={() => void save("photo", async () => ({ avatar: null }), "Photo removed")} className="mt-2 text-[13px] text-fg-muted underline decoration-border-strong underline-offset-4 transition-colors hover:text-danger">
                Remove photo
              </button>
            )}
          </div>
        </div>

        <Section title="Name" note="Hugo greets you with it on the start page.">
          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (tidy && changed) void save("name", async () => ({ display_name: tidy }), "Name updated").then((ok) => ok && setName(tidy));
            }}
          >
            <input
              className="h-[34px] min-w-0 flex-1 rounded-lg border border-border-strong bg-surface-1 px-3.5 text-[13.5px] text-fg outline-none transition-colors focus:border-fg"
              value={name}
              maxLength={80}
              autoComplete="name"
              aria-label="Name"
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => e.key === "Escape" && setName(user.display_name)}
            />
            <Button type="submit" variant="primary" size="lg" disabled={!tidy || !changed || saving !== null}>
              {saving === "name" && <Spinner />} Save name
            </Button>
          </form>
        </Section>

        <Section title="Appearance">
          <div role="radiogroup" aria-label="Appearance" className="flex flex-wrap gap-2">
            {THEMES.map(({ value, label, Icon }) => (
              <button
                key={value}
                type="button"
                role="radio"
                aria-checked={theme === value}
                onClick={() => onTheme(value)}
                className={`flex h-[36px] items-center gap-2 rounded-xl px-4 text-[13.5px] transition-colors ${theme === value ? "bg-fg font-semibold text-bg" : "bg-surface-2 text-fg hover:bg-surface-3"}`}
              >
                <Icon size={15} aria-hidden /> {label}
              </button>
            ))}
          </div>
        </Section>

        <Section title="About you" note="Facts and preferences Hugo uses in its answers.">
          <button type="button" onClick={onOpenMemory} className="group flex h-[36px] items-center gap-2 rounded-xl bg-surface-2 px-4 text-[13.5px] font-medium text-fg transition-colors hover:bg-surface-3">
            Edit what Hugo remembers
            <ChevronRight size={14} className="text-fg-muted transition-transform group-hover:translate-x-0.5" aria-hidden />
          </button>
        </Section>

        <div className="mt-8 border-t border-border pt-6">
          <Button variant="ghost" size="lg" className="-ml-4" onClick={logout}>
            <LogOut size={14} aria-hidden /> Sign out
          </Button>
        </div>
      </div>
    </div>
  );
}

function Section({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <section className="mt-8">
      <h2 className="text-[14.5px] font-semibold text-fg">{title}</h2>
      {note && <p className="mt-0.5 text-[13.5px] text-fg-muted">{note}</p>}
      <div className="mt-3">{children}</div>
    </section>
  );
}
