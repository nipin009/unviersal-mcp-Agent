import { expect, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

/** Read KEY=value pairs from the repo .env (process env wins). */
export function env(key: string): string {
  if (process.env[key]) return process.env[key]!;
  const file = readFileSync(resolve(import.meta.dirname, "../../.env"), "utf8");
  const line = file.split("\n").find((l) => l.startsWith(`${key}=`));
  if (!line) throw new Error(`${key} not set`);
  return line.slice(key.length + 1).trim();
}

/** Start a chat and wait until it is the one on screen (the previous one may be empty too). */
export async function newChat(page: Page): Promise<void> {
  const [made] = await Promise.all([
    page.waitForResponse((r) => r.request().method() === "POST" && r.url().endsWith("/threads")),
    page.getByRole("button", { name: "New chat" }).first().click(),
  ]);
  const { id } = (await made.json()) as { id: string };
  await expect(page).toHaveURL(new RegExp(id));
  await expect(page.getByText("What can I do for you?")).toBeVisible();
}

/** Sign in with the password form, which is behind a link when Google sign-in is set up. */
export async function signIn(page: Page): Promise<void> {
  const link = page.getByRole("button", { name: "Use a password instead" });
  await expect(link.or(page.getByLabel("Email"))).toBeVisible();
  if (await link.isVisible()) await link.click();
  await page.getByLabel("Email").fill(env("NEXUS_ADMIN_EMAIL"));
  await page.getByLabel("Password").fill(env("NEXUS_ADMIN_PASSWORD"));
  await page.getByRole("button", { name: "Sign in" }).click();
}
