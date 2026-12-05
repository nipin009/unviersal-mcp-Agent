import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";
import { env } from "./env";

const SHOTS = process.env.E2E_SCREENSHOTS;
const HANDBOOK = path.join(path.dirname(fileURLToPath(import.meta.url)), "fixtures", "orion-handbook.pdf");

test("upload a PDF, wait for indexing, chat with it", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Email").fill(env("NEXUS_ADMIN_EMAIL"));
  await page.getByLabel("Password").fill(env("NEXUS_ADMIN_PASSWORD"));
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("button", { name: "New chat" }).first().click();
  await expect(page.getByText("What can I do for you?")).toBeVisible();

  // Attach the PDF: it is read, chunked and embedded in the background.
  await page.getByTestId("file-input").setInputFiles(HANDBOOK);
  const chip = page.getByTestId("attachment").filter({ hasText: "orion-handbook.pdf" });
  await expect(chip).toBeVisible();
  await expect(chip).toHaveAttribute("data-status", "ready", { timeout: 120_000 });
  await expect(chip).toContainText("5 pages");
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/7-pdf-ready.png` });

  // A question only the document can answer.
  await page.getByLabel("Message").fill("According to the handbook, how many weeks of parental leave do employees get?");
  await page.keyboard.press("Enter");
  // Passages are retrieved automatically for each message, so the model may answer without
  // calling a documents tool; what matters is a grounded answer with the page cited.
  await expect(page.getByText("Working…")).toBeHidden();
  const answer = page.getByTestId("assistant-message").last();
  await expect(answer).toContainText("18");
  await expect(answer).toContainText("p. 3");
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/8-pdf-answer.png` });
});
