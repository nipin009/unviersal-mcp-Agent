import { expect, test } from "@playwright/test";
import { env } from "./env";

const SHOTS = process.env.E2E_SCREENSHOTS; // optional dir for review screenshots

test("stop a reply, regenerate, edit the last message, search conversations", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Email").fill(env("NEXUS_ADMIN_EMAIL"));
  await page.getByLabel("Password").fill(env("NEXUS_ADMIN_PASSWORD"));
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("button", { name: "New chat" }).first().click();
  await expect(page.getByText("What can I do for you?")).toBeVisible(); // the new chat is ready
  const chat = page.getByTestId("chat");
  const answers = page.getByTestId("assistant-message");

  // Stop: a long answer is cut off; what was written so far stays, marked stopped.
  const word = `zephyr${Date.now() % 100000}`;
  await page.getByLabel("Message", { exact: true }).fill(`Write a 600-word story about a lighthouse keeper named ${word}. No tools.`);
  await page.keyboard.press("Enter");
  await expect(chat).toHaveAttribute("data-state", "running");
  const stop = page.getByRole("button", { name: "Stop" });
  await expect(stop).toBeVisible();
  await expect(page.getByTestId("run-status")).toBeHidden(); // the answer has started streaming
  await page.waitForTimeout(1500);
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/c1-running.png` });
  await stop.click();
  await expect(chat).toHaveAttribute("data-state", "idle", { timeout: 15_000 });
  await expect(answers.last()).toContainText("(stopped)");
  const kept = (await answers.last().innerText()).replace("(stopped)", "").trim();
  expect(kept.length).toBeGreaterThan(10); // the start of the answer is kept
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/c2-stopped.png` });

  // The conversation goes on after a stop.
  await page.getByLabel("Message", { exact: true }).fill("What is 2 + 2? Reply with only the number.");
  await page.keyboard.press("Enter");
  await expect(chat).toHaveAttribute("data-state", "idle");
  await expect(answers.last()).toContainText("4");

  // Regenerate: the last answer is replaced, not added to.
  const before = await answers.count();
  await page.getByRole("button", { name: "Regenerate" }).click();
  await expect(chat).toHaveAttribute("data-state", "idle");
  await expect(answers).toHaveCount(before);
  await expect(answers.last()).toContainText("4");

  // Edit the last message: it and its answer are replaced.
  const last = chat.getByText("What is 2 + 2? Reply with only the number.");
  await last.hover();
  await page.getByRole("button", { name: "Edit message" }).click();
  await page.getByRole("textbox", { name: "Edit message" }).fill("What is 3 + 3? Reply with only the number.");
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/c3-editing.png` });
  const editor = page.locator("form").filter({ has: page.getByRole("textbox", { name: "Edit message" }) });
  await editor.getByRole("button", { name: "Send" }).click();
  await expect(chat).toHaveAttribute("data-state", "idle");
  await expect(chat.getByText("What is 2 + 2?")).toHaveCount(0);
  await expect(answers.last()).toContainText("6");
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/c4-edited.png` });

  // Search finds this conversation by a word from its first message.
  await page.getByLabel("Search conversations").fill(word);
  const nav = page.getByRole("navigation", { name: "Conversations" });
  await expect(nav.getByRole("button", { name: /lighthouse keeper/ })).toHaveCount(1);
  await page.getByLabel("Search conversations").fill(`nothing-matches-${word}`);
  await expect(nav).toContainText("No conversations match.");
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/c5-search.png` });
});
