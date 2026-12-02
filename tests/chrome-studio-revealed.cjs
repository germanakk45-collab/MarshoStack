// Run against tests/context_browser_server.py (scripted tutor and temporary SQLite).
const assert = require("node:assert/strict");
const {randomUUID} = require("node:crypto");
const pp = require(process.env.PUPPETEER_CORE || "puppeteer-core");
const root = new URL(process.env.MARSHO_TEST_URL || "http://127.0.0.1:38163/");
assert.match(root.href, /^http:\/\/127\.0\.0\.1:\d+\/$/);
let browser;

async function api(path, body) {
  const res = await fetch(new URL(path, root), body && {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  });
  assert.ok(res.ok, `${path}: HTTP ${res.status}`);
  return res.json();
}

async function studio(prepare, check) {
  let state = await api("api/lessons", {
    source: "live", goal: "Проверка рабочего листа", course_id: "python", course_entry: "beginner", mode: "discovery",
  });
  const path = `api/lessons/${state.id}`;
  const act = async (kind, extra) => {
    state = await api(`${path}/actions`, {
      request_id: randomUUID(), revision: state.revision, kind, item_id: state.card?.id, ...extra,
    });
  };
  let page;
  try {
    await act("next");
    await prepare(act);
    page = await browser.newPage();
    page.setDefaultTimeout(5000);
    await page.evaluateOnNewDocument(id => localStorage.setItem("marshostack:last-chat", id), state.id);
    await page.goto(new URL("studio", root).href);
    await page.waitForSelector("#active-card", {visible: true});
    const response = () => page.waitForResponse(r => r.url() === new URL(`${path}/actions`, root).href);
    await check({page, state, response});
  } finally {
    await page?.close();
    await fetch(new URL(path, root), {method: "DELETE"});
  }
}

async function checkRevealedPractice({page, state, response}) {
  assert.ok(state.card.revealed);
  assert.ok(state.transcript.some(e => e.card?.id === state.card.id && !e.card.revealed));
  const text = await page.$eval("#active-card", n => n.textContent);
  assert.ok(text.includes(state.card.revealed), "The current card must display the released reference");
  assert.equal(await page.$("#active-card textarea"), null);
  const buttons = await page.$$eval("#active-card button", nodes => nodes.map(n => n.textContent));
  assert.equal(buttons.length, 1, "The revealed item cannot be answered or receive a hint");
  const [res] = await Promise.all([response(), page.click("#active-card button")]);
  const sent = JSON.parse(res.request().postData());
  assert.equal(sent.kind, "continue_revealed");
  assert.equal(sent.item_id, state.card.id);
  assert.equal(sent.revision, state.revision);
  assert.equal(res.status(), 200);
  assert.equal((await res.json()).next_step, "practice");
}

async function checkMentorComposer({page, response}) {
  const [res] = await Promise.all([response(), (async () => {
    await page.type("#message", "Не знаю");
    await page.keyboard.press("Enter");
  })()]);
  assert.equal(JSON.parse(res.request().postData()).kind, "ask");
  assert.equal(res.status(), 200);
  assert.ok((await res.json()).mentor_messages.some(m => m.role === "learner" && m.text === "Не знаю"));
  assert.equal(await page.$eval("#ask-toggle", n => n.hidden), true);
  assert.match(await page.$eval("#input-label", n => n.textContent), /вопрос/i);
}

async function checkLastHint({page, state, response}) {
  assert.equal(state.card.hint_limit, 2);
  const selector = '#active-card button:has([data-icon="hint"])';
  assert.match(await page.$eval(selector, n => n.textContent), /2\/2/);
  const [res] = await Promise.all([response(), page.click(selector)]);
  assert.equal(res.status(), 200);
  assert.equal((await res.json()).card.hints.length, 2);
  await page.waitForFunction(() => document.querySelector("#transcript").getAttribute("aria-busy") === "false");
  assert.equal(await page.$(selector), null);
}

async function run() {
  assert.ok((await api("api/settings")).model === "scripted-acceptance", "Scripted fixture required");
  browser = await pp.launch({
    executablePath: process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe",
    headless: true, pipe: true,
  });
  try {
    await studio(async act => {
      await act("answer", {answer: "stock += 3"});
      await act("next");
      await act("reveal");
    }, checkRevealedPractice);
    await studio(act => act("reveal"), checkMentorComposer);
    await studio(act => act("hint"), checkLastHint);
    console.log("Studio Chrome: resumed reveal, mentor composer and authored hint limit passed.");
  } finally {
    const proc = browser.process();
    await browser.disconnect();
    proc?.kill();
  }
}
run().then(() => process.exit(0), error => { console.error(error); process.exit(1); });
