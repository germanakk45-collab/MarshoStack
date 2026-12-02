// node --test --test-force-exit tests/course-workspace.cjs
// Browser contract tests for the course UI; only the HTTP responses are fixtures.
const {before, after, beforeEach, afterEach, test} = require("node:test");
const assert = require("node:assert/strict");
const {readFile} = require("node:fs/promises");
const {join, extname} = require("node:path");
const chrome = require(process.env.PUPPETEER_CORE || "puppeteer-core");
const root = "http://127.0.0.1:38158/";
const id = "76543210-0000-4000-8000-000000000001";
const exercise = {id:"76543210-0000-4000-8000-000000000003", topic_id:"t2", kind:"exercise",
  title:"Попробуйте другую формулировку", body:"Примените правило во второй ситуации.", prompt:"Как изменится заказ?"};
const prior = {...exercise, id:"76543210-0000-4000-8000-000000000004", topic_id:"t1", kind:"example", title:"Пример из первой темы"};
const card = {id:"76543210-0000-4000-8000-000000000002", kind:"study", stage:"context", mode:"guided",
  prompt:"Сделайте заказ", topic_id:"t2", context:"Вы в кафе.", answer_kind:"open", hint_limit:2};
const types = {".html":"text/html; charset=utf-8",".js":"text/javascript",".css":"text/css",".svg":"image/svg+xml",".webp":"image/webp",".woff2":"font/woff2"};
let browser, page, state, onPost;
before(async () => { browser = await chrome.launch({executablePath:process.env.CHROME_PATH ||
  "C:/Program Files/Google/Chrome/Application/chrome.exe", headless:true, pipe:true}); });
after(async () => { const child = browser?.process(); await browser?.disconnect(); child?.kill(); });
beforeEach(async () => {
  state = {id,revision:1,phase:"learning",source:"live",adaptive:true,current:"t2",mode:"guided",card,
    title:"Испанский в кафе",review:{due:[]},topics:[
      {id:"t1",title:"В меню",status:"mastered",blocks:[prior]},
      {id:"t2",title:"За стойкой",status:"active",blocks:[]}],learning_blocks:[prior]};
  onPost = () => {};
  page = await browser.newPage();
  page.setDefaultTimeout(4000);
  await page.setViewport({width:390,height:844});
  await page.setRequestInterception(true);
  page.on("request",async req => {
    const url = new URL(req.url());
    const json = body => req.respond({contentType:"application/json",body:JSON.stringify(body)});
    if (url.origin !== new URL(root).origin) return req.abort();
    if (url.pathname === "/api/settings") return json({live_available:true});
    if (url.pathname === `/api/lessons/${id}/actions`) {
      onPost(JSON.parse(req.postData())); state.revision++; return json(state);
    }
    if (url.pathname === `/api/lessons/${id}`) return json(state);
    if (url.pathname.startsWith("/api/")) return json([]);
    const name = url.pathname === "/" ? "courses.html" : url.pathname.slice("/static/".length);
    try { return await req.respond({contentType:types[extname(name)],body:await readFile(join(__dirname,"../static",name))}); }
    catch { return req.respond({status:404}); }
  });
});
afterEach(async () => { await page.close(); });
async function open() {
  await page.goto(`${root}#course/${id}`); await page.waitForSelector(".reading");
}
const action = kind => `[data-action="${kind}"]`;
const field = kind => `form:has(${action(kind)}) textarea`;
test("asking while solving a graded card preserves the answer and returns an answerable topic block", async () => {
  await open();
  assert.ok(await page.$(field("ask")), "Universal request field is available without opening a tool");
  await page.type(field("answer"),"Заказ на двоих");
  let sent;
  onPost = body => { sent = body; state.learning_blocks.push(exercise); state.topics[1].blocks.push(exercise); };
  await page.type(field("ask"),"Придумай упражнение");
  await page.click(action("ask"));
  await page.waitForSelector(field("block_answer"));
  assert.equal(sent.kind,"ask"); assert.equal(sent.educational,true);
  assert.equal(sent.answer,"Придумай упражнение"); assert.equal(sent.item_id,undefined);
  assert.equal(await page.$eval(field("answer"), n => n.value),"Заказ на двоих");
  assert.doesNotMatch(await page.$eval("main",n => n.innerText),/Пример из первой темы/);
  onPost = body => { sent = body; state.learning_blocks[1] = state.topics[1].blocks[0] =
    {...exercise,resolved:true,feedback:"Да, названо количество порций."}; };
  await page.type(field("block_answer"),"На одну порцию больше");
  await page.click(action("block_answer"));
  await page.waitForFunction(()=>document.querySelector("main").innerText.includes("названо количество"));
  assert.equal(sent.kind,"block_answer"); assert.equal(sent.item_id,exercise.id); assert.equal(sent.answer,"На одну порцию больше");
  assert.equal(await page.$(field("block_answer")),null);
  await page.click(action("open-notes"));
  const chapters = await page.$$eval(".notebook-chapter", nodes => nodes.map(n => n.textContent));
  assert.match(chapters[0],/Пример из первой темы/); assert.doesNotMatch(chapters[0],/Попробуйте другую/);
  assert.match(chapters[1],/Попробуйте другую формулировку/);
});
test("guided context has its own stage and accepts hints without changing the selected mode",async () => {
  await open();
  assert.match(await page.$eval(".stage-title",n => n.textContent),/контекст|ситуаци/i);
  assert.ok(await page.$(action("hint"))); assert.ok(await page.$('[data-mode="guided"][aria-pressed="true"]'));
  state.card = null; state.next_step = "context";
  await page.reload(); await page.waitForSelector(".reading");
  assert.match(await page.$eval('.reading [data-action="next"]',n => n.textContent),/контекст|ситуаци/i);
});
test("Battle presents the thesis, argument and counterargument separately and keeps the request input",async () => {
  state.battle = {open:true, topic_id:"t1",source:"live",messages:[{role:"tutor",text:"Спорный тезис"},
    {role:"learner",text:"Мой довод"},{role:"tutor",text:"Есть исключение"}]};
  await open();
  assert.match(await page.$eval(".reading",n=>n.innerText),/Контраргумент/);
  assert.ok(await page.$(field("ask"))); assert.ok(await page.$(field("battle_reply")));
  const post = page.waitForRequest(r => r.method() === "POST");
  await page.type(field("ask"), "Разберите тезис"); await page.click(action("ask"));
  assert.equal(JSON.parse((await post).postData()).topic_id,"t1");
});
test("reopening a course surfaces recent material and keeps older material in its chapter",async () => {
  const entries = ["Давний пример","Предыдущий пример","Новый пример"].map((title,i) =>
    ({...prior,id:`76543210-0000-4000-8000-00000000001${i}`,title,topic_id:"t2"}));
  state.learning_blocks.push(...entries); state.topics[1].blocks = entries;
  await open();
  const visible = await page.$eval(".stage-view",n=>n.innerText);
  assert.match(visible,/Предыдущий пример/); assert.match(visible,/Новый пример/);
  assert.doesNotMatch(visible,/Давний пример/);
  await page.click('.level-link[data-topic-id="t2"]');
  assert.match(await page.$eval("dialog[open]",n=>n.innerText),/Давний пример/);
});
test("an offline demo request displays the scripted reply as a single reference note",async () => {
  state.source = "demo"; state.mentor_messages = [];
  onPost = () => { state.mentor_messages.push({role:"tutor",text:"В этом примере доступны подсказки к заданию."}); };
  await open();
  await page.type(field("ask"), "Как действовать?"); await page.click(action("ask"));
  await page.waitForFunction(()=>document.querySelector("main").innerText.includes("доступны подсказки к заданию"));
});
test("repeating a request brings its existing block back into focus without duplicating it",async () => {
  const entries = ["Как открыть главу","Заказ напитка","Заказ десерта"].map((title,i) =>
    ({...prior,id:`76543210-0000-4000-8000-00000000002${i}`,title,body:`Материал ${i}`,prompt:null,topic_id:"t2"}));
  state.learning_blocks = entries; state.topics[1].blocks = entries;
  state.mentor_messages = [];
  onPost = () => { state.mentor_messages.push({role:"learner",text:"Следующая глава"},
    {role:"tutor",text:"Как открыть главу\n\nМатериал 0"}); };
  await open(); await page.type(field("ask"),"Следующая глава"); await page.click(action("ask"));
  await page.waitForFunction(()=>document.activeElement?.textContent === "Как открыть главу");
  assert.equal(await page.$$eval(`[data-block-id="${entries[0].id}"]`,nodes=>nodes.length),1);
});
test("player honors the studio theme key and keeps the new preference in the catalog", async () => {
  await page.goto(root); await page.evaluate(()=>localStorage.setItem("marshostack:theme","dark"));
  await open(); await page.reload(); await page.waitForSelector(".reading");
  assert.equal(await page.$eval("html",n => n.dataset.theme),"dark");
  const bg = await page.$eval(".reading", n => getComputedStyle(n).backgroundColor);
  assert.ok(Number(bg.match(/\d+/)?.[0]) < 64,"The reading surface is dark");
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth),"Player fits at 390px");
  await page.click("#theme-toggle"); await page.click("#nav-catalog"); await page.reload();
  assert.equal(await page.evaluate(()=>localStorage.getItem("marshostack:theme")),"light");
  assert.equal(await page.$eval("html",n => n.dataset.theme),"light");
});
