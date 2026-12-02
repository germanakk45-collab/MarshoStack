// Real browser and SQLite; only the external tutor is scripted. No API key required.
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {mkdtempSync, rmSync} = require("node:fs");
const {tmpdir} = require("node:os");
const {join, resolve} = require("node:path");
const {once} = require("node:events");
const puppeteer = require(process.env.PUPPETEER_CORE || "puppeteer-core");

async function run() {
  const dir = mkdtempSync(join(tmpdir(), "marsho-map-test-"));
  const server = spawn(process.env.MARSHO_TEST_PYTHON || resolve(".venv/Scripts/python.exe"),
    ["tests/adaptive_browser_server.py", "--db", join(dir, "test.sqlite3"), "--port", "0"]);
  let browser;
  try {
    const url = await new Promise((ok, fail) => {
      server.once("error", fail);
      server.once("exit", code => fail(Error(`Test server exited: ${code}`)));
      server.stderr.on("data", bytes => {
        const found = String(bytes).match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/);
        if (found) ok(found[1]);
      });
    });
    browser = await puppeteer.launch({executablePath: process.env.CHROME_PATH ||
      "C:/Program Files/Google/Chrome/Application/chrome.exe", headless:true, pipe:true});
    const page = await browser.newPage();
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    await page.setViewport({width:1280,height:840});
    await page.goto(url, {waitUntil:"networkidle0"});
    const visible = sel => page.waitForSelector(sel, {visible:true, timeout:7000});
    assert.deepEqual(await page.$$eval("[data-template]", ns=>ns.map(n=>n.textContent)), ["Python","English","Español"]);
    for (const [i, goal] of ["Python","английский","испанский"].entries()) {
      const request = page.waitForRequest(r=>r.method()==="POST" && r.url().endsWith("/api/lessons"));
      await (await page.$$("[data-template]"))[i].click();
      const data = JSON.parse((await request).postData());
      assert.equal(data.source,"live"); assert.ok(data.goal.includes(goal));
      await page.waitForFunction(()=>document.querySelector("#transcript").textContent.includes("С чем вы уже знакомы?"));
      if(i===0) {
        await page.type("#message","/discovery"); await page.keyboard.press("Enter");
        await page.waitForFunction(()=>document.querySelector("#input-mode").textContent==="Discovery");
        assert.match(await page.$eval("#transcript",n=>n.textContent),/С чем вы уже знакомы/);
      }
      await page.type("#message","Начинаю с нуля"); await page.keyboard.press("Enter");
      await visible(".map-node[data-state=active]");
      if(i===0) assert.match(await page.$eval("#knowledge-map",n=>n.textContent),/Научимся показывать текст на экране/);
      await page.click("#new-chat");
    }
    await page.click("#demo");
    await visible("#active-card[data-kind=diagnostic]");
    await page.click("#active-card [data-option-id=b]");
    await page.waitForFunction(()=>document.querySelector("#active-card")?.textContent.includes("2 из 2"));
    await page.click("#active-card [data-option-id=a]");
    await visible(".map-node[data-state=active]");
    assert.ok(await page.$(".map-edge"));
    await page.click(".map-node[data-state=unseen]");
    await visible("#panel[open]");
    await page.keyboard.press("Escape");
    const view = () => page.$eval("#knowledge-map svg", n=>n.getAttribute("viewBox"));
    const initial = await view();
    await page.click("#zoom-in");
    assert.notEqual(await view(), initial);
    await page.click("#zoom-reset");
    const graph = await page.$("#knowledge-map svg");
    const box = await graph.boundingBox();
    await page.mouse.move(box.x+40,box.y+40); await page.mouse.down();
    await page.mouse.move(box.x+115,box.y+95,{steps:4}); await page.mouse.up();
    assert.notEqual(await view(),initial);
    await page.click("#zoom-reset");
    await page.click(".map-node[data-state=active]");
    await visible("#active-card[data-kind=study]");
    await page.click("#active-card [data-option-id=b]");
    await page.waitForFunction(()=>!document.querySelector("#active-card"));
    await page.click("#open-map");
    await visible(".map-node[data-state=mastered]");
    await page.reload({waitUntil:"networkidle0"});
    await visible(".map-node[data-state=mastered]");
    await page.setViewport({width:390,height:844});
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth));
    assert.deepEqual(errors,[]);
    console.log("Chrome OK: three adaptive starts; offline diagnosis, graph, lesson, answer, mastery and reload.");
  } finally {
    if (browser) {
      const child=browser.process(); await browser.disconnect(); child.kill();
    }
    if (server.exitCode === null) {
      const stopped = once(server,"exit"); server.stdin.end("stop\n"); await stopped;
    }
    rmSync(dir,{recursive:true,force:true});
  }
}
run().then(()=>process.exit(0),e=>{ console.error(e); process.exit(1); });
