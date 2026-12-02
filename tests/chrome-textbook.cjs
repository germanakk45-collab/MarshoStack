// Real catalog, Chrome, HTTP and saved lessons. Run separately with --authored or --live.
const assert = require("node:assert/strict");
const {execFileSync} = require("node:child_process");
const {existsSync, mkdirSync} = require("node:fs");
const {resolve, join} = require("node:path");
const args = process.argv.slice(2);
assert.ok(args.length === 1 && ["--authored", "--live"].includes(args[0]),
  "Usage: node tests/chrome-textbook.cjs --authored|--live");
const live = args[0] === "--live";
const root = new URL(process.env.MARSHO_TEST_URL || "http://127.0.0.1:3012/");
assert.match(root.href, /^http:\/\/(?:127\.0\.0\.1|localhost):3012\/$/, "Requires the updated local instance on port 3012");
const pp = require(process.env.PUPPETEER_CORE || "puppeteer-core");
const repo = resolve(__dirname, "..");
const out = join(repo, "docs", "textbook");
const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
const reading = ".reading";
const action = (kind, scope = reading) => `${scope} [data-action="${kind}"]`;
const providerTimeout = 360_000;

function authoredData() {
  const venv = join(repo, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
  return JSON.parse(execFileSync(existsSync(venv) ? venv : "python", ["-B", "-c",
    "import json; from services.course_content import COURSES; print(json.dumps(COURSES))"],
  {cwd: repo, encoding: "utf8", maxBuffer: 2_000_000}));
}

async function main() {
  if (live) {
    const r = await fetch(new URL("api/settings", root));
    assert.ok(r.ok, "Could not read provider metadata");
    const {url, live_available, model} = await r.json();
    assert.ok(live_available && model && new URL(url).origin === "https://openrouter.ai",
      "Live run requires a configured OpenRouter provider");
  }
  const browser = await pp.launch({
    executablePath: process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe",
    headless: true, pipe: true, protocolTimeout: providerTimeout + 30_000,
  });
  const owned = new Set();
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(15_000);
    await page.setViewport({width: 1440, height: 960});
    await page.emulateMediaFeatures([{name: "prefers-reduced-motion", value: "reduce"}]);
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    let s;
    const click = async sel => {
      await page.waitForSelector(sel, {visible: true});
      await page.click(sel);
    };
    const fill = async (sel, text) => {
      await page.waitForSelector(sel, {visible: true});
      await page.$eval(sel, field => { field.focus(); field.select(); });
      await page.keyboard.sendCharacter(text);
    };
    const idle = () => page.waitForFunction(() =>
      document.querySelector(".stage-player")?.getAttribute("aria-busy") === "false");
    async function shot(name, anchor = reading) {
      await page.$eval(anchor, el => el.scrollIntoView({block: "start", behavior: "instant"}));
      mkdirSync(out, {recursive: true});
      await page.screenshot({path: join(out, `${name}.webp`), type: "webp", quality: 85});
    }
    async function enroll(course, mode, goal) {
      await page.goto(root.href, {waitUntil: "domcontentloaded"});
      await click(course ? `[data-course-id="${course}"] .card-action` : "#custom-start");
      if (course) await click('#enrol [name="entry"][value="beginner"]');
      else await fill("#custom-goal", goal);
      await click(`#enrol [name="mode"][value="${mode}"]`);
      const [r] = await Promise.all([
        page.waitForResponse(r => r.url() === new URL("api/lessons", root).href && r.request().method() === "POST",
          {timeout: providerTimeout}), click("#enrol-submit"),
      ]);
      assert.equal(r.status(), 201, "New catalog enrolment");
      s = await r.json();
      assert.match(s.id, uuid);
      owned.add(s.id);
      console.log(`Created test session ${s.id} (${course || "custom"}, ${mode})`);
      assert.equal(s.source, "live");
      assert.equal(s.textbook, true);
      assert.equal(s.mode, mode);
      assert.equal(Boolean(s.prepared), !!course);
      await page.waitForSelector(`.stage-player[data-session-id="${s.id}"] .reading`, {visible: true});
      await idle();
    }
    async function act(kind, selector = action(kind)) {
      assert.ok(owned.has(s.id));
      const url = new URL(`api/lessons/${s.id}/actions`, root).href;
      const previous = s;
      const [r] = await Promise.all([
        page.waitForResponse(r => r.url() === url && r.request().method() === "POST" &&
          JSON.parse(r.request().postData()).kind === kind, {timeout: providerTimeout}), click(selector),
      ]);
      assert.equal(r.status(), 200, `${kind} on ${previous.phase} (revision ${previous.revision}): HTTP ${r.status()}`);
      if (live) console.log(`Live ${kind}: HTTP 200 (${r.headers()["server-timing"] || "timing unavailable"})`);
      s = await r.json();
      assert.equal(s.id, previous.id);
      assert.equal(s.revision, previous.revision + 1);
      await idle();
    }
    async function map(count) {
      const expected = s.topics.map((_, i) => i < count ? "mastered" : i === count ? "active" : "unseen");
      assert.deepEqual(s.topics.map(t => t.status), expected, "Saved mastery gate");
      assert.deepEqual(await page.$$eval(".level-link", links => links.map(b => b.dataset.state)), expected,
        "Visible mastery gate");
    }
    async function reload() {
      const url = new URL(`api/lessons/${s.id}`, root).href;
      const [r] = await Promise.all([page.waitForResponse(r => r.url() === url && r.request().method() === "GET"),
        page.reload({waitUntil: "domcontentloaded"})]);
      assert.equal(r.status(), 200);
      const saved = await r.json();
      for (const key of ["id", "revision", "phase", "current", "next_step", "topics", "card", "learning_blocks", "transcript"])
        assert.deepEqual(saved[key], s[key], `Reload changed ${key}`);
      s = saved;
      await page.waitForSelector(`.stage-player[data-session-id="${s.id}"] .reading[data-stage]`, {visible: true});
      await idle();
    }
    async function next() { await act("next"); }
    async function toCard() {
      // Some transitions show feedback and a learner-operated Next before opening the task.
      if (!s.card) await next();
      assert.ok(s.card, "Expected an interactive card");
      assert.equal(await page.$eval(reading, el => el.dataset.cardId), s.card.id);
    }
    async function submitAnswer(text) {
      const sel = action("answer");
      const form = `.reading form:has([data-action="answer"]) textarea`;
      await fill(form, text);
      await act("answer", sel);
      assert.ok(s.transcript.some(e => e.role === "learner" && e.text === text), "Missing answer in history");
    }
    async function theory(course) {
      assert.ok(!s.card, "Theory must be a discrete reading step before the check");
      await page.waitForSelector('.reading[data-stage="theory"]', {visible: true});
      const count = await page.$eval(".stage-theory", body => ({
        headings: body.querySelectorAll("h1,h2,h3,h4,h5,h6").length,
        paragraphs: Array.from(body.querySelectorAll("p")).filter(p => p.textContent.trim()).length,
        code: body.querySelectorAll("pre code").length, tables: body.querySelectorAll("table tbody tr").length,
      }));
      assert.ok(count.headings >= 2 && count.paragraphs >= 2, "Theory needs structured headings and paragraphs");
      if (course === "python") assert.ok(count.code >= 4, "Expected both worked examples and their outputs");
      else if (course) assert.ok(count.tables > 0, "Expected a populated language reference table");
    }
    async function ask(text) {
      const form = '.stage-view form:has([data-action="ask"])';
      await fill(`${form} textarea`, text);
      const before = s.learning_blocks?.length || 0;
      await act("ask", action("ask", form));
      assert.ok(s.learning_blocks.length > before, "The request should add a learning block");
      assert.ok(s.transcript.some(e => e.role === "learner" && e.text === text), "Request missing from history");
      const added = s.learning_blocks.slice(before);
      assert.ok(s.transcript.some(e => e.role === "tutor" && e.channel === "mentor" &&
        added.every(b => e.text.includes(b.title))), "Tutor material missing from saved request history");
      await assertBlocks(added);
      return added;
    }
    async function assertBlocks(blocks, scope = ".learning-desk") {
      for (const b of blocks) {
        assert.ok(b.title && b.body, "Educational block needs a title and body");
        const node = await page.waitForSelector(`${scope} [data-block-id="${b.id}"]`, {visible: true});
        assert.ok(await node.evaluate((el, title) =>
          [...el.querySelectorAll("h2,h3,h4,h5,h6")].some(h => h.textContent.includes(title)) &&
          Boolean(el.querySelector(".rich :is(p,pre,table,ul,ol)")) && !el.closest(".tool-message"), b.title),
        "Block should be educational material in the player");
        await node.dispose();
      }
    }

    if (!live) {
      const courses = authoredData();
      assert.equal(Object.values(courses).flatMap(c => c.levels).length, 6);
      for (const [course, spec] of Object.entries(courses)) {
        await enroll(course, "guided");
        assert.deepEqual(s.topics.map(t => t.title), spec.levels.map(l => l.title));
        for (const [i, level] of spec.levels.entries()) {
          await next();
          await theory(course);
          await map(i);
          await shot(`guided-${course}-${i + 1}`);
          if (course === "python" && i === 0) {
            const blocks = await ask("Следующая глава");
            assert.ok(blocks.some(b => b.kind === "route"));
            await map(i);
            await reload();
            await assertBlocks(blocks);
            await theory(course);
          }
          const used = new Set();
          for (const [step, candidates] of [["check", [level.check]], ["context", [level]], ["independent", level.practice]]) {
            await toCard();
            const card = s.card;
            const stage = step === "independent" ? "practice" : step;
            assert.equal(card.stage, stage);
            assert.equal(await page.$eval(reading, el => el.dataset.stage), stage);
            const task = candidates.find(t => t.prompt === card.prompt);
            assert.ok(task, `Expected ${course}:${i + 1} ${step} prompt from COURSES`);
            assert.ok(!used.has(card.id), "Checks and exercises must use separate cards");
            used.add(card.id);
            assert.equal(card.origin, "prepared");
            assert.equal(card.answer_kind, "open");
            if (step === "independent") assert.equal(card.kind, "practice");
            assert.ok((await page.$eval(reading, el => el.innerText)).includes(task.prompt.replace(/`/g, "")),
              `${step} prompt not visible`);
            await map(i);
            if (course === "python" && i === 0) await shot(`guided-${step}`);
            await submitAnswer(task.reference);
            await map(step === "independent" ? i + 1 : i);
          }
        }
        assert.equal(s.phase, "complete");
        await reload();
        await map(spec.levels.length);
        console.log(`Guided: ${course}, ${spec.levels.length} independent gates passed`);
      }
      await enroll("spanish", "discovery");
      await toCard();
      const discovery = courses.spanish.levels[0];
      assert.equal(s.card.mode, "discovery");
      assert.equal(s.card.prompt, discovery.prompt);
      assert.ok(s.card.context && !s.card.theory);
      await act("hint");
      assert.ok(s.card.hints.length && await page.$(".stage-hint"));
      await shot("discovery");
      await reload();
      await map(0);
    } else {
      await enroll(null, "guided", "Начинаю с нуля, нотную грамоту никогда не изучал. Хочу научиться считать четвертные и половинные ноты в размере 4/4.");
      await next();
      assert.equal(s.phase, "plan", "Expected a real plan for a specific beginner goal");
      assert.ok(s.topics.length && !s.course_id);
      await next();
      await theory(null);
      await shot("live-theory");
      await toCard();
      assert.equal(s.card.kind, "study");
      assert.ok(s.card.prompt && s.card.origin !== "prepared" && s.card.origin !== "demo");
      const checkId = s.card.id;
      await map(0);
      const example = await ask("Покажи другой короткий разобранный пример счёта по текущей теме.");
      assert.ok(example.some(b => b.kind === "example"), "Missing requested example");
      const harder = await ask("Дай дополнительное упражнение посложнее по этой теме для самостоятельного ответа.");
      assert.ok(harder.some(b => b.kind === "exercise" && b.prompt), "Missing requested interactive exercise");
      await page.waitForSelector('.stage-view form [data-action="block_answer"]', {visible: true});
      await shot("live-request", `[data-block-id="${harder.at(-1).id}"]`);
      await reload();
      await assertBlocks([harder.at(-1)]);
      await click(`.level-link[data-topic-id="${s.current}"]`);
      await assertBlocks([...example, ...harder], ".tool-panel[open]");
      await click('.tool-panel[open] [data-action="close-tool"]');
      assert.equal(s.card.id, checkId);
      assert.equal(await page.$eval(reading, el => el.dataset.cardId), checkId);
      await map(0);
      if (s.card.answer_kind === "choice") {
        await act("answer", ".reading [data-option-id]");
      } else {
        await submitAnswer("В размере 4/4 четвертная длится одну долю, половинная — две. Две половинные или четыре четвертные заполняют такт.");
      }
      assert.ok(s.feedback, "Expected assessment of the generated check");
      await reload();
      await map(0);
      console.log("Live: generated plan, theory, assessed check, two educational requests and persisted progress");
    }
    assert.deepEqual(errors, [], "Uncaught browser errors");
  } finally {
    // On Windows a piped Chrome shutdown can wait indefinitely. Dispose only our launch.
    try {
      const removed = await Promise.allSettled([...owned].map(async id => {
        const r = await fetch(new URL(`api/lessons/${id}`, root), {method: "DELETE"});
        assert.equal(r.status, 204, `Cleanup failed for test session ${id}`);
      }));
      for (const result of removed) if (result.status === "rejected") throw result.reason;
      console.log(`Removed ${owned.size} test sessions`);
    } finally {
      if (process.platform === "win32") {
        const child = browser.process();
        await browser.disconnect();
        // Chrome's DevTools pipe can emit EPIPE after disconnect while terminating.
        for (const stream of child.stdio) stream?.on("error", err => { if (err.code !== "EPIPE") throw err; });
        if (child.exitCode === null) execFileSync("taskkill", ["/PID", String(child.pid), "/T", "/F"], {stdio:"ignore"});
      } else await browser.close();
    }
  }
}

main().then(() => process.exit(0), e => { console.error(e.message); process.exit(1); });
