// Actual browser + HTTP + SQLite. --live explicitly requires a real OpenRouter connection.
const assert = require("node:assert/strict");
const {mkdirSync} = require("node:fs");
const {resolve,join} = require("node:path");
const pp = require(process.env.PUPPETEER_CORE || "puppeteer-core");
const live = process.argv.includes("--live");
const authored = process.argv.includes("--authored");
const fixture = !live && !authored;
const root = new URL(process.env.MARSHO_TEST_URL || (fixture?"http://127.0.0.1:38163/":"http://127.0.0.1:3010/"));
assert.match(root.href,/^http:\/\/127\.0\.0\.1:\d+\/$/);
const out = resolve("docs/context-learning");

async function main(){
  const config = await fetch(new URL("api/settings",root)).then(r=>r.json());
  if(live) assert.ok(config.live_available && new URL(config.url).hostname==="openrouter.ai","OpenRouter not configured");
  else if (fixture) assert.equal(config.model,"scripted-acceptance");
  else assert.equal(config.live_available,false,"--authored expects a server without a provider");
  const b=await pp.launch({executablePath:process.env.CHROME_PATH||"C:/Program Files/Google/Chrome/Application/chrome.exe",headless:true,pipe:true});
  const created=new Set();
  try{
    const p=await b.newPage();
    p.setDefaultTimeout(15000);
    await p.setViewport({width:1440,height:940});
    const errors=[];
    p.on("pageerror",e=>errors.push(e.message));
    p.on("response",r=>{
      if(r.url()===new URL("api/lessons",root).href && r.request().method()==="POST" && r.status()===201)
        r.json().then(s=>created.add(s.id));
    });
    const shot=async n=>{if(fixture){mkdirSync(out,{recursive:true});await p.screenshot({path:join(out,`${n}.webp`),quality:85,type:"webp"});}};
    const stage = name=>p.waitForSelector(`.reading[data-stage="${name}"]`,{visible:true});
    const click=sel=>p.click(sel);
    const act=async(kind,sel=`.reading [data-action="${kind}"]`)=>{
      const pending=p.waitForResponse(r=>r.request().method()==="POST" &&r.url().endsWith("/actions") &&
        JSON.parse(r.request().postData()).kind===kind,{timeout:280000});
      await click(sel);
      const r=await pending, s=await r.json();
      console.log(`${fixture?"fixture":live?"OpenRouter configured":"authored, offline"} ${kind}: HTTP ${r.status()} ${r.headers()["server-timing"]||""}`);
      assert.equal(r.status(),200,s.detail);
      await p.waitForFunction(()=>document.querySelector(".stage-player")?.getAttribute("aria-busy")==="false");
      return s;
    };
    const answer=async text=>{
      await p.$eval(".reading textarea",n=>{n.value="";n.dispatchEvent(new Event("input",{bubbles:true}));});
      await p.type(".reading textarea",text);
      return act("answer");
    };
    const close=()=>click('dialog[open] [data-action="close-tool"]');
    await p.goto(root.href,{waitUntil:"networkidle0"});
    await p.waitForSelector('[data-course-id="spanish"]');
    assert.equal(await p.$$eval(".course-card",n=>n.length),3);
    await shot("catalog");
    await click('[data-course-id="spanish"] button');
    await click('#enrol [name="mode"][value="discovery"]');
    await click("#enrol-submit");
    await stage("plan");
    let s=await act("next",'.reading [data-mode="discovery"]');
    assert.equal(s.card.origin,"prepared");
    await act("hint");
    s=await answer(live?"Quiero beber agua.":"неверный ответ");
    assert.equal(s.topics[0].status,"active"); assert.ok(s.card);
    await answer("Una pizza grande, por favor.");
    await act("next");
    s=await answer("Una ensalada pequeña, por favor.");
    assert.equal(s.topics[0].status,"mastered");
    await p.reload({waitUntil:"networkidle0"});
    await p.waitForSelector('.level-link[data-state="mastered"]');
    await act("next");
    await stage("study");
    await shot("discovery");
    await click('[data-action="open-notes"]');
    await p.waitForSelector(".notebook-export");
    assert.equal((await fetch(new URL(`api/lessons/${s.id}/notebook.md`,root))).status,200);
    await click(".notebook-chapter summary");await shot("notebook");
    await close();
    if (!authored) {
      await click('[data-action="open-ask"]');
      await p.type('.tool-panel textarea',"Как отличить причину от самого заказа? Приведи короткий другой пример.");
      s=await act("ask",'.tool-panel [data-action="ask"]');
      assert.equal(s.mentor_messages.at(-1).role,"tutor"); assert.ok(s.mentor_messages.at(-1).text);
      await shot("mentor");await close();
    }
    if(live){
      s=await answer("Сегодня мне хочется большую пиццу, потому что я проголодался.");
      assert.equal(s.feedback?.tone,"success","Semantic paraphrase was not accepted");
    }else{
      await act("reveal"); await act("continue_revealed");
    }
    await act("next");
    await stage("practice");
    await p.setViewport({width:390,height:844}); await shot("mobile");
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await p.setViewport({width:1440,height:940});
    s=await answer("Quiero una sopa grande porque tengo frío hoy.");
    assert.equal(s.phase,"complete");
    if(authored){
      assert.deepEqual(errors,[]);
      console.log("PASS: deployed authored course completed offline in Chrome, both levels mastered.");
      return;
    }
    if(fixture){
      await click('[data-action="open-battle"]');
      s=await act("battle_start",'.tool-panel [data-action="battle_start"]');
      assert.equal(s.battle.topic_id,"t1");assert.equal(s.battle.open,true);
      await p.type(".reading textarea","Размер лучше уточнить, если официант не видит, какую порцию я выбрал.");
      await act("battle_reply");s=await act("battle_finish");
      assert.equal(s.battle.open,false);await close();
    }
    await click("#nav-catalog");await click("#custom-start");
    await p.type("#custom-goal","Я знаю HTML и CSS, хочу изучить JavaScript");
    await click("#enrol-submit");await stage("intro");
    s=await act("next");assert.equal(s.phase,"diagnosis");
    await stage("diagnostic");
    if(!live){
      s=await answer("Через селектор .notice.");
      assert.equal(s.phase,"plan");
      await act("next");await stage("theory");await shot("guided");
    }
    assert.deepEqual(errors,[]);
    console.log("PASS: catalog, enrol, hints, grading, independent mastery, reload, notebook, mentor, custom diagnosis, responsive UI.");
  }finally{
    const child=b.process();await b.disconnect();child?.kill();
    for(const id of created) await fetch(new URL(`api/lessons/${id}`,root),{method:"DELETE"}).catch(()=>{});
  }
}
main().then(()=>process.exit(0),e=>{console.error(e.message);process.exit(1);});
