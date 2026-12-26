import { expect, test, type Page } from "@playwright/test";

// The API is faked and slow here: no sign-in, model or database is used.
const DELAY = 2500;
const USER = { id: "u1", email: "test@example.com", display_name: "Test", is_admin: true, avatar: null };
const THREAD = { id: "t1", title: "New conversation", model: "google_genai:g", unread: false, created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z" };
const option = (id: string, label: string, local: boolean) => ({ id, provider: "", model: label, label, local, default: local, available: true, reason: null, private_model: "qwen3:8b" });

async function fakeApi(page: Page, failCreate = false) {
  await page.addInitScript(() => localStorage.setItem("nexus.token", "x"));
  let sent = false;
  await page.route((url) => url.pathname.startsWith("/api/"), async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname.replace(/^\/api/, "");
    const slow = () => new Promise((r) => setTimeout(r, DELAY));
    if (path === "/auth/me") return route.fulfill({ json: USER });
    if (path === "/auth/usage") return route.fulfill({ json: { limit: null, used: 0 } });
    if (path === "/models") return route.fulfill({ json: { default: "ollama:q", options: [option("ollama:q", "Local", true), option("google_genai:g", "Gemini", false)] } });
    if (path === "/threads" && req.method() === "POST") {
      await slow();
      return failCreate ? route.fulfill({ status: 500, json: { detail: "no" } }) : route.fulfill({ json: THREAD });
    }
    if (path === "/threads") return route.fulfill({ json: sent ? [THREAD] : [] });
    if (path === "/threads/t1/messages") {
      sent = true;
      const events = [
        { type: "tool_result", tool_call_id: "c1", name: "calendar__list_events", status: "success", content: "{}", truncated: false, own_data: true },
        { type: "message", message: { id: "m2", role: "assistant", content: "No meetings.", tool_calls: [] } },
        { type: "done", status: "completed" },
      ];
      return route.fulfill({ contentType: "text/event-stream", body: events.map((e) => `event: ${e.type}\ndata: ${JSON.stringify(e)}\n\n`).join("") });
    }
    if (path === "/threads/t1") {
      if (!sent) await slow();
      const messages = sent ? [{ id: "m1", role: "user", content: "today meetings" }, { id: "m2", role: "assistant", content: "No meetings.", tool_calls: [] }] : [];
      return route.fulfill({ json: { ...THREAD, messages, pending_approval: null, running: false, own_data: sent } });
    }
    return route.fulfill({ json: [] });
  });
}

test("a question from the home page shows at once, and the picker says who answers", async ({ page }) => {
  await fakeApi(page);
  await page.goto("/");
  await page.getByLabel("Message", { exact: true }).fill("today meetings");
  await page.keyboard.press("Enter");
  const question = page.locator("section").getByText("today meetings");
  await expect(question).toBeVisible({ timeout: 700 });
  // It stays while the chat is made and loaded, with a sign of work.
  for (let i = 0; i < 18; i++) {
    await expect(question).toHaveCount(1, { timeout: 300 });
    await expect(page.getByTestId("run-status").or(page.getByText("No meetings."))).toBeVisible({ timeout: 300 });
    await page.waitForTimeout(200);
  }
  await expect(page.getByText("No meetings.")).toBeVisible({ timeout: 10_000 });
  await expect(question).toHaveCount(1);
  await expect(page.getByTestId("model-picker")).toContainText("qwen3:8b answers (private data)");
});

test("a question that couldn't be sent goes back into the box", async ({ page }) => {
  await fakeApi(page, true);
  await page.goto("/");
  await page.getByLabel("Message", { exact: true }).fill("today meetings");
  await page.keyboard.press("Enter");
  await expect(page.getByLabel("Message", { exact: true })).toHaveValue("today meetings", { timeout: DELAY + 3000 });
});

test("a late, older answer about the chat doesn't hide a question already sent", async ({ page }) => {
  await fakeApi(page);
  let loads = 0;
  // The chat is loaded twice (React's strict mode does this); the second answer is late and empty.
  await page.route("**/api/threads/t1", async (route) => {
    if (++loads > 2) return route.fallback();
    if (loads === 2) await new Promise((r) => setTimeout(r, 600));
    return route.fulfill({ json: { ...THREAD, messages: [], pending_approval: null, running: false, own_data: false } });
  });
  // The run's events arrive one by one, as from the real server: a tool step long before the answer.
  await page.addInitScript(() => {
    const real = window.fetch;
    window.fetch = async (input, init) => {
      if (!String(input).endsWith("/threads/t1/messages")) return real(input, init);
      const done = await (await real(input, init)).text();
      const call = { id: "c1", name: "calendar__list_events", args: {} };
      const step = { type: "message", message: { id: "m0", role: "assistant", content: "", tool_calls: [call] } };
      const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
      const body = new ReadableStream({
        async start(c) {
          const send = (text: string) => c.enqueue(new TextEncoder().encode(text));
          await wait(1200);
          send(`event: message\ndata: ${JSON.stringify(step)}\n\n`);
          await wait(1800);
          send(done);
          c.close();
        },
      });
      return new Response(body, { headers: { "Content-Type": "text/event-stream" } });
    };
  });
  await page.goto("/");
  await page.getByLabel("Message", { exact: true }).fill("today meetings");
  await page.keyboard.press("Enter");
  const question = page.locator("section").getByText("today meetings");
  await expect(page.getByTestId("tool-card")).toBeVisible({ timeout: 10_000 }); // the run is under way
  await expect(page.getByText("No meetings.")).toHaveCount(0);
  await expect(question).toHaveCount(1, { timeout: 300 });
  await expect(page.getByTestId("chat")).toHaveAttribute("data-state", "running", { timeout: 300 });
  await expect(page.getByText("No meetings.")).toBeVisible({ timeout: 10_000 });
  await expect(question).toHaveCount(1);
});
