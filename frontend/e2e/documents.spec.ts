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
  await expect(page.getByTestId("run-status")).toBeHidden();
  const answer = page.getByTestId("assistant-message").last();
  await expect(answer).toContainText("18");
  await expect(answer).toContainText("p. 3");
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/8-pdf-answer.png` });
});

const RECEIPT = path.join(path.dirname(fileURLToPath(import.meta.url)), "fixtures", "receipt.png");

test("attach a picture, see its preview, ask about it", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Email").fill(env("NEXUS_ADMIN_EMAIL"));
  await page.getByLabel("Password").fill(env("NEXUS_ADMIN_PASSWORD"));
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("button", { name: "New chat" }).first().click();
  await expect(page.getByText("What can I do for you?")).toBeVisible();

  // The picture's text is read (OCR) and the vision model describes it.
  await page.getByTestId("file-input").setInputFiles(RECEIPT);
  const chip = page.getByTestId("attachment").filter({ hasText: "receipt.png" });
  await expect(chip).toHaveAttribute("data-status", "ready", { timeout: 180_000 });
  await expect(chip).toContainText("picture");
  await expect(chip.getByRole("img", { name: "receipt.png" })).toBeVisible(); // preview
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/9-picture-ready.png` });

  await page.getByLabel("Message").fill("What is the total amount on this receipt?");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("run-status")).toBeHidden({ timeout: 180_000 });
  const answer = page.getByTestId("assistant-message").last();
  await expect(answer).toContainText("400.50");
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/10-picture-answer.png` });
});

test("the Files page lists uploads and opens their conversation", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Email").fill(env("NEXUS_ADMIN_EMAIL"));
  await page.getByLabel("Password").fill(env("NEXUS_ADMIN_PASSWORD"));
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("button", { name: "New chat" }).first().click();
  await page.getByTestId("file-input").setInputFiles(HANDBOOK);
  const chip = page.getByTestId("attachment").filter({ hasText: "orion-handbook.pdf" });
  await expect(chip).toHaveAttribute("data-status", "ready", { timeout: 120_000 });

  await page.getByRole("button", { name: "Files" }).first().click();
  await expect(page.getByTestId("files-panel")).toBeVisible();
  await expect(page.getByTestId("files-totals")).toContainText("Indexed passages");
  const row = page.getByTestId("file-row").filter({ hasText: "orion-handbook.pdf" }).first();
  await expect(row).toContainText("5 pages");
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/11-files.png` });
  await page.getByLabel("Search files").fill("no-such-file");
  await expect(page.getByText("No files match.")).toBeVisible();
});
