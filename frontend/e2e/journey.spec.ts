import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";

// The e2e backend writes emails here instead of sending them (EMAIL_OUTBOX_DIR in playwright.config.ts).
const OUTBOX = join(import.meta.dirname, "../../backend/.e2e/outbox");

const PASSWORD = "e2e-password-123";

/** Fail on uncaught errors, console errors (CSP violations show up here too) and unexpected API failures. */
function watchErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(`pageerror: ${error.message}`));
  page.on("console", (message) => {
    // The browser logs every non-2xx response here as well; those are judged below, by URL.
    if (message.type() === "error" && !message.text().startsWith("Failed to load resource")) errors.push(`console: ${message.text()}`);
  });
  page.on("response", (response) => {
    if (response.status() >= 400) errors.push(`${response.status()} ${response.request().method()} ${new URL(response.url()).pathname}`);
  });
  return errors;
}

async function registerFirm(page: Page, email: string) {
  await page.goto("/");
  await page.getByRole("button", { name: "New firm? Register" }).click();
  await page.getByLabel("Firm / organisation name").fill("E2E & Co. Chartered Accountants");
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("Confirm password").fill(PASSWORD);
  await page.getByRole("button", { name: "Register firm & continue" }).click();
  await expect(page.getByRole("heading", { name: "Check your inbox" })).toBeVisible();
  await expect.poll(() => confirmationLink(email), { message: `confirmation email for ${email}` }).toBeTruthy(); // sent after the response
  await page.goto(confirmationLink(email)!);
  await page.getByRole("button", { name: "Confirm email and sign in" }).click();
  await expect(page).toHaveURL(/\/setup$/); // a new firm has no engagement yet
}

function confirmationLink(email: string): string | undefined {
  if (!existsSync(OUTBOX)) return undefined;
  const mail = readdirSync(OUTBOX)
    .map((name) => readFileSync(join(OUTBOX, name), "utf8"))
    .find((text) => text.startsWith(`To: ${email}\n`) && text.includes("Confirm your email"));
  return mail?.match(/https?:\/\/\S+\/invite\?token=\S+/)?.[0];
}

async function createFirstEngagement(page: Page, entity: string) {
  await page.getByLabel("Legal name").fill(entity);
  await page.getByLabel("Overall materiality").fill("500000");
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByLabel("Period start")).not.toHaveValue("");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByRole("button", { name: "Create engagement & import data" }).click();
  await expect(page).toHaveURL(/\/app\/import$/);
}

test("a new firm registers, creates its first engagement, signs out and signs back in", async ({ page }) => {
  const errors = watchErrors(page);
  const email = `owner-${Date.now()}@e2e-firm.com`;
  await registerFirm(page, email);
  await createFirstEngagement(page, "Acme Manufacturing Pvt Ltd");

  // Sign-out lives in the sidebar user menu now; "Sign out everywhere" is a different item, hence exact.
  await page.locator('button[aria-haspopup="menu"]').click();
  await page.getByRole("menuitem", { name: "Sign out", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();

  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/app$/); // the engagement exists now, so sign-in lands on the overview
  await expect(page.getByText("Acme Manufacturing Pvt Ltd").first()).toBeVisible();
  expect(errors).toEqual([]);
});

test("a wrong password is refused with a message", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Work email").fill("nobody@e2e-firm.com");
  await page.getByLabel("Password", { exact: true }).fill("not-the-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText(/Invalid credentials/)).toBeVisible();
  await expect(page).toHaveURL(/\/$/);
});

test("signed-out deep links go to the sign-in page", async ({ page }) => {
  await page.goto("/app/findings");
  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  await expect(page).toHaveURL(/\/$/);
});

const WORKSPACE_PAGES = [
  "/app", "/app/planning", "/app/import", "/app/dataset", "/app/scrutiny", "/app/findings", "/app/evidence",
  "/app/reconciliations", "/app/analytics", "/app/tds", "/app/financials", "/app/workpapers", "/app/review",
  "/app/audit-pack", "/app/settings",
];

test("every workspace page renders for a fresh engagement without an error screen", async ({ page }) => {
  const errors = watchErrors(page);
  await registerFirm(page, `pages-${Date.now()}@e2e-firm.com`);
  await createFirstEngagement(page, "Beta Traders LLP");

  for (const path of WORKSPACE_PAGES) {
    await page.goto(path);
    await expect(page, `${path} kept the session`).toHaveURL(new RegExp(`${path}$`));
    await page.waitForLoadState("networkidle");
    await expect(page.getByText("Something went wrong on this page"), `${path} hit the error boundary`).toHaveCount(0);
  }
  expect(errors).toEqual([]);
});

test("the set-up card and page steps guide a new firm", async ({ page }) => {
  const errors = watchErrors(page);
  await registerFirm(page, `guide-${Date.now()}@e2e-firm.com`);
  await page.goto("/app"); // no engagement yet: the card still says where to start
  await expect(page.getByText("0 of 7 done")).toBeVisible();
  await expect(page.getByRole("link", { name: "Add client" })).toBeVisible();

  await page.goto("/setup");
  await createFirstEngagement(page, "Gamma Services LLP");
  await expect(page.getByText("Hide steps")).toBeHidden(); // closed until asked for
  await page.getByText("Show steps").click();
  const steps = page.getByRole("region", { name: "Steps for this page" });
  await expect(steps.getByText("Which source should I pick?")).toBeVisible();
  await steps.getByRole("link", { name: "Next: Dataset readiness" }).click();
  await expect(page).toHaveURL(/\/app\/dataset$/);
  await expect(steps).toBeHidden(); // closed again on the next page

  await page.goto("/app");
  await expect(page.getByText("1 of 7 done")).toBeVisible();
  await page.getByRole("button", { name: "Check the data is ready" }).click();
  await expect(page.getByText("Opens after the books are imported")).toBeVisible();
  await page.getByRole("button", { name: "Hide this" }).click();
  await page.reload();
  await expect(page.getByRole("heading", { name: "Gamma Services LLP" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Set up your first audit" })).toHaveCount(0);
  expect(errors).toEqual([]);
});
