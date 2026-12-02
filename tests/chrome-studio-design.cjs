// Visual acceptance on the isolated adaptive_browser_server fixture (no personal chats or model keys).
const pp = require(process.env.PUPPETEER_CORE || "puppeteer-core");
const assert = require("node:assert/strict");
const {mkdirSync} = require("node:fs");
const {join} = require("node:path");
const root = new URL(process.env.MARSHO_TEST_URL || "http://127.0.0.1:38150/");
assert.match(root.href, /^http:\/\/127\.0\.0\.1:3815\d\/$/);
const before = process.argv.includes("--before");
const folder = join(__dirname, "../docs/workspace", before ? "before" : "after");
async function main() {
  mkdirSync(folder, {recursive:true});
  const b = await pp.launch({executablePath:process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe",headless:true,pipe:true});
  let id;
  try {
    const p = await b.newPage();
    const errors = [];
    p.on("pageerror", e=>errors.push(e.message));
    await p.setViewport({width:1440,height:940});
    await p.emulateMediaFeatures([{name:"prefers-reduced-motion",value:"reduce"}]);
    await p.evaluateOnNewDocument(()=>localStorage.setItem("marshostack:theme","light"));
    await p.goto(new URL("studio", root).href,{waitUntil:"networkidle0"});
    const shot = name=>p.screenshot({path:join(folder,name+".webp"),type:"webp",quality:86});
    const done = ()=>p.waitForFunction(()=>document.querySelector("#transcript").getAttribute("aria-busy")==="false");
    const send = async text=>{await p.type("#message",text); await p.keyboard.press("Enter");};
    const wait = (sel,text)=>p.waitForFunction((s,t)=>document.querySelector(s)?.textContent.includes(t),{},sel,text);
    const jump = sel=>p.$eval(sel,n=>n.scrollIntoView({block:"start"}));
    const contrast = async () => {
      const ratios = await p.evaluate(() => {
        const lum = color => {
          const rgb = color.match(/[\d.]+/g).slice(0,3).map(v=>{
            const s=Number(v)/255;return s<=.04045?s/12.92:((s+.055)/1.055)**2.4;
          });
          return .2126*rgb[0]+.7152*rgb[1]+.0722*rgb[2];
        };
        return [".mode-badge",".lesson-turn .rich p",".top-kicker",".nav-caption"].map(selector=>{
          const el=document.querySelector(selector); let parent=el;
          while(parent && getComputedStyle(parent).backgroundColor==="rgba(0, 0, 0, 0)") parent=parent.parentElement;
          const values=[lum(getComputedStyle(el).color),lum(getComputedStyle(parent).backgroundColor)].sort((a,b)=>a-b);
          return (values[1]+.05)/(values[0]+.05);
        });
      });
      assert.ok(Math.min(...ratios)>=4.5,`Contrast below 4.5: ${ratios}`);
      console.log("Minimum sampled text contrast:",Math.min(...ratios).toFixed(2));
    };
    await shot("new");
    await send("Хочу изучить Python с нуля. Никогда не программировал и ничего не знаю");
    await wait(".lesson-turn","Как работает вывод"); await done();
    id=await p.evaluate(()=>localStorage.getItem("marshostack:last-chat"));
    await jump(".lesson-turn"); await shot("lesson");
    if(!before) {
      await contrast();
      assert.ok(await p.$eval(".lesson-turn",n=>n.clientWidth>900));
      await p.click(".lesson-index button:last-child");
      assert.equal(await p.evaluate(()=>document.activeElement.textContent),"Типичная ошибка");
    }
    await p.click("#open-map"); await wait("#panel-body","Первый вывод"); await shot("map");
    if(!before) {
      const first="#panel-body details:first-of-type";
      await p.click(first+" summary");
      assert.equal(await p.$eval(first,n=>n.open),false);
      await p.click(first+" summary");
    }
    await p.keyboard.press("Escape"); await p.click(".followups button");
    await wait("#active-card","Мир"); await done(); await send("Мир");
    await wait("#transcript","Подход применён верно"); await done(); await shot("dialogue");
    await p.click(".followups button"); await wait("#active-card","Старт"); await done(); await jump("#active-card"); await shot("practice");
    await p.click("#slash"); await p.waitForSelector("#cmd-map",{visible:true}); await shot("commands");
    await p.keyboard.press("Escape"); await p.focus("#message"); await p.keyboard.press("Backspace");
    if(before){await send('print("Старт")');}
    else {
      await p.type("#solution",'# мой ответ\nprint("Старт")');
      await p.click("#quick-map"); await p.keyboard.press("Escape");
      assert.equal(await p.$eval("#solution",n=>n.value),'# мой ответ\nprint("Старт")');
      await p.click("#check-solution");
    }
    await p.waitForFunction(()=>!document.querySelector("#active-card")); await done();
    if(before) await send("/notes"); else await p.click("#quick-notes");
    await wait("#panel-body","Скачать конспект"); await shot("notes");
    await p.keyboard.press("Escape");
    await p.click("#settings"); await p.select("#panel select","dark"); await p.keyboard.press("Escape");
    await jump(".lesson-turn"); await shot("dark");
    if(!before) await contrast();
    await p.setViewport({width:390,height:844}); await jump(".lesson-turn"); await shot("mobile");
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await p.click("#open-sidebar"); await p.waitForSelector(".sidebar-open"); await shot("mobile-nav");
    assert.deepEqual(errors,[]);
    console.log("Chrome captured "+folder+": empty, lesson, dialogue, practice, commands, map, populated notebook, dark, mobile and navigation.");
  }finally{const proc=b.process();await b.disconnect();proc?.kill();if(id)await fetch(new URL(`api/lessons/${id}`,root),{method:"DELETE"});}
}
main().then(()=>process.exit(0),e=>{console.error(e);process.exit(1);});
