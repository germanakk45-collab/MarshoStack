// These scenarios use the real configured provider. There is no fixture fallback.
const assert = require("node:assert/strict");
const puppeteer = require(process.env.PUPPETEER_CORE || "puppeteer-core");
const root = new URL(process.env.MARSHO_TEST_URL || "http://127.0.0.1:3005/");
assert.match(root.href, /^http:\/\/(?:127\.0\.0\.1|localhost):\d+\/$/);

const cases = [
  {name: "Python → FastAPI", goal: "Я немного знаю переменные, условия, циклы и функции в Python. FastAPI, базы данных и разработку веб-приложений только хочу освоить.",
    inScope: /перемен|услов|цик[л]|функц|python|print|return|while|\bfor\b/i,
    outOfScope: /fastapi|обработчик|веб-приложени|баз[аыоуе]\s+данн|GET\s+\/|декоратор/i},
  {name: "HTML/CSS → JavaScript", goal: "Я знаю HTML и CSS, хочу изучить JavaScript. JavaScript раньше не изучал.",
    inScope: /html|css|класс|тег|стил|размет|селектор/i, outOfScope: /javascript|addeventlistener|\bconst\b|\blet\b/i},
  {name: "English A2 → B2", goal: "Я знаю английский на уровне A2. Хочу достичь B2.",
    outOfScope: /\bB2\b|advanced conditionals|mixed conditional/i},
  {name: "Absolute beginner", goal: "Ничего не знаю о программировании. Хочу научиться писать небольшие программы.",
    beginner: true},
];

async function main() {
  const status = await fetch(new URL("api/status", root));
  assert.ok(status.ok, `App returned HTTP ${status.status}`);
  assert.ok((await status.json()).live_available, "OpenRouter is not configured in this running instance.");
  const browser = await puppeteer.launch({
    executablePath: process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe",
    headless: true, pipe: true,
  });
  const ids = [];
  const failures = [];
  try {
    const page = await browser.newPage();
    await page.goto(new URL("studio", root).href, {waitUntil: "networkidle0"});
    for (const scenario of cases) {
      try {
        await page.click("#new-chat");
        if (scenario.beginner) {
          // Plan is still created, but do not start an unrelated lesson generation.
          await page.type("#message", "/discovery");
          await page.keyboard.press("Enter");
        }
        await page.type("#message", scenario.goal);
        const created = page.waitForResponse(r => r.url().endsWith("/api/lessons") && r.request().method() === "POST");
        const action = page.waitForResponse(r => r.url().endsWith("/actions") && r.request().method() === "POST",
          {timeout: 245000});
        await page.keyboard.press("Enter");
        const session = await (await created).json();
        if (session.id) ids.push(session.id);
        const response = await action;
        const lesson = await response.json();
        assert.equal(response.status(), 200, lesson.detail);
        if (scenario.beginner) {
          assert.equal(lesson.phase, "plan");
          assert.equal(lesson.card, null);
          assert.ok(lesson.topics.length > 0);
          await page.waitForSelector(".plan-block", {visible: true});
          console.log(`${scenario.name}: ${lesson.topics.map(topic => topic.title).join(" → ")} (no diagnostic)`);
        } else {
          assert.equal(lesson.phase, "diagnosis");
          assert.equal(lesson.topics.length, 0);
          await page.waitForSelector("#active-card", {visible: true});
          const visible = await page.$eval("#active-card", node => node.innerText);
          if (scenario.inScope) assert.match(visible, scenario.inScope);
          if (scenario.outOfScope) assert.doesNotMatch(visible, scenario.outOfScope);
          assert.doesNotMatch(visible, /что (?:ты|вы) (?:хочешь|хотите) сделать или уже уме/i);
          console.log(`${scenario.name}: ${visible.replace(/\s+/g, " ").trim()}`);
        }
      } catch (error) {
        failures.push(scenario.name);
        console.error(`${scenario.name}: ${error.message}`);
      }
    }
  } finally {
    const child = browser.process();
    await browser.disconnect();
    child?.kill();
    for (const id of ids) await fetch(new URL(`api/lessons/${id}`, root), {method: "DELETE"}).catch(() => {});
  }
  assert.deepEqual(failures, [], "Live browser scenarios that failed");
}

main().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
