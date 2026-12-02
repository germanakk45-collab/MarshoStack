// Standalone catalog acceptance fixture. No running backend, provider or learner data.
const assert = require("node:assert/strict");
const { readFile } = require("node:fs/promises");
const { join, extname } = require("node:path");
const chrome = require(process.env.PUPPETEER_CORE || "puppeteer-core");
const root = "http://127.0.0.1:38159/";
const uuid = "00000000-0000-4000-8000-000000000001";
const requestId = /^[a-f\d]{8}-[a-f\d]{4}-4[a-f\d]{3}-[89ab][a-f\d]{3}-[a-f\d]{12}$/i;
const course = {id:"python", title:"Python: учёт в мастерской", module:"Переменные и условия",
  description:"От изменения остатка до обработки заказа.", levels:[{title:"Остаток", summary:"Сохрани число в переменной."}]};
const types = {".html":"text/html; charset=utf-8", ".css":"text/css", ".js":"text/javascript", ".webp":"image/webp", ".svg":"image/svg+xml", ".woff2":"font/woff2"};

(async () => {
  const browser = await chrome.launch({executablePath:process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe", headless:true, pipe:true});
  try {
    const page = await browser.newPage(), posts = [], errors = [];
    let loseResponse = false;
    page.on("pageerror", e => errors.push(e.message));
    await page.setRequestInterception(true);
    page.on("request", async req => {
      if (!req.url().startsWith(root)) return req.abort();
      const path = new URL(req.url()).pathname;
      const json = body => req.respond({contentType:"application/json", body:JSON.stringify(body)});
      if (path === "/api/courses") return json([course]);
      if (path === "/api/lessons") {
        if (req.method() === "GET") return json(posts.length ? [{id:uuid, source:"live", title:course.title, goal:"Учиться"}] : []);
        posts.push(JSON.parse(req.postData()));
        if (loseResponse) { loseResponse = false; return req.abort("connectionreset"); }
        return json({id:uuid});
      }
      if (path === "/static/course-player.js") return req.respond({contentType:"text/javascript", body:`
        export async function mountCourse(id, host) {
          if (window.holdMount) await new Promise(resolve => { window.releaseMount = resolve; });
          host.append('Открыт курс ' + id);
          return () => { window.cleaned = (window.cleaned || 0) + 1 };
        }`});
      const name = path === "/" ? "courses.html" : path.slice("/static/".length);
      if (path !== "/" && !path.startsWith("/static/")) return req.abort();
      try { return await req.respond({contentType:types[extname(name)], body:await readFile(join(__dirname,"../static",name))}); }
      catch { return req.respond({status:404}); }
    });
    await page.setViewport({width:390,height:844});
    await page.emulateMediaFeatures([{name:"prefers-reduced-motion",value:"reduce"}]);
    await page.goto(root);
    assert.equal(await page.title(), "Каталог курсов · MarshoStack 2.0");
    const card = "[data-course-id='python'] button";
    await page.waitForSelector(card);
    const fits = () => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
    assert.ok(await fits(), "Catalog overflows at 390px");
    assert.equal(await page.$("a[href^='#course/']"), null);
    await page.click(card);
    const drawerText = () => page.$eval("#enrol",node => node.innerText);
    const beginnerText = await drawerText();
    assert.match(beginnerText,/локально/i,"Explain local authored grading before enrolment");
    assert.match(beginnerText,/если модель подключена/i);
    assert.match(beginnerText,/ответ.{0,80}цел.{0,80}контекст/is);
    assert.doesNotMatch(beginnerText,/нужна подключённая модель/i);
    await page.click("label:has([value='experienced'])");
    assert.doesNotMatch(await drawerText(),/локально/i);
    await page.click("#enrol-submit");
    assert.equal(posts.length, 0, "Blank experience must not start a course");
    await page.type("#experience","Умею читать условия.");
    await page.click("label:has([value='discovery'])");
    assert.ok(await fits(), "Drawer overflows at 390px");
    await page.click("#enrol-submit");
    const mounted = () => page.waitForFunction(id => document.querySelector("#course-stage")?.textContent.includes(id), {}, uuid);
    await mounted();
    assert.equal(posts[0].course_id, "python");
    assert.equal(posts[0].course_entry, "experienced");
    assert.equal(posts[0].textbook,true);
    assert.match(posts[0].goal,/Умею читать условия/);
    assert.match(posts[0].goal,/Python/);
    assert.doesNotMatch(posts[0].goal,/с нуля/i);
    assert.equal(posts[0].mode,"discovery");
    await page.goBack();
    await page.waitForSelector(card,{visible:true});
    await page.waitForSelector(`a[href='#course/${uuid}']`);
    assert.equal(await page.evaluate(()=>window.cleaned),1);
    await page.click(card);
    const loseNextResponse = async () => {
      loseResponse = true;
      await page.click("#enrol-submit");
      await page.waitForFunction(()=>document.querySelector("#enrol-error").textContent && !document.querySelector("#enrol-submit").disabled);
    };
    await loseNextResponse();
    assert.match(posts[1].request_id, requestId, "A lost response must be retryable by request UUID");
    await page.click("#enrol-submit");
    await mounted();
    assert.equal(posts[1].course_entry, "beginner");
    assert.match(posts[1].goal, /с нуля/i);
    assert.deepEqual(posts[2],posts[1],"Retry after lost response must repeat the same request ID and payload");
    await page.goBack();
    await page.setViewport({width:1440,height:940});
    await page.click("#custom-start");
    const goal = "  Хочу научиться писать стихи.  ";
    await page.type("#custom-goal","Хочу писать");
    await loseNextResponse();
    await page.$eval("#custom-goal", field => field.select());
    await page.type("#custom-goal",goal);
    await loseNextResponse();
    assert.match(posts[3].request_id, requestId);
    assert.match(posts[4].request_id, requestId);
    assert.notEqual(posts[3].request_id, posts[4].request_id, "Edited goal starts a different attempt");
    await page.click("#enrol-close");
    await page.click("#custom-start");
    await page.type("#custom-goal",goal);
    await page.click("#enrol-submit");
    await mounted();
    const {request_id, ...custom} = posts[5];
    assert.match(request_id, requestId);
    assert.notEqual(request_id,posts[4].request_id,"Reopening the drawer starts a fresh attempt");
    assert.deepEqual(custom,{source:"live",mode:"guided",textbook:true,goal});
    // Leave while the next mount is waiting; its result must never replace the catalog.
    await page.evaluate(() => { window.holdMount = true; location.hash = "course/00000000-0000-4000-8000-000000000002"; });
    await page.waitForFunction(()=>typeof window.releaseMount === "function");
    const disposed = await page.evaluate(()=>window.cleaned);
    await page.click("#nav-saved");
    await page.waitForSelector("#saved",{visible:true});
    await page.evaluate(()=>window.releaseMount());
    await page.waitForFunction(n => window.cleaned === n + 1,{},disposed);
    assert.equal(await page.$("#player-view #course-stage"),null);
    assert.ok(await fits(), "Catalog overflows at 1440px");
    assert.deepEqual(errors,[]);
    console.log("Catalog layout, saved courses, routing, grading disclosure and enrolment retries passed.");
  } finally {
    const process = browser.process();
    await browser.disconnect();
    process?.kill();
  }
})().then(()=>process.exit(0), err => {console.error(err); process.exit(1);});
