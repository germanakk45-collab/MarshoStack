// Browser acceptance with an explicitly scripted, isolated provider. No credentials or external requests.
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const {existsSync, mkdtempSync, rmSync} = require("node:fs");
const {tmpdir} = require("node:os");
const {join, resolve} = require("node:path");
const puppeteer = require(process.env.PUPPETEER_CORE || "puppeteer-core");

const root = new URL(process.env.MARSHO_TEST_URL || "http://127.0.0.1:38122/");
assert.match(root.href, /^http:\/\/(?:127\.0\.0\.1|localhost):\d+\/$/);
const project = resolve(__dirname, "..");
const python = process.env.MARSHO_TEST_PYTHON || join(project, ".venv", "Scripts", "python.exe");
const chrome = process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe";
const localTemp = join(tmpdir(), "opencode");
const temp = mkdtempSync(join(existsSync(localTemp) ? localTemp : tmpdir(), "marshostack-browser-"));

let server;
async function startServer() {
  server = spawn(python, [join(__dirname, "adaptive_browser_server.py"), "--db", join(temp, "chat.sqlite3"),
    "--port", root.port], {cwd: project, windowsHide: true, stdio: ["pipe", "ignore", "pipe"]});
  const child = server;
  await new Promise((resolveRun, rejectRun) => {
    let output = "";
    const timer = setTimeout(() => rejectRun(new Error(`Scripted server did not start:\n${output}`)), 15000);
    child.once("error", err => { clearTimeout(timer); rejectRun(err); });
    child.once("exit", code => {
      clearTimeout(timer);
      rejectRun(new Error(`Scripted server exited with ${code}:\n${output}`));
    });
    child.stderr.on("data", data => {
      output += data.toString();
      if (output.includes("Uvicorn running on")) {
        clearTimeout(timer);
        resolveRun();
      }
    });
  });
}

async function stopServer() {
  if (!server?.pid || server.exitCode !== null || server.signalCode !== null) return;
  const exited = once(server, "exit", {signal: AbortSignal.timeout(10000)});
  server.stdin.end("stop\n");
  await exited;
}

async function stopBrowser(browser) {
  if (!browser) return;
  const chromeProcess = browser.process();
  await browser.disconnect();
  if (!chromeProcess || chromeProcess.exitCode !== null || chromeProcess.signalCode !== null) return;
  const exited = once(chromeProcess, "exit", {signal: AbortSignal.timeout(10000)});
  chromeProcess.kill();
  await exited;
}

async function run() {
  let browser;
  try {
    await startServer();
    browser = await puppeteer.launch({executablePath: chrome, headless: true, pipe: true});
    const page = await browser.newPage();
    await page.setViewport({width: 1280, height: 900});
    page.setDefaultTimeout(8000);
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    const text = sel => page.$eval(sel, node => node.textContent);
    const contains = (sel, part) => page.waitForFunction(
      (selector, fragment) => document.querySelector(selector)?.textContent.includes(fragment), {}, sel, part);
    const done = () => page.waitForFunction(() => document.querySelector("#transcript").getAttribute("aria-busy") === "false");
    const visible = sel => page.waitForSelector(sel, {visible: true});
    const click = async (sel, label) => {
      const handle = (await page.waitForFunction((selector, value) =>
        [...document.querySelectorAll(selector)].find(node =>
          node.getClientRects().length && node.textContent.trim() === value), {}, sel, label)).asElement();
      assert.ok(handle, label);
      await handle.click();
      await handle.dispose();
    };
    const send = async value => {
      await page.focus("#message");
      await page.$eval("#message", node => { node.value = ""; });
      await page.type("#message", value);
      await page.keyboard.press("Enter");
    };
    const openPanel = async (command, title) => {
      await send(`/${command}`);
      await contains("#panel[open] #panel-title", title);
    };
    const closePanel = async () => {
      await page.keyboard.press("Escape");
      await page.waitForSelector("#panel[open]", {hidden: true});
    };
    const newChat = async () => {
      await done();
      await page.click("#new-chat");
      await visible("#welcome");
    };
    const id = () => page.evaluate(() => localStorage.getItem("marshostack:last-chat"));
    const cardId = () => page.$eval("#active-card", node => node.dataset.cardId);
    const saved = async goal => {
      await page.click("#search-chats");
      await click("#panel .history-open", goal);
    };
    const openNode = async () => {
      await visible(".map-node[data-state=active]");
      await page.click(".map-node[data-state=active]");
    };
    const showMap = async () => {
      await page.click("#open-map");
      await visible("#knowledge-map");
    };

    await page.goto(root.href, {waitUntil: "networkidle0"});
    await visible("#welcome");
    const slowGoal = "Медленный учебный чат";
    await send(slowGoal);
    await contains("#chat-title", slowGoal);
    await page.waitForFunction(() => document.querySelector("#transcript").getAttribute("aria-busy") === "true");
    await page.type("#message", "/");
    assert.equal(await page.$$eval("#command-list [role=option]", nodes => nodes.length), 7);
    await page.type("#message", "ma");
    assert.equal(await page.$eval("#cmd-map", node => node.getAttribute("aria-selected")), "true");
    await page.keyboard.press("Enter");
    await contains("#panel[open] #panel-title", "SkillMap");
    await closePanel();
    await page.focus("#message");
    await page.type("#message", "/");
    await page.keyboard.press("Escape");
    assert.equal(await page.$eval("#command-popup", node => node.hidden), true);
    await page.keyboard.press("Backspace");
    await page.type("#message", "/re");
    await page.click("#cmd-review");
    await contains("#panel[open] #panel-title", "Повторение");
    await closePanel();
    await page.click("#new-chat");
    await visible("#welcome");
    await send("Длинная учебная цель. " + "Хочу понять принципы. ".repeat(120));
    await contains("#transcript", "Какой результат нужен для длинной цели?");
    await done();
    assert.doesNotMatch(await text("#transcript"), /в этом медленном чате/);
    await saved(slowGoal);
    await contains("#transcript", "Какой результат нужен в этом медленном чате?");
    await newChat();
    const failingGoal = "Медленный сбой";
    await send(failingGoal);
    await contains("#chat-title", failingGoal);
    await page.waitForFunction(() => document.querySelector("#transcript").getAttribute("aria-busy") === "true");
    await page.click("#new-chat");
    await visible("#welcome");
    await saved(failingGoal);
    await contains("#chat-title", failingGoal);
    await contains("#notice[role=alert]", "Тестовый сбой после переключения");
    await done();
    await click("#transcript button", "Запросить ответ наставника");
    await contains("#transcript", "После сбоя можно продолжить");
    await done();
    await page.type("#message", "Набранный черновик");
    await page.click("#slash");
    await visible("#cmd-map");
    await page.keyboard.press("Escape");
    assert.equal(await page.$eval("#message", node => node.value), "Набранный черновик");
    await newChat();
    const goalA = "Хочу изучить Python с нуля. Никогда не программировал и ничего не знаю";
    await send(goalA);
    await contains("#knowledge-map", "Первый вывод в Python");
    await openNode();
    await contains(".lesson-turn", "Как работает вывод");
    await done();
    assert.equal(await page.$("#active-card"), null);
    assert.ok(await page.$$eval("#transcript button", nodes =>
      nodes.some(node => node.textContent === "Исследовать самостоятельно")));
    assert.equal(await page.$eval(".lesson-turn tbody tr:nth-child(2) td:nth-child(2)", node => node.textContent),
      "Обозначают текст");
    assert.equal(await page.$eval(".lesson-turn pre code", node => node.textContent), 'print("Привет")');
    await showMap();
    await page.click(".map-node[data-state=unseen]");
    await contains("#panel-body", "Предпосылки: Первый вывод в Python");
    await closePanel();
    await openNode();
    await click("#transcript button", "Проверить понимание");
    await contains("#active-card", 'print("Мир")');
    await done();
    assert.doesNotMatch(await text("#transcript"), /Диагностика/);
    await send("Мир");
    await contains("#transcript", "Подход применён верно");
    await done();
    await click('[data-check-result="correct"] button', "Продолжить");
    await contains("#active-card", "Старт");
    await done();
    await send('print("Старт")');
    await done();

    await newChat();
    await send("Хочу изучать программирование");
    await contains("#transcript", "Какую задачу вы хотите решать");
    await done();
    assert.equal(await page.$("#active-card"), null);
    await send("Хочу автоматизировать файлы.");
    await contains("#knowledge-map", "Автоматизация файлов");
    await done();

    await newChat();
    await send("Я немного знаю Python. Знаком с переменными, условиями и циклами. Хочу научиться создавать самостоятельные программы");
    await contains("#active-card", "чётные числа в списке");
    await done();
    assert.equal(await page.$(".map-node"), null);
    const evaluated = page.waitForResponse(r => r.url().endsWith("/actions") && r.request().method() === "POST");
    const began = performance.now();
    await send("Перебрать список, проверять остаток и увеличивать счётчик.");
    const assessedResponse = await evaluated;
    await contains("#knowledge-map", "Разделение программы");
    await openNode();
    await contains(".lesson-turn", "Выделяем отдельные действия");
    await done();
    console.log("Fixture diagnostic to first lesson browser ms:", Math.round(performance.now() - began),
      "first HTTP action", assessedResponse.headers()["server-timing"]);

    await newChat();
    await send("Хочу изучить немецкий язык с абсолютного нуля");
    await contains("#knowledge-map", "Приветствие по-немецки");
    await openNode();
    await contains(".lesson-turn", "Guten Morgen");
    await done();
    assert.equal(await page.$("#active-card"), null);
    assert.doesNotMatch(await text("#transcript"), /Диагностика/);
    await click("#transcript button", "Проверить понимание");
    await contains("#active-card", "знакомому утром");
    await done();
    await send("Guten Morgen!");
    await contains("#transcript", "Подход применён верно");
    await done();
    await click('[data-check-result="correct"] button', "Продолжить");
    await contains("#active-card", "по-немецки утром");
    await done();

    await newChat();
    const goalB = "Я знаю Python, функции и классы. Хочу изучить FastAPI";
    await send(goalB);
    await contains("#active-card", "без return");
    await done();
    const fastApiId = await id();
    await send("None.");
    await contains("#knowledge-map", "Маршруты FastAPI");
    await openNode();
    await contains(".lesson-turn", "JSON со списком книг");
    await done();
    await click("#transcript button", "Проверить понимание");
    await visible("#active-card");
    await done();
    await send("Сервер формирует ответ с данными.");
    await contains("#transcript", "Подход применён верно");
    await done();
    await click('[data-check-result="correct"] button', "Продолжить");
    await contains("#active-card", "чтобы узнать об успехе");
    await done();
    const choice = await page.$$("#active-card .option");
    assert.equal(choice.length, 3);
    for (const button of choice) {
      if ((await button.evaluate(node => node.textContent)).includes("Код состояния")) {
        await button.click();
        break;
      }
    }
    await contains("#transcript", "Проверка кода состояния сообщения");
    await done();
    await showMap();
    const states = () => page.$$eval(".map-node", nodes => nodes.map(node => node.dataset.state));
    assert.deepEqual(await states(), ["active", "unseen", "unseen"]);
    await openNode();
    await click('[data-check-result="correct"] button', "Продолжить");
    await contains("#active-card", "экран каталога");
    await done();
    assert.doesNotMatch(await text("#active-card"), /сервер возвращает JSON/i);
    await send("Клиент делает GET /books, сервер возвращает список книг.");
    await contains("#transcript", "Вы показали путь запроса");
    await done();
    await showMap();
    assert.deepEqual(await states(), ["mastered", "active", "unseen"]);
    await openNode();
    await done();

    await send("/discovery");
    await contains("#active-card .card-context", "/authors");
    await done();
    await click("#active-card button", "Подсказка 1/3");
    await contains("#transcript", "какая часть запроса различается");
    await done();
    const pending = await cardId();
    await send("/learn");
    await contains("#active-card .card-theory", "GET /books вызывает books");
    await done();
    assert.equal(await cardId(), pending);
    await openPanel("battle", "Knowledge Battle");
    await click("#panel button", "HTTP без магии");
    await contains("#transcript", "Нужно ли всегда считать пустой список ошибкой");
    await done();
    await send("Нет, пустой список может значить, что записей нет.");
    await contains("#transcript", "результатом корректного запроса");
    await done();
    await click("#transcript button", "Завершить дискуссию");
    await contains("#transcript", "Итог дискуссии");
    await done();
    assert.equal(await cardId(), pending);
    await openPanel("review", "Повторение");
    await contains("#panel-body", "Следующее повторение");
    await closePanel();
    await openPanel("notes", "Конспект");
    await contains("#panel-body", "HTTP без магии");
    await closePanel();
    await openPanel("export", "Экспорт");
    const download = await page.$eval('a[href$="/notes.md"]', link => link.href);
    const notes = await fetch(download);
    assert.match(notes.headers.get("content-disposition"), /attachment/);
    assert.match(await notes.text(), /## HTTP без магии/);
    await closePanel();

    await newChat();
    const goalC = "Хочу изучить английский язык с нуля";
    await send(goalC);
    await contains("#knowledge-map", "Приветствие и имя");
    await openNode();
    await contains(".lesson-turn", "Hello! My name is Anna.");
    await done();
    assert.equal(await page.$("#active-card"), null);
    assert.doesNotMatch(await text("#transcript"), /Диагностика/);
    await click("#transcript button", "Проверить понимание");
    await contains("#active-card", "по имени Lee");
    await done();
    const draft = "My name is Lee.";
    await send(draft);
    await contains("#notice[role=alert]", "Тестовая ошибка провайдера");
    await done();
    assert.equal(await page.$eval("#message", input => input.value), draft);
    assert.equal((await text("#transcript")).includes(draft), false);
    await page.keyboard.press("Enter");
    await contains("#transcript", "Подход применён верно");
    await done();
    await click('[data-check-result="correct"] button', "Продолжить");
    await contains("#active-card", "Поздоровайтесь и представьтесь");
    await done();
    await send("Hello! My name is Max.");
    await done();
    await showMap();
    assert.deepEqual(await states(), ["mastered", "active"]);

    await newChat();
    await send("Я знаю HTML и CSS, хочу изучить JavaScript");
    await contains("#active-card", "Как CSS выбирает элементы");
    await done();
    assert.doesNotMatch(await text("#active-card"), /JavaScript|addEventListener/);
    assert.equal(await page.$(".map-node"), null);
    await send("Через селектор .notice.");
    await contains("#knowledge-map", "События JavaScript");
    assert.doesNotMatch(await text("#knowledge-map"), /Основы HTML|Основы CSS/);
    await openNode();
    await contains(".lesson-turn", "Что такое событие");
    await done();
    await page.click("#settings");
    await contains("#panel[open] #panel-title", "Настройки");
    await page.select("#panel select", "light");
    await closePanel();
    await saved(goalB);
    await openNode();
    await contains("#transcript", "Итог дискуссии");
    await done();
    assert.equal(await id(), fastApiId);

    await stopServer();
    await startServer();
    await page.reload({waitUntil: "networkidle0"});
    await contains("#chat-title", "FastAPI");
    await openNode();
    await contains("#transcript", "Итог дискуссии");
    assert.equal(await cardId(), pending);
    assert.equal(await page.$eval("html", node => node.dataset.theme), "light");
    await showMap();
    assert.deepEqual(await states(), ["mastered", "active", "unseen"]);
    assert.deepEqual(errors, []);
  } finally {
    try {
      await stopServer();
      rmSync(temp, {recursive: true, force: true});
    } finally {
      await stopBrowser(browser);
    }
  }
  await assert.rejects(fetch(new URL("api/status", root), {signal: AbortSignal.timeout(4000)}),
    "The test server must stop listening, including the Python worker on Windows");
  console.log("Chrome (scripted model, NOT OpenRouter): A–G, concurrent chats, mode switches, battle, map, review, notes/export, provider failure, restart passed.");
}

run().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
