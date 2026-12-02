// Uses the existing Chrome / puppeteer-core installation; no frontend dependencies.
const assert = require("node:assert/strict");
const {mkdirSync} = require("node:fs");
const {join, resolve} = require("node:path");
const pp = require(process.env.PUPPETEER_CORE || "puppeteer-core");
const root = new URL(process.env.MARSHO_TEST_URL || "http://127.0.0.1:3009/");
assert.match(root.href, /^http:\/\/(?:localhost|127\.0\.0\.1):\d+\/$/);
const output = resolve(process.env.MARSHO_SCREENSHOTS || "docs/design");

async function run(){
  const browser = await pp.launch({executablePath:process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe", headless:true,pipe:true});
  try {
    const page = await browser.newPage();
    const failures = [];
    page.on("pageerror", e => failures.push(e.message));
    page.on("response", r => {if(r.status() >= 400) failures.push(`${r.status()} ${new URL(r.url()).pathname}`);});
    const shot = (name, more={}) => page.screenshot({path:join(output, `${name}.webp`),type:"webp",quality:86,...more});
    mkdirSync(output,{recursive:true});
    if(process.argv.includes("--capture-studio")){
      // Capture instructional sample content on an explicitly isolated scripted browser server.
      assert.equal(root.port,"38150");
      await page.setViewport({width:1152,height:720});
      await page.evaluateOnNewDocument(()=>localStorage.setItem("marshostack:theme","light"));
      await page.goto(root.href,{waitUntil:"networkidle0"});
      const shoot = name => page.screenshot({path:resolve(`static/art/studio-${name}.webp`),type:"webp",quality:88});
      await page.type("#message","Хочу изучить Python с нуля. Никогда не программировал и ничего не знаю");
      await page.keyboard.press("Enter");
      await page.waitForSelector(".lesson-turn",{visible:true});
      await page.waitForFunction(()=>document.querySelector("#transcript").getAttribute("aria-busy")==="false");
      await page.$eval(".lesson-turn", el=>el.scrollIntoView({block:"start"}));
      await shoot("lesson");
      await page.click(".followups button");
      await page.waitForSelector("#active-card",{visible:true});
      await shoot("task");
      await page.click("#slash");
      await page.waitForSelector("#cmd-map",{visible:true});
      await shoot("commands");
      await page.click("#cmd-map");
      await page.waitForSelector("#panel[open]",{visible:true});
      await shoot("map");
      console.log("Captured four real workspace views using an isolated sample lesson.");
      return;
    }
    await page.setViewport({width:1440,height:940});
    await page.goto(new URL("static/freedom.html",root).href,{waitUntil:"networkidle0"});
    await page.evaluate(()=>document.fonts.ready);
    assert.equal(await page.$("#comparison"),null);
    assert.equal(await page.$eval("#studio + section", section=>section.id),"technology");
    assert.deepEqual(await page.$$eval(".technology-grid h3", headings=>headings.map(n=>n.textContent)),
      ["HTML","CSS","JavaScript","Python","FastAPI","SQLite","OpenRouter"]);
    assert.deepEqual(await page.$$eval(".technology-ai dt", terms=>terms.map(n=>n.textContent)),
      ["ChatGPT","OpenCode","Superpowers"]);
    await shot("desktop");
    const motion = () => page.$$eval(".vapor i",nodes=>nodes.map(n=>[getComputedStyle(n).animationDuration,getComputedStyle(n).transform]));
    const first = await motion();
    assert.equal(new Set(first.map(row=>row[0])).size,3);
    await page.waitForFunction(first=>[...document.querySelectorAll(".vapor i")].every((n,i)=>getComputedStyle(n).transform!==first[i][1]),{},first);
    await page.click('.mast-links [href="#modes"]');
    await page.waitForFunction(()=>location.hash==="#modes");
    await page.waitForFunction(()=>!document.querySelector("#modes").getAnimations().some(a=>a.playState==="running"));
    await shot("modes");
    await page.click('[data-topic="2"]');
    assert.match(await page.$eval(".map-detail",n=>n.textContent),/Не изучено/);
    for (const name of ["task","commands","map","lesson"]){
      await page.click(`[data-preview="${name}"]`);
      await page.waitForFunction(n=>{const img=document.querySelector("#product-image");return img.complete && img.naturalWidth && img.src.endsWith(`studio-${n}.webp`);},{},name);
    }
    await page.click("details summary");
    assert.ok(await page.$("details[open]"));
    await page.emulateMediaFeatures([{name:"prefers-reduced-motion",value:"reduce"}]);
    await page.evaluate(()=>window.scrollTo(0,0));
    await shot("page",{fullPage:true});
    assert.equal(await page.$eval(".vapor i",n=>getComputedStyle(n).animationName),"none");
    for(const width of [320,390,768,1024,1440]){
      await page.setViewport({width,height:844});
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),`overflow at ${width}`);
      if(width!==390) continue;
      const bounds=await page.$eval(".hero-actions .action",n=>n.getBoundingClientRect().bottom);
      assert.ok(bounds<844);
      await shot("mobile");
      await page.click(".menu-toggle");
      await page.click('#mobile-menu [href="#path"]');
      assert.equal(await page.$eval("#mobile-menu",n=>n.open),false);
      assert.equal(new URL(page.url()).hash,"#path");
    }
    await page.setViewport({width:1280,height:720});
    for (const id of ["technology"]) {
      await page.$eval(`#${id}`, node=>node.scrollIntoView());
      const bounds = await page.$eval(`#${id}`, node=>{
        const area=node.getBoundingClientRect(), content=node.firstElementChild.getBoundingClientRect();
        return {height:area.height, top:content.top, bottom:content.bottom};
      });
      assert.ok(bounds.height>=720 && bounds.top>=-1 && bounds.bottom<=721,JSON.stringify({id,...bounds}));
      await shot(id);
    }
    await Promise.all([page.waitForNavigation({waitUntil:"networkidle0"}),page.click("#technology .action")]);
    await page.waitForSelector("#composer",{visible:true});
    await page.waitForFunction(()=>{const n=document.querySelector("#slash"),r=n.getBoundingClientRect();return n.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));});
    await page.click("#slash");
    await page.waitForSelector("#cmd-map",{visible:true});
    assert.deepEqual(failures,[]);
    console.log("Chrome passed: landing, local images, 3 moving layers, reduced motion, navigation, map, 4 previews, FAQ, mobile menu, 320–1440px, workspace CTA and slash menu.");
  }finally{const proc=browser.process();await browser.disconnect();proc?.kill();}
}
run().then(()=>process.exit(0),e=>{console.error(e);process.exit(1);});
