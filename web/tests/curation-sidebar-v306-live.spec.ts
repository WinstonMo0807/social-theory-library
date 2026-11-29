import { expect, test } from "@playwright/test";

test("侧栏按署名填入作者，重复选择与撤销保留原草稿", async ({ page }) => {
  const api = process.env.STL_E2E_API_URL || "http://127.0.0.1:8105/api";
  await page.route("**/runtime-config.js", route => route.fulfill({
    contentType: "application/javascript",
    body: `window.__SOCIAL_THEORY_LIBRARY_CONFIG__ = Object.freeze({apiBase:${JSON.stringify(api)}});`,
  }));
  await page.goto("/login");
  await page.locator('input[name="email"]').fill("owner-v305@example.test");
  await page.locator('input[name="password"]').fill("E2E-Local-Only-305-passphrase");
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await page.waitForURL(url => !url.pathname.startsWith("/login"));
  const result = await page.request.get(`${api}/catalog/admin/library/works/`, { params: { q: "V306身份建议演练" } });
  expect(result.ok()).toBe(true);
  const { results } = await result.json();
  const work = results.find((row: {title: string}) => row.title === "V306身份建议演练");
  expect(work).toBeTruthy();
  await page.goto(`/admin/library/works/${work.id}?edition=${work.primary_edition.id}#work`);
  const side = page.getByRole("complementary", { name: "智能策展建议" });
  const authors = page.locator('[data-step="contributors"] [data-field$=".display_name"] input');

  async function chooseAuthor() {
    await side.getByRole("button", { name: "联网比对" }).click();
    await side.getByRole("button", { name: "对照馆内材料" }).click();
    const picker = side.locator("summary").filter({ hasText: "选择栏目" });
    await picker.click();
    await side.getByRole("searchbox").fill("作者");
    await side.getByRole("button", { name: /^作者( · 待填)?$/ }).click();
    const candidate = side.locator("article").filter({ hasText: "V306预填作者甲" });
    await candidate.getByRole("button", { name: "填入作者", exact: true }).click();
    const confirm = candidate.getByRole("button", { name: /确认.*填入/ });
    if (await confirm.isVisible()) await confirm.click();
  }

  await chooseAuthor();
  await expect(authors).toHaveCount(2);
  await expect(authors.nth(1)).toHaveValue("V306预填作者甲");
  await chooseAuthor();
  await expect(side.getByText("草稿已有这项署名。", { exact: true })).toBeVisible();
  await expect(authors).toHaveCount(2);
  await page.getByRole("button", { name: "撤销作者填入", exact: true }).click();
  await expect(authors).toHaveCount(1);
  await expect(authors).toHaveValue("V306保留原作者");
});
