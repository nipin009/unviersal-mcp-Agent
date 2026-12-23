import { expect, test } from "@playwright/test";
import { env, newChat } from "./env";

const SHOTS = process.env.E2E_SCREENSHOTS; // optional dir for review screenshots

test("login, chat with tool use, approve a write, see the result", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Email").fill(env("NEXUS_ADMIN_EMAIL"));
  await page.getByLabel("Password").fill(env("NEXUS_ADMIN_PASSWORD"));
  await page.getByRole("button", { name: "Sign in" }).click();

  await newChat(page);

  // Model picker: the free local model is selected; Gemini is listed (enabled once a key is set).
  const picker = page.getByLabel("Model for this conversation");
  await expect(picker).toBeVisible();
  await expect(picker).toContainText("Local · qwen3:8b");
  await picker.click();
  await expect(page.getByRole("menuitem", { name: /gemini-3.1-flash-lite/ })).toHaveCount(1);
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/0-model-picker.png` });
  await page.keyboard.press("Escape");
  await expect(page.getByText("What can I do for you?")).toBeVisible();
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/1-empty.png` });

  const note = `e2e-${Date.now()}`;
  await page.getByLabel("Message").fill(`Save a note titled "${note}" with the content "hello from playwright".`);
  await page.keyboard.press("Enter");

  // The write needs approval: the panel appears and nothing has run yet.
  const panel = page.getByTestId("approval-panel");
  await expect(panel).toBeVisible();
  await expect(panel).toContainText("notes save");
  await expect(panel).toContainText(note);
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/2-approval.png` });

  await expect(page.getByTestId("chat")).toHaveAttribute("data-state", "awaiting_approval");
  await panel.getByRole("button", { name: "Approve", exact: true }).click();
  await expect(panel).toBeHidden();

  // Run finishes: tool succeeded and the agent replied with a final text answer.
  await expect(page.getByTestId("chat")).toHaveAttribute("data-state", "idle");
  const card = page.getByTestId("tool-card").filter({ hasText: "notes save" });
  await expect(card).toHaveAttribute("data-status", "success");
  await expect(page.getByTestId("assistant-message").last()).not.toBeEmpty();
  await expect(page.getByTestId("run-status")).toBeHidden();

  // Expand the card to show arguments/result.
  await card.getByRole("button").first().click();
  await expect(card).toContainText("hello from playwright");
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/3-done.png` });

  // Server panel lists the connected MCP servers.
  await page.getByRole("button", { name: "Integrations" }).click();
  const integrations = page.getByTestId("integrations");
  await expect(integrations).toContainText("nexus-core");
  await expect(integrations).toContainText("filesystem");
  await integrations.getByRole("button", { name: /Nexus Core/ }).click();
  await expect(page.getByTestId("integration-detail")).toContainText("notes_save");
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/4-servers.png` });
  await page.goBack(); // back to the conversation

  // The conversation title was derived from the first message and persists on reload.
  await page.reload();
  await expect(page.getByRole("navigation", { name: "Conversations" })).toContainText("Save a note titled");
  await expect(page.getByTestId("tool-card").filter({ hasText: "notes save" })).toHaveAttribute(
    "data-status",
    "success",
  );

  // Activity dashboard shows the run and the tool call just made.
  await page.getByRole("button", { name: "Activity" }).click();
  const activity = page.getByTestId("activity-panel");
  await expect(activity).toContainText("Tool reliability by server");
  await activity.getByRole("button", { name: "24h" }).click(); // the week's top 12 tools may not include it
  await expect(activity).toContainText("nexus-core");
  await expect(activity).toContainText("notes_save");
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/5-activity.png` });

  // Conversations tab: this chat, its turns and the tool that answered.
  await activity.getByRole("tab", { name: "conversations" }).click();
  const conv = activity.getByTestId("conversation").filter({ hasText: note }).first();
  await expect(conv).toBeVisible();
  await expect(conv).toContainText("Save a note titled");
  await expect(conv.getByTestId("tool-call-row").filter({ hasText: "notes save" }).first()).toContainText("approved");
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/5b-conversations.png` });

  // Memory panel opens (memory may be empty for this user).
  await page.getByRole("button", { name: "Memory" }).click();
  await expect(page.getByTestId("memory-panel")).toBeVisible();
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/6-memory.png` });
});
