// Browser verification with the configured OpenRouter model. Never seeds tutor responses.
const assert = require("node:assert/strict");
const puppeteer = require(process.env.PUPPETEER_CORE || "puppeteer-core");
const root = new URL(process.env.MARSHO_TEST_URL || "http://127.0.0.1:3009/");
assert.match(root.href, /^http:\/\/(?:localhost|127\.0\.0\.1):\d+\/$/);

async function main() {
  const provider = await fetch(new URL("api/settings", root)).then(response => response.json());
  assert.ok(provider.live_available, "OpenRouter is not configured in this instance");
  assert.equal(new URL(provider.url).hostname, "openrouter.ai");
  assert.ok(provider.model);
  const browser = await puppeteer.launch({
    executablePath: process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe",
    headless: true, pipe: true,
  });
  const ids = [];
  try {
    const page = await browser.newPage();
    await page.goto(root.href, {waitUntil: "networkidle0"});
    const send = async text => {
      await page.type("#message", text);
      await page.keyboard.press("Enter");
    };
    const done = () => page.waitForFunction(
      () => document.querySelector("#transcript").getAttribute("aria-busy") === "false");
    const button = async (container, text) => {
      const handle = (await page.waitForFunction((selector, value) =>
        [...document.querySelectorAll(`${selector} button`)]
          .find(node => node.getClientRects().length && node.textContent.trim() === value), {}, container, text)).asElement();
      await handle.click();
      await handle.dispose();
    };
    const responseFor = (kind, filter = () => true) => page.waitForResponse(response => {
      const request = response.request();
      if (!request.url().endsWith("/actions") || request.method() !== "POST") return false;
      const payload = JSON.parse(request.postData());
      return payload.kind === kind && filter(payload);
    }, {timeout: 245000});
    async function read(pending, label, expected = 200) {
      const response = await pending;
      const value = await response.json();
      console.log(`${label}: HTTP ${response.status()}, ${response.headers()["server-timing"] || "timing unavailable"}`);
      if (expected !== null) assert.equal(response.status(), expected, value.detail);
      return {response, value};
    }
    async function action(kind, trigger, label, expected = 200) {
      const pending = responseFor(kind);
      await trigger();
      return read(pending, label, expected);
    }
    async function start(goal, discovery = false) {
      await page.click("#new-chat");
      if (discovery) await send("/discovery");
      const created = page.waitForResponse(r => r.url().endsWith("/api/lessons") && r.request().method() === "POST");
      const pending = responseFor("next");
      await send(goal);
      const result = await read(created, "Создание чата", 201);
      assert.equal(result.value.source, "live");
      ids.push(result.value.id);
      return pending;
    }
    async function openDiscovery() {
      const newPlan = await read(await start("Хочу научиться здороваться по-немецки, начинаю с нуля.", true), "Discovery: карта");
      assert.equal(newPlan.value.phase, "plan");
      await done();
      return action("choose_mode", () => page.click(".map-node[data-state=active]"), "Discovery Mode");
    }
    async function assertDiscovery(discovery) {
      assert.equal(discovery.value.mode, "discovery");
      assert.equal(discovery.value.card?.answer_kind, "open");
      assert.ok(discovery.value.card.context);
      await page.waitForSelector("#active-card .card-context", {visible: true});
    }
    if (process.env.MARSHO_DISCOVERY_ONLY) {
      await assertDiscovery(await openDiscovery());
      return;
    }

    if (!process.env.MARSHO_GUIDED_ONLY && !process.env.MARSHO_SKIP_DIAGNOSTIC) {
      const clarified = await read(
        await start("Хочу научиться общаться в повседневных ситуациях."), "Запрос уточнения");
      assert.equal(clarified.value.phase, "clarify");
      await done();
      const diagnostic = await action("clarify", () => send(
        "Хочу научиться здороваться и представляться по-немецки. Я умею говорить Hallo и Guten Morgen."), "Диагностика");
      assert.equal(diagnostic.value.phase, "diagnosis");
      assert.ok(diagnostic.value.card);
      await done();
    }

    const recovery = process.env.MARSHO_TEST_UPSTREAM_OUTAGE === "1";
    const goal = (process.env.MARSHO_GUIDED_GOAL ||
      "Я ничего не знаю о немецком языке. Хочу научиться здороваться и представляться двумя простыми фразами.") +
      (recovery ? ` ${process.env.MARSHO_TEST_OUTAGE_MARKER || "Браузерная проверка MSP-503"}.` : "");
    let plan = await read(await start(goal), "Карта знаний", null);
    if (recovery && plan.response.status() === 503 && /не успела|нет связи/i.test(plan.value.detail)) {
      await done();
      const saved = await fetch(new URL(`api/lessons/${ids.at(-1)}`, root)).then(r => r.json());
      assert.equal(saved.phase, "intro");
      assert.equal(saved.revision, 0);
      assert.equal(saved.transcript.length, 1);
      plan = await action("next", () => button("#transcript", "Запросить ответ наставника"), "Карта после сетевого сбоя");
    }
    assert.equal(plan.response.status(), 200, plan.value.detail);
    assert.ok(plan.value.topics.length > 0);
    await page.waitForSelector(".map-node[data-state=active]", {visible:true});
    let theory = await action("choose_mode", () => page.click(".map-node[data-state=active]"),
      recovery ? "Контрольный сбой провайдера" : "Полноценная теория", null);
    await done();
    if (theory.response.status() !== 200) {
      const saved = await fetch(new URL(`api/lessons/${plan.value.id}`, root)).then(r => r.json());
      assert.deepEqual(saved, plan.value);
      await page.waitForSelector("#notice[role=alert]");
      if (!recovery) throw new Error(theory.value.detail + " История и карта остались без изменений.");
      assert.equal(theory.response.status(), 503);
      theory = await action("choose_mode", () => button("#transcript", "С объяснениями"), "Восстановление: полноценная теория");
      assert.equal(theory.value.revision, plan.value.revision + 1);
      assert.deepEqual(theory.value.topics, plan.value.topics);
      await done();
    } else if (recovery) {
      throw new Error("Сервер не воспроизвёл контролируемый отказ провайдера.");
    }
    assert.equal(theory.value.next_step, "check");
    const lesson = theory.value.transcript.filter(event => event.channel === "lesson");
    assert.equal(lesson.length, 1);
    await page.waitForSelector(".lesson-turn", {visible: true});
    assert.ok(await page.$(".lesson-turn .rich :is(h1,h2,h3,h4,h5,h6)"));
    if (process.env.MARSHO_GUIDED_ONLY) return;

    const check = await action("next", () => button("#transcript", "Проверить понимание"), "Интерактивная проверка");
    assert.equal(check.value.card.kind, "study");
    await done();
    console.log(`Проверка: ${check.value.card.answer_kind}, вариантов: ${check.value.card.options.length}`);
    if (process.env.MARSHO_PAUSE_AFTER_CHECK === "1") {
      // Retain only this synthetic chat so an operator can answer the actual generated question.
      ids.splice(ids.indexOf(check.value.id), 1);
      console.log(`Тестовый чат для продолжения: ${check.value.id}`);
      return;
    }
    const cardText = check.value.card.prompt + " " + (check.value.card.context || "");
    const greeting = /вечер|abend/i.test(cardText) ? "Guten Abend" :
      /днём|днем|после обеда|tag\b|официальн/i.test(cardText) && !/утр|morgen/i.test(cardText) ? "Guten Tag" :
        /утр|morgen|\b(?:7|8|9):00/i.test(cardText) ? "Guten Morgen" : "Hallo";
    const option = check.value.card.options.find(item => item.text.toLowerCase().includes(greeting.toLowerCase()));
    const answer = check.value.card.answer_kind === "choice"
      ? () => page.click(`#active-card [data-option-id="${(option || check.value.card.options[0]).id}"]`)
      : () => send(process.env.MARSHO_CHECK_ANSWER || `${greeting}! Ich heiße Alex.`);
    const assessed = await action("answer", answer, "Оценка проверки");
    assert.ok(assessed.value.feedback);
    await done();
    assert.equal(assessed.value.next_step, "practice");
    const practice = await action("next", () => button('[data-check-result="correct"]', "Продолжить"), "Самостоятельная практика");
    assert.equal(practice.value.card.kind, "practice");
    assert.equal(practice.value.card.answer_kind, "open");
    console.log(`Практика: ${practice.value.card.answer_kind}`);
    await done();
    const mastered = await action("answer", () => send(process.env.MARSHO_PRACTICE_ANSWER ||
      "Утром: Guten Morgen! Днём: Guten Tag! Неформально: Hallo, ich heiße Alex."), "Оценка практики");
    assert.ok(mastered.value.feedback);
    await done();
    assert.ok(mastered.value.topics.some(topic => topic.status === "mastered"), "Practice did not establish mastery");
    if (process.env.MARSHO_MAP_ONLY) {
      await page.click("#open-map");
      await page.waitForSelector(".map-node[data-state=mastered]",{visible:true});
      await page.reload({waitUntil:"networkidle0"});
      await page.waitForSelector(".map-node[data-state=mastered]",{visible:true});
      console.log("OpenRouter: mastery visible on the map after reload.");
      return;
    }

    await send("/battle");
    await page.waitForSelector("#panel[open]", {visible: true});
    const title = mastered.value.topics.find(topic => topic.status === "mastered").title;
    const opened = await action("battle_start", () => button("#panel", title), "Knowledge Battle: начало");
    assert.equal(opened.value.battle.open, true);
    await done();
    const argument = await action("battle_reply", () => send(
      "Время суток и ситуация важны: Guten Morgen подходит утром, а Hallo менее формально."), "Knowledge Battle: ответ");
    assert.equal(argument.value.battle.messages.length, 3);
    await done();
    const ended = await action("battle_finish", () => button("#transcript", "Завершить дискуссию"), "Knowledge Battle: итог");
    assert.equal(ended.value.battle.open, false);
    assert.ok(ended.value.battle.summary);
    await done();
    await assertDiscovery(ended.value.phase === "complete" ? await openDiscovery() :
      await action("set_mode", () => send("/discovery"), "Discovery Mode"));
  } finally {
    const child = browser.process();
    await browser.disconnect();
    child?.kill();
    for (const id of ids) await fetch(new URL(`api/lessons/${id}`, root), {method: "DELETE"}).catch(() => {});
  }
}

main().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
