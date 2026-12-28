// Common interactions in the default mock workspace. The two entry points wait for
// different states since some specs deliberately open an empty conversation.
import { expect, type Page } from "@playwright/test";

export async function openKami(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
}

export async function openKamiWithHistory(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
  await expect(page.getByTestId("bubble-user").first()).toBeVisible();
}

export async function sendComposer(page: Page, text: string) {
  await page.getByTestId("composer").fill(text);
  await page.getByTestId("composer").press("Enter");
}

/** Some scenarios start with a different bot selected. */
export async function openBotList(page: Page) {
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toBeVisible();
}

/** These specs send Enter to the currently focused control, without refocusing the composer. */
export async function sendWithKeyboard(page: Page, text: string) {
  await page.getByTestId("composer").fill(text);
  await page.keyboard.press("Enter");
}

export async function draftSession(page: Page, agent: string) {
  await page.getByTestId("session-new").click();
  await page.getByTestId(`session-agent-${agent}`).click();
  await page.getByTestId("session-folder").click();
  await page.getByTestId("session-choose").click();
}

export async function chooseSessionFolder(page: Page) {
  await page.getByTestId("session-folder").click();
  await page.getByTestId("session-choose").click();
}

export async function openSshCard(page: Page) {
  await page.getByRole("button", { name: "Add a bot" }).click();
  await page.getByTestId("addbot-ssh").click();
  return page.getByTestId("peer-card");
}

/** Records what the app asked the opener to open (window.open in the browser build). */
export async function catchOpens(page: Page): Promise<string[]> {
  const opened: string[] = [];
  await page.exposeFunction("__omherOpened", (u: string) => opened.push(u));
  await page.addInitScript(() => {
    window.open = ((u: string) => {
      (window as unknown as { __omherOpened: (u: string) => void }).__omherOpened(String(u));
      return null;
    }) as typeof window.open;
  });
  return opened;
}

export async function openLocalizedKami(page: Page, theme: "dark" | "light" = "dark", lang = "en") {
  await page.addInitScript(
    ([t, l]) => {
      localStorage.setItem("omher.theme", t as string);
      localStorage.setItem("omher.lang", l as string);
    },
    [theme, lang] as const,
  );
  await page.goto("/");
  await expect(page.getByTestId("bot-kami")).toHaveAttribute("aria-current", "true");
}

export async function openFriren(page: Page) {
  await page.goto("/");
  await page.getByTestId("bot-friren").click();
  await expect(page.getByTestId("header").getByText("Friren", { exact: true })).toBeVisible();
  await expect(page.getByTestId("composer")).toBeEnabled();
  await page.getByTestId("composer").click();
}

export async function newShell(page: Page): Promise<string> {
  await page.getByTestId("session-new").or(page.getByTestId("session-start")).first().click();
  await chooseSessionFolder(page);
  await page.getByTestId("session-agent-shell").click();
  await expect(page.getByTestId("terminal")).toBeVisible();
  return (await page.getByTestId("terminal").getAttribute("data-session"))!;
}

/** A New session chat on `agent` in the dialog's folder; nothing runs until its first message. */
export async function draftChat(page: Page, agent: string) {
  await page.getByTestId("session-new").click();
  await page.getByTestId(`session-agent-${agent}`).click();
  await expect(page.getByTestId("session-chat")).toHaveAttribute("data-draft", "true");
  await chooseSessionFolder(page);
}

export async function openWithOtherChats(page: Page, theme: "dark" | "light" = "dark") {
  await page.emulateMedia({ colorScheme: theme });
  await openKamiWithHistory(page);
  // every other bot's chat is loaded too, so its asks can show in the sidebar
  await expect(page.getByTestId("bot-friren").getByTestId("bot-sub")).toContainText("updater");
}

export async function startClaudeChat(page: Page, theme: string, prompt: string) {
  await page.addInitScript((t) => {
    localStorage.setItem("omher.theme", t);
    localStorage.removeItem("omher.sessions.recent");
    (window as unknown as { __omherPickFolder: string }).__omherPickFolder = "/home/you/code/omher";
  }, theme);
  await page.goto("/");
  await draftSession(page, "claude");
  await sendWithKeyboard(page, prompt);
  await expect(page.getByTestId("session-status")).toHaveText("Ready");
}
