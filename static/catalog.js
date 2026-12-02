import {element as el} from "./rich-text.js";

const $ = id => document.getElementById(id);
const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
const levelsCount = new Intl.PluralRules("ru");
const levelsLabel = n => `${n} ${{one:"этап", few:"этапа", many:"этапов", other:"этапа"}[levelsCount.select(n)]}`;
const dialog = $("enrol"), form = $("enrol-form");
const catalogTitle = document.title;
let selected = null, enrolVersion = 0, routeVersion = 0, cleanup = null, view = "";
let enrolAttempt = null;

const themeKey = "marshostack:theme";
function applyTheme(value) {
  const dark = value === "dark";
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  $("theme-toggle").setAttribute("aria-pressed", String(dark));
  document.querySelector("meta[name=theme-color]").content = dark ? "#181818" : "#f3f3f0";
}
let savedTheme;
try { savedTheme = localStorage.getItem(themeKey); } catch {}
applyTheme(savedTheme);
$("theme-toggle").addEventListener("click", () => {
  applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  try { localStorage.setItem(themeKey, document.documentElement.dataset.theme); } catch {}
});
window.addEventListener("storage", event => {
  if (event.key === themeKey || event.key === null) applyTheme(event.newValue);
});

async function request(path, options) {
  const res = await fetch(path, options);
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "Не удалось выполнить запрос. Попробуй ещё раз.");
  return data;
}

function button(text, cls, click) {
  const b = el("button", cls, text);
  b.type = "button";
  b.addEventListener("click", click);
  return b;
}

function courseCard(course, index) {
  const card = el("article", "course-card");
  card.dataset.courseId = course.id;
  const art = el("div", `course-art study-${index % 3}`);
  art.setAttribute("aria-hidden", "true");
  art.append(el("span","plate-index", `MS / ${String(index + 1).padStart(2,"0")}`), el("span","plate-cross","＋"));
  const copy = el("div", "card-copy");
  const meta = el("p","card-meta");
  meta.append(el("span","","Авторский курс"), el("span","",levelsLabel(course.levels.length)));
  const b = button("Открыть программу", "card-action", () => openEnrol(course));
  b.setAttribute("aria-label", `Открыть программу: ${course.title}`);
  b.setAttribute("aria-haspopup", "dialog");
  const arrow = el("span","round-arrow","↗");
  arrow.setAttribute("aria-hidden","true");
  b.append(arrow);
  copy.append(meta,el("h3","",course.title),el("p","card-description",course.description),b);
  card.append(art,copy);
  return card;
}

function sessionRow(session) {
  const row = el("a", "saved-row");
  row.href = `#course/${session.id}`;
  const copy = el("span","saved-copy");
  copy.append(el("small","eyebrow",session.course_id ? "По авторской программе" : session.source === "demo" ? "Офлайн пример" : "Живой курс"),
    el("strong","",session.title || session.goal));
  row.append(copy, el("span", "saved-action", "Продолжить →"));
  return row;
}

const sections = [
  {host:$("programs"), path:"/api/courses", render:courseCard, empty:"Пока нет авторских курсов. Ниже можно создать свой маршрут.", error:"Не удалось загрузить каталог."},
  {host:$("sessions"), path:"/api/lessons", render:sessionRow, filter:s => uuid.test(s.id), empty:"Начатых курсов пока нет. Выбери программу или создай свой курс.", error:"Не удалось загрузить начатые курсы."}
];

async function refresh(section) {
  const {host, path, render, filter, empty, error} = section;
  const version = section.version = (section.version || 0) + 1;
  host.setAttribute("aria-busy","true");
  try {
    const data = await request(path);
    if (version !== section.version) return;
    const rows = (filter ? data.filter(filter) : data).map(render);
    host.replaceChildren(...(rows.length ? rows : [el("p","status",empty)]));
  } catch {
    if (version !== section.version) return;
    const msg = el("div","status",error + " ");
    msg.append(button("Повторить","retry",() => refresh(section)));
    host.replaceChildren(msg);
  } finally {
    if (version === section.version) host.setAttribute("aria-busy","false");
  }
}

function updateFields() {
  const experienced = selected && form.elements.entry.value === "experienced";
  $("experience-field").hidden = !experienced;
  $("experience").disabled = !experienced;
  $("experience").required = Boolean(experienced);
  $("custom-goal").disabled = Boolean(selected);
  $("custom-goal").required = !selected;
  $("goal-field").hidden = Boolean(selected);
  $("entry-field").hidden = !selected;
  $("entry-field").disabled = !selected;
  $("authored-note").hidden = !selected || experienced;
  $("model-note").hidden = selected && !experienced;
}

function openEnrol(course) {
  ++enrolVersion;
  enrolAttempt = null;
  selected = course;
  form.reset();
  $("enrol-error").textContent = "";
  for (const id of ["experience","custom-goal"]) $(id).setCustomValidity("");
  $("enrol-submit").disabled = false;
  $("enrol-submit").firstChild.textContent = "Начать курс ";
  $("enrol-kind").textContent = course ? "Авторская программа" : "Живой курс с ИИ";
  $("enrol-title").textContent = course ? course.title : "Создать свой курс";
  $("enrol-desc").textContent = course ? course.description : "Начни с задачи. Модель соберёт маршрут по твоему запросу.";
  $("outline").hidden = !course;
  $("outline").open = false;
  if (course) {
    $("outline").querySelector("summary").textContent = `Программа: ${course.module}`;
    $("outline-levels").replaceChildren(...course.levels.map(level => {
      const item = el("li");
      item.append(el("strong","",level.title),el("p","",level.summary));
      return item;
    }));
  }
  updateFields();
  dialog.showModal();
  dialog.scrollTop = 0;
  $("enrol-close").focus({preventScroll:true});
}

$("custom-start").addEventListener("click",() => openEnrol(null));
$("enrol-close").addEventListener("click",() => dialog.close());
dialog.addEventListener("click", event => {
  if (event.target !== dialog) return;
  const bounds = dialog.getBoundingClientRect();
  if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) dialog.close();
});
form.addEventListener("change", updateFields);
form.addEventListener("input", event => {
  event.target.setCustomValidity?.("");
  $("enrol-error").textContent = "";
});
form.addEventListener("submit", async event => {
  event.preventDefault();
  const submit = $("enrol-submit");
  if (submit.disabled) return;
  const version = enrolVersion;
  const data = {source:"live", mode:form.elements.mode.value, textbook:true};
  const entry = selected ? form.elements.entry.value : null;
  const input = !selected ? $("custom-goal") : entry === "experienced" ? $("experience") : null;
  if (input && !input.value.trim()) {
    input.setCustomValidity("Опиши это своими словами.");
    input.reportValidity();
    return;
  }
  if (selected) {
    data.course_id = selected.id;
    data.course_entry = entry;
    const start = entry === "beginner" ? "Начинаю с нуля." : `Мой опыт: ${input.value.trim()}`;
    data.goal = `${start}\nМоя цель: пройти курс «${selected.title}». Тема: ${selected.module}.`;
  } else data.goal = input.value;
  const payload = JSON.stringify(data);
  if (enrolAttempt?.payload !== payload) enrolAttempt = {payload, id:crypto.randomUUID()};
  data.request_id = enrolAttempt.id;
  submit.disabled = true;
  submit.firstChild.textContent = "Открываем курс… ";
  $("enrol-error").textContent = "";
  try {
    const session = await request("/api/lessons",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
    if (!uuid.test(session?.id)) throw new Error("Сервер не вернул адрес курса. Проверь раздел «Мои курсы».");
    if (version !== enrolVersion || !dialog.open) { refresh(sections[1]); return; }
    dialog.close();
    location.hash = `course/${session.id}`;
  } catch (error) {
    if (version === enrolVersion && dialog.open) $("enrol-error").textContent = error instanceof TypeError ?
      "Не удалось получить ответ сервера. Проверь соединение и попробуй ещё раз." : error.message;
  } finally {
    if (version === enrolVersion) {
      submit.disabled = false;
      submit.firstChild.textContent = "Начать курс ";
    }
  }
});

function showStageError(host) {
  const msg = el("section","reading");
  msg.setAttribute("role","alert");
  msg.append(el("h1","","Не удалось открыть курс"), el("p","","Попробуй ещё раз или вернись в каталог."),
    button("Повторить","action primary",route));
  host.replaceChildren(msg);
}

async function route() {
  const version = ++routeVersion;
  const hash = location.hash, player = hash.startsWith("#course/");
  const id = hash.slice("#course/".length);
  if (dialog.open) dialog.close();
  cleanup?.();
  cleanup = null;
  $("catalog-view").hidden = player;
  $("player-view").hidden = !player;
  for (const [name,active] of [["catalog",!player && hash !== "#saved"],["saved",!player && hash === "#saved"]]) {
    const nav = $(`nav-${name}`);
    if (active) nav.setAttribute("aria-current","page");
    else nav.removeAttribute("aria-current");
  }
  if (!player) {
    if (view === "course") $("player-view").replaceChildren();
    document.title = catalogTitle;
    if (view !== "catalog") {
      const loading = Promise.all(sections.map(refresh));
      if (hash === "#saved") loading.then(() => { if (routeVersion === version) $("saved").scrollIntoView(); });
    }
    view = "catalog";
    if (hash === "#saved" || hash === "#catalog") {
      const section = $(hash.slice(1));
      section.focus({preventScroll:true});
      section.scrollIntoView();
    } else if (version > 1) window.scrollTo(0,0);
    return;
  }
  view = "course";
  document.title = "Учебный курс · MarshoStack 2.0";
  // Give each mount its own host: a late fetch from a previous mount can
  // finish, but cannot paint over the course the learner is looking at.
  const host = el("div","course-stage");
  host.id = "course-stage";
  host.tabIndex = -1;
  $("player-view").replaceChildren(host);
  const loading = el("p","status","Открываем курс…");
  loading.setAttribute("role","status");
  host.append(loading);
  window.scrollTo(0,0);
  host.focus({preventScroll:true});
  try {
    if (!uuid.test(id)) throw new Error("invalid id");
    const {mountCourse} = await import("./course-player.js");
    if (version !== routeVersion) return;
    const dispose = await mountCourse(id,host);
    loading.remove();
    if (typeof dispose === "function") {
      if (version === routeVersion) cleanup = dispose;
      else dispose();
    }
  } catch {
    if (version === routeVersion) showStageError(host);
  }
}

document.querySelector(".skip").addEventListener("click",event => {
  event.preventDefault();
  $("main").focus();
});
window.addEventListener("hashchange",route);
route();
