// Optional: run against a local MarshoStack server with puppeteer-core and Chrome installed.
const assert = require("node:assert/strict");
const {join} = require("node:path");
const puppeteer = require(process.env.PUPPETEER_CORE || "puppeteer-core");

const root = process.env.MARSHO_TEST_URL || "http://localhost:3002/";
const chrome = process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe";
const created = new Set();
const output = process.env.MARSHO_SCREENSHOTS;

async function run() {
  const browser = await puppeteer.launch({executablePath: chrome, headless: true});
  const page = await browser.newPage();
  page.setDefaultTimeout(6000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", msg => {
    if (msg.type() === "error") errors.push(msg.text());
  });
  page.on("response", response => {
    if (response.url().endsWith("/api/lessons") && response.request().method() === "POST" && response.status() === 201) {
      response.json().then(chat => created.add(chat.id)).catch(err => errors.push(err.message));
    }
  });
  const text = selector => page.$eval(selector, node => node.textContent);
  const visible = selector => page.waitForSelector(selector, {visible: true});
  const contains = (selector, fragment) =>
    page.waitForFunction((sel, part) => document.querySelector(sel)?.textContent.includes(part), {}, selector, fragment);
  const clickText = async (selector, value) => {
    const handle = (await page.waitForFunction((sel, label) =>
      [...document.querySelectorAll(sel)].find(node => node.getClientRects().length && node.textContent.trim() === label),
    {}, selector, value)).asElement();
    assert.ok(handle);
    await handle.click();
    await handle.dispose();
  };
  const noOverflow = () => page.evaluate(() =>
    document.documentElement.scrollWidth <= innerWidth &&
    document.querySelector("#workspace").scrollWidth <= document.querySelector("#workspace").clientWidth);
  const done = () => page.waitForFunction(() => document.querySelector("#transcript").getAttribute("aria-busy") === "false");
  const awaitPanel = label => contains("#panel[open] #panel-title", label);
  const closePanel = async () => {
    await page.keyboard.press("Escape");
    await page.waitForSelector("#panel[open]", {hidden: true});
  };
  const send = async value => {
    await page.$eval("#message", node => { node.value = ""; });
    await page.type("#message", value);
    await page.keyboard.press("Enter");
  };
  const command = name => send(`/${name}`);
  const answer = async key => {
    await page.click(`#active-card [data-option-id="${key}"]`);
    await done();
  };

  try {
    await page.setViewport({width: 1440, height: 900});
    await page.goto(root, {waitUntil: "networkidle0"});
    assert.equal(await text("h1"), "Чему ты хочешь научиться?");
    assert.ok(await noOverflow());
    if (output) await page.screenshot({path: join(output, "marshostack-desktop.png")});

    await page.setOfflineMode(true);
    await page.type("#message", "/");
    await page.waitForFunction(() => document.querySelectorAll("#command-list [role=option]").length === 7);
    await page.keyboard.press("Escape");
    await page.setOfflineMode(false);

    await page.click("#demo");
    await contains("#active-card", "1 из 2");
    await done();
    const firstId = await page.evaluate(() => localStorage.getItem("marshostack:last-chat"));
    assert.ok(firstId);
    created.add(firstId);
    await answer("b");
    await contains("#active-card", "2 из 2");
    await answer("a");
    await visible(".map-node[data-state=active]");
    await page.click(".map-node[data-state=active]");
    await visible("#active-card");

    await answer("a");
    const incorrect = '[data-check-result="incorrect"]';
    await contains(`${incorrect} h3`, "Неверно. Попробуй ещё раз");
    assert.equal(await page.$eval(`${incorrect} button:last-child`, node => node.disabled), true);
    await clickText(`${incorrect} button`, "Попробовать снова");
    await contains("#active-card", "1/3 и 1/9");

    await page.click("#slash");
    await page.waitForFunction(() => document.querySelectorAll("#command-list [role=option]").length === 7);
    await page.keyboard.press("ArrowDown");
    assert.equal(await page.$eval("#message", node => node.getAttribute("aria-activedescendant")), "cmd-discovery");
    await page.keyboard.press("Enter");
    await contains("#active-card", "Discovery");
    await done();
    assert.ok(await page.$("#active-card .card-context"));
    await clickText("#active-card button", "Не знаю");
    await contains("#transcript", "Подсказка 1 из 3");
    await done();
    await clickText("#active-card button", "Подсказка 2/3");
    await contains("#transcript", "Подсказка 2 из 3");
    await done();

    await command("learn");
    await visible("#active-card .card-theory");
    await done();
    assert.match(await text("#transcript"), /Подсказка 1 из 3/);
    await contains("#active-card", "1/4 и 1/6"); // The second retry rotates back to the original exercise.
    await answer("b");
    await contains('[data-check-result="correct"] h3', "Верно!");
    assert.ok(await page.$('[data-check-result="correct"] [data-icon="check"]'));
    await visible('[data-check-result="correct"] button');

    await command("map");
    await visible(".map-node[data-state=mastered]");
    assert.deepEqual(await page.$$eval(".map-node", nodes => nodes.map(n => n.dataset.state)),
      ["mastered", "active"]);

    await page.click("#course-tools summary");
    await page.click('[data-tool="battle"]');
    await awaitPanel("Knowledge Battle");
    await clickText("#panel button", "Общий знаменатель");
    await page.waitForSelector("#panel[open]", {hidden: true});
    await done();
    await send("12 меньше 24 и кратно обоим знаменателям.");
    await contains("#transcript", "Хорошее возражение");
    await contains("#transcript", "12 меньше 24");
    await done();
    await clickText("#transcript button", "Завершить дискуссию");
    await contains("#transcript", "Итог дискуссии");
    await done();

    await clickText('[data-check-result="correct"] button', "Продолжить");
    await contains("#active-card", "Сложите 1/4 и 1/6");
    await done();
    await answer("c");
    await contains("#transcript", "Маршрут пройден");
    await clickText('[data-check-result="correct"] button', "Продолжить");
    await visible(".map-node[data-state=mastered]");
    await (await page.$$(".map-node")).at(-1).click();
    await clickText("#panel button","Открыть практику");
    await contains("#active-card", "1/2 + 1/8");
    await done();
    await page.type("#solution", "3/8");
    await page.click("#check-solution");
    await contains(`${incorrect} h3`, "Неверно. Попробуй ещё раз");
    const detail = `${incorrect} details`;
    assert.equal(await page.$eval(detail, node => node.open), false);
    await page.click(`${detail} summary`);
    assert.match(await text(`${detail} .rich`), /Проверьте числа в каждом шаге/);
    await clickText(`${incorrect} button`, "Попробовать снова");
    assert.equal(await page.evaluate(() => document.activeElement.id), "solution");
    await clickText(`${incorrect} button`, "Получить подсказку");
    await contains("#transcript", "Подсказка 1 из 3");
    await done();
    await send("три восьмых");
    await contains('[data-check-result="uncertain"] h3', "Уточни ответ");
    assert.equal(await page.$(incorrect), null);
    assert.doesNotMatch(await text("#transcript"), /Проверьте числа в каждом шаге/);
    await done();
    await send("5/8");
    await contains("#transcript", "Результат верен.");
    await done();

    await command("review");
    await awaitPanel("Повторение");
    await contains("#panel-body", "Следующее повторение");
    await closePanel();
    await command("notes");
    await awaitPanel("Конспект");
    await contains("#panel-body", "Общий знаменатель");
    await closePanel();
    await command("export");
    await awaitPanel("Экспорт");
    const download = await page.$eval('a[href$="/chat.md"]', link => link.href);
    const response = await fetch(download);
    assert.match(response.headers.get("content-disposition"), /attachment/);
    assert.match(await response.text(), /Итог дискуссии/);
    await closePanel();

    await page.click("#search-chats");
    await page.click(".history-row.current .history-more");
    await clickText("#panel button", "Переименовать");
    await page.waitForSelector('input[aria-label="Название чата"]', {visible: true});
    await page.keyboard.type("Дроби: проверка Chrome");
    await clickText("#panel button", "Сохранить");
    await contains("#chat-title", "Дроби: проверка Chrome");
    await done();
    await page.click("#new-chat");
    await visible("#welcome");
    await page.click("#search-chats");
    await awaitPanel("Мои маршруты");
    await page.type('#panel input[type="search"]', "ПРОВЕРКА CHROME");
    await clickText("#panel button", "Дроби: проверка Chrome");
    await visible(".map-node[data-state=mastered]");
    await done();
    await page.reload({waitUntil: "networkidle0"});
    await contains("#chat-title", "Дроби: проверка Chrome");
    assert.equal(await page.$$eval(".map-node[data-state=mastered]", nodes => nodes.length),2);

    const richRendering = await page.evaluate(async () => {
      const {rich} = await import("/static/rich-text.js");
      const sample = rich("## Пример\n\n- **Список**\n\n```python\nreturn 1  # важно\n```\n\n<img src=x>");
      return [...sample.children].map(node => node.tagName).join(",") === "H3,UL,DIV,P" &&
        sample.querySelector(".syntax-keyword").textContent === "return" &&
        sample.querySelector(".syntax-number").textContent === "1" &&
        sample.querySelector(".syntax-comment").textContent === "# важно" && !sample.querySelector("img");
    });
    assert.ok(richRendering);

    await page.setViewport({width: 390, height: 844, hasTouch: true});
    await visible("#open-sidebar");
    assert.ok(await noOverflow());
    if (output) await page.screenshot({path: join(output, "marshostack-mobile.png")});
    await page.click("#open-sidebar");
    await page.waitForFunction(()=>document.querySelector("#sidebar").getBoundingClientRect().left >= -1);
    await page.click("#settings");
    await awaitPanel("Настройки");
    await page.waitForSelector('input[name="key"]', {visible: true});
    assert.equal(await page.$eval('input[name="key"]', node => node.value), "");
    await page.select("#panel select", "light");
    assert.equal(await page.$eval("html", node => node.dataset.theme), "light");
    await closePanel();
    await page.reload({waitUntil: "networkidle0"});
    await contains("#chat-title", "Дроби: проверка Chrome");
    assert.equal(await page.$eval("html", node => node.dataset.theme), "light");

    await page.click("#open-sidebar");
    await page.waitForFunction(()=>document.querySelector("#sidebar").getBoundingClientRect().left >= -1);
    await page.click("#search-chats");
    await page.click(".history-row.current .history-more");
    await clickText("#panel button", "Удалить");
    await clickText("#panel button", "Удалить чат");
    await visible("#welcome");
    await done();
    created.delete(firstId);
    assert.ok(await noOverflow());
    assert.equal(await page.$eval("#send", node => node.getBoundingClientRect().bottom <= innerHeight), true);
    assert.deepEqual(errors, []);
    console.log("Chrome: offline chat, mode switching, hints, battle, practice, review, notes, export, persistence, history, themes and 390px layout passed.");
  } finally {
    for (const id of created) await fetch(new URL(`api/lessons/${id}`, root), {method: "DELETE"}).catch(() => {});
    const child=browser.process(); await browser.disconnect(); child.kill();
  }
}

run().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
