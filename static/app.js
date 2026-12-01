const screen = document.querySelector("#screen");
const workspace = document.querySelector("#workspace");
const status = document.querySelector("#status");
const viewLabels = { home: "Обзор", studio: "Learning Studio", map: "SkillMap", battle: "Knowledge Battle", review: "Повторение" };
const topicLabels = { unseen: "Не изучено", active: "В процессе", mastered: "Освоено" };
const modeLabels = { guided: "Guided Learning", discovery: "Discovery Mode" };
const demoLabel = "Офлайн-пример · без ИИ";
let config = { live_available: false, demo_goal: "Научиться складывать дроби с разными знаменателями" };
let lesson = null;
let view = "home";
let busy = false;
let expanded = null;
let recent = [];
let goalDraft = "";

function el(tag, className = "", text = "") {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

function button(text, fn, primary = false, attrs = {}) {
  const control = el("button", `button${primary ? " primary" : ""}`, text);
  control.type = "button";
  Object.entries(attrs).forEach(([name, value]) => control.setAttribute(name, value));
  if (fn) control.addEventListener("click", fn);
  return control;
}

function badge(text, variant = "") {
  return el("span", `pill ${variant}`, text);
}

function alert(message = "", error = false) {
  status.textContent = message;
  status.dataset.error = String(error);
}

async function api(path, body) {
  const response = await fetch(path, body ? {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  } : undefined);
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(typeof data.detail === "string" ? data.detail : "Проверьте введённые данные.");
    error.status = response.status;
    throw error;
  }
  return data;
}

async function working(text, task, control) {
  if (busy) return;
  busy = true;
  workspace.setAttribute("aria-busy", "true");
  if (control) control.disabled = true;
  alert(text);
  try {
    await task();
    alert();
    render();
  } catch (error) {
    alert(error.message || "Не удалось связаться с сервером.", true);
  } finally {
    busy = false;
    workspace.removeAttribute("aria-busy");
    if (control) control.disabled = false;
  }
}

function activateLesson(value) {
  lesson = value;
  const url = new URL(location.href);
  url.searchParams.set("lesson", lesson.id);
  history.replaceState(null, "", url);
}

async function openLesson(id, control) {
  await working("Открываем урок…", async () => {
    activateLesson(await api(`/api/lessons/${id}`));
    view = "studio";
  }, control);
}

function start(source, control) {
  const goal = source === "demo" ? config.demo_goal : goalDraft.trim();
  if (!goal) return;
  return working(source === "live" ? "ИИ готовит первый вопрос диагностики…" : "Открываем офлайн-пример…", async () => {
    activateLesson(await api("/api/lessons", { goal, source }));
    recent = [lesson, ...recent.filter(item => item.id !== lesson.id)].slice(0, 30);
    expanded = null;
    view = "studio";
  }, control);
}

const pendingText = {
  answer: "Проверяем ответ…", choose_mode: "Готовим учебный шаг…", next: "Готовим учебный шаг…",
  hint: "Подбираем подсказку…", practice: "Готовим практическую задачу…",
  battle_start: "Проверяем, подходит ли тема для дискуссии…",
  battle_reply: "Готовим ответ на ваш довод…", battle_finish: "Подводим итог…",
};

function action(kind, fields = {}, control, successView) {
  if (!lesson) return;
  return working(pendingText[kind] || "Обновляем урок…", async () => {
    try {
      lesson = await api(`/api/lessons/${lesson.id}/actions`, {
        request_id: crypto.randomUUID(), revision: lesson.revision, kind, ...fields,
      });
    } catch (error) {
      if (error.status === 409) {
        lesson = await api(`/api/lessons/${lesson.id}`);
        render();
      }
      throw error;
    }
    if (successView) view = successView;
  }, control);
}

function go(next, focus = true) {
  if (busy) return;
  if (next === "review" && lesson) {
    working("Проверяем сроки повторений…", async () => {
      lesson = await api(`/api/lessons/${lesson.id}`);
      view = next;
    }).then(() => { if (focus) workspace.focus(); });
    return;
  }
  view = next;
  alert();
  render();
  if (focus) workspace.focus();
}

document.querySelectorAll("[data-view]").forEach(control => {
  control.addEventListener("click", () => go(control.dataset.view));
});

function setTheme(dark) {
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  document.querySelector("#theme").setAttribute("aria-pressed", String(dark));
  document.querySelector("#theme").setAttribute("aria-label", dark ? "Светлая тема" : "Тёмная тема");
  document.querySelector("#theme-label").textContent = dark ? "Светлая тема" : "Тёмная тема";
  localStorage.setItem("marsho-theme", dark ? "dark" : "light");
}

setTheme((localStorage.getItem("marsho-theme") || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark");
document.querySelector("#theme").addEventListener("click", () => setTheme(document.documentElement.dataset.theme !== "dark"));

function sectionHead(eyebrow, title, lead) {
  const header = el("header", "section-head");
  header.append(el("p", "eyebrow", eyebrow), el("h1", "", title));
  if (lead) header.append(el("p", "lead", lead));
  return header;
}

function panel(title, text, kind = "") {
  const section = el("section", `panel ${kind}`);
  if (title) section.append(el("h2", "", title));
  if (text) section.append(el("p", "lead prose", text));
  return section;
}

function home() {
  const root = el("div");
  const hero = el("section", "hero");
  const copy = el("div", "hero-main");
  copy.append(el("p", "eyebrow", "Персональный маршрут"), el("h1", "", "Учитесь от цели, а не с первой главы."),
    el("p", "lead", "Опишите, что хотите понять. Короткая диагностика подскажет, с каких идей начать и как связать их между собой."));
  const form = el("form", "goal-form");
  const label = el("label", "field", "Ваша учебная цель");
  const input = el("textarea");
  input.maxLength = 180;
  input.required = true;
  input.placeholder = "Например, понять, как складывать дроби";
  input.value = goalDraft;
  input.addEventListener("input", () => { goalDraft = input.value; });
  label.append(input);
  form.append(label);
  const suggestions = el("div", "actions");
  const example = el("button", "chip", "Подставить пример: дроби");
  example.type = "button";
  example.addEventListener("click", () => { goalDraft = config.demo_goal; input.value = goalDraft; input.focus(); });
  suggestions.append(example);
  form.append(suggestions);
  const actions = el("div", "actions");
  const live = button("Начать с ИИ ↗", null, config.live_available);
  live.type = "submit";
  live.disabled = !config.live_available;
  const offline = button("Открыть офлайн-пример", event => start("demo", event.currentTarget), !config.live_available);
  actions.append(...(config.live_available ? [live, offline] : [offline, live]));
  form.append(actions, el("p", "fine", config.live_available ?
    "Режим с ИИ использует настроенную модель. Офлайн-пример — готовый урок без обращения к модели." :
    "Провайдер ИИ не настроен. Офлайн-пример работает на готовом уроке о дробях, без нейросети."));
  form.addEventListener("submit", event => { event.preventDefault(); if (config.live_available) start("live", live); });
  copy.append(form);

  const art = el("div", "hero-art");
  art.append(el("div", "eyebrow", "Карта маршрута"));
  const graphic = el("img");
  graphic.src = "/static/route.svg";
  graphic.alt = "";
  graphic.width = 420;
  graphic.height = 340;
  art.append(graphic, el("p", "art-caption", "Каждая проверенная идея — опора для следующей."));
  hero.append(copy, art);
  root.append(hero);
  if (recent.length) {
    const recents = panel("Возобновить урок");
    recents.classList.add("goal-form");
    const links = el("div", "actions");
    recent.slice(0, 5).forEach(item => {
      links.append(button(item.source === "demo" ? "Дроби · офлайн-пример" : item.goal, event => openLesson(item.id, event.currentTarget)));
    });
    recents.append(links);
    root.append(recents);
  }
  const features = el("section", "features");
  features.setAttribute("aria-label", "Как устроено обучение");
  [
    ["01 / Понять", "Guided Learning", "Пройдите одно короткое объяснение и проверьте, как применить идею."],
    ["02 / Найти", "Discovery Mode", "Сначала попробуйте решить сами. Если застрянете, возьмите подсказку."],
    ["03 / Обосновать", "Knowledge Battle", "Защитите довод по изученной теме и проверьте контраргумент."],
  ].forEach(([index, title, text]) => {
    const tile = el("article", "tile");
    tile.append(el("p", "eyebrow", index), el("h2", "", title), el("p", "", text));
    features.append(tile);
  });
  root.append(features);
  return root;
}

function empty(title, text) {
  const root = el("div", "stack");
  root.append(sectionHead("Ваша студия", title, text));
  root.append(button("Задать учебную цель", () => go("home"), true));
  return root;
}

function modeButtons(container) {
  const controls = el("div", "actions");
  Object.entries(modeLabels).forEach(([mode, label]) => {
    controls.append(button(label, event => action("choose_mode", { mode }, event.currentTarget, "studio"),
      (lesson.mode || "guided") === mode,
      { title: mode === "guided" ? "Сначала теория, потом проверка" : "Сначала ваша попытка, помощь по запросу" }));
  });
  container.append(controls);
}

function sidebarPath() {
  const side = panel("Ваш маршрут", lesson.topics.length ? "" : "Появится после двух вопросов диагностики.");
  if (lesson.topics.length) {
    const list = el("ol", "path-list");
    lesson.topics.forEach(t => {
      const item = el("li");
      item.append(el("span", `dot ${t.status}`),
        button(t.title, () => { expanded = t.id; go("map"); }, false, { "aria-label": `${t.title}: ${topicLabels[t.status]}` }));
      list.append(item);
    });
    side.append(list, button("Открыть SkillMap", () => go("map")));
  }
  return side;
}

function renderCard(card) {
  const box = panel("");
  const topic = lesson.topics.find(t => t.id === card.topic_id);
  const diagnostic = card.kind === "diagnostic";
  const reviewing = card.kind === "review";
  box.append(el("p", "eyebrow", diagnostic ? `Диагностика · ${lesson.diagnostic_step} из 2` :
    reviewing ? "Повторение" : card.kind === "practice" ? "Самостоятельная практика" :
      card.theory ? "Шаг урока" : "Самостоятельное исследование"));
  box.append(el("h2", "", diagnostic ? "Найдём точку старта" : topic?.title || "Учебный шаг"));
  if (card.theory) {
    const theory = el("div", "theory");
    theory.append(el("strong", "", "Идея"), el("p", "prose", card.theory));
    box.append(theory);
  }
  box.append(el("p", "prose", card.prompt));
  const form = el("form", "answer-form");
  let openInput = null;
  if (card.answer_kind === "choice") {
    card.options.forEach(option => {
      const label = el("label", "option");
      const radio = el("input");
      radio.type = "radio";
      radio.name = "option";
      radio.value = option.id;
      radio.required = true;
      label.append(radio, el("span", "", option.text));
      form.append(label);
    });
  } else {
    const label = el("label", "field", "Ваш ответ");
    openInput = el("textarea");
    openInput.required = true;
    openInput.maxLength = 1400;
    openInput.placeholder = "Напишите, к чему пришли";
    label.append(openInput);
    form.append(label);
  }
  const controls = el("div", "actions");
  const submit = button(diagnostic ? "Ответить →" : "Проверить ответ →", null, true);
  submit.type = "submit";
  controls.append(submit);
  if (reviewing) {
    controls.append(button("Отложить", event => action("review_later", { item_id: card.id }, event.currentTarget)));
  } else if (!card.theory && !diagnostic && card.hints.length < 3) {
    function requestHint(event, useLive = false) {
      const draft = openInput?.value;
      action("hint", { item_id: card.id, answer: draft || "", use_live: useLive }, event.currentTarget).then(() => {
        const newInput = screen.querySelector(".answer-form textarea");
        if (draft && newInput) newInput.value = draft;
      });
    }
    controls.append(button("Взять подсказку", requestHint));
    if (lesson.source === "demo" && config.live_available)
      controls.append(button("Подсказка от ИИ", event => requestHint(event, true)));
  }
  if (card.kind === "study" && !card.theory) controls.append(button(
    "Показать объяснение", event => action("show_theory", { item_id: card.id }, event.currentTarget)));
  form.append(controls);
  form.addEventListener("submit", event => {
    event.preventDefault();
    const fields = card.answer_kind === "choice" ? { option_id: new FormData(form).get("option") } : { answer: openInput.value };
    action(reviewing ? "review_answer" : "answer", { item_id: card.id, ...fields }, submit);
  });
  box.append(form);
  if (card.hints.length) {
    const hintBox = el("div", "theory");
    hintBox.append(el("strong", "", "Подсказки"));
    card.hints.forEach((value, i) => hintBox.append(el("p", "prose", `${i + 1}. ${value}`)));
    box.append(hintBox);
  }
  return box;
}

function studio() {
  if (!lesson) return empty("Learning Studio", "Задайте цель, чтобы пройти диагностику и начать урок.");
  const root = el("div");
  root.append(sectionHead("Learning Studio", lesson.goal, lesson.source === "demo" ?
    `${demoLabel}. Вопросы и объяснения подготовлены заранее.${config.live_available ? " Подсказку от ИИ можно запросить отдельно." : ""}` :
    "Урок с настроенной моделью."));
  const grid = el("div", "content-grid");
  const work = el("div", "stack");
  if (lesson.feedback) {
    const feedback = panel(lesson.feedback.title, lesson.feedback.text, `feedback ${lesson.feedback.tone}`);
    if (lesson.feedback.theory) feedback.append(el("p", "theory prose", lesson.feedback.theory));
    work.append(feedback);
  }
  if (lesson.card) work.append(renderCard(lesson.card));
  else if (lesson.phase === "complete") {
    const done = panel("Маршрут пройден", "Все темы проверены. Можно вернуться к материалу или обсудить изученное.");
    const actions = el("div", "actions");
    actions.append(button("Посмотреть карту", () => go("map"), true), button("Открыть Knowledge Battle", () => go("battle")));
    done.append(actions);
    work.append(done);
  } else {
    const next = lesson.topics.find(t => t.id === lesson.current);
    const current = panel(lesson.phase === "plan" ? "Маршрут готов" : next?.title || "Продолжить урок",
      lesson.phase === "plan" ? lesson.assessment : next?.summary);
    if (lesson.phase === "plan") current.append(el("p", "fine", "Guided: сначала объяснение. Discovery: сначала ваша попытка."));
    if (lesson.mode) {
      const controls = el("div", "actions");
      controls.append(button(`${lesson.feedback?.title === "Разберём этот шаг" ? "Другой пример" : "Продолжить"} →`,
        event => action("next", {}, event.currentTarget), true));
      const alternate = lesson.mode === "guided" ? "discovery" : "guided";
      controls.append(button(`Перейти в ${modeLabels[alternate]}`,
        event => action("choose_mode", { mode: alternate }, event.currentTarget)));
      current.append(controls);
    } else modeButtons(current);
    work.append(current);
  }
  grid.append(work, sidebarPath());
  root.append(grid);
  return root;
}

function map() {
  if (!lesson || !lesson.topics.length) {
    const root = empty("Карта обучения", "Карта появится после диагностики. Она показывает порядок тем и связи между ними.");
    if (lesson) root.lastElementChild.replaceWith(button("К диагностике", () => go("studio"), true));
    return root;
  }
  const root = el("div");
  root.append(sectionHead("SkillMap 2.0", "Карта обучения", "Выберите тему, чтобы увидеть предпосылки, изученный материал и доступные действия."));
  const legend = el("ul", "legend");
  Object.entries(topicLabels).forEach(([key, title]) => {
    const item = el("li");
    item.append(el("span", `dot ${key}`), el("span", "", title));
    legend.append(item);
  });
  root.append(legend);
  const list = el("div", "stack");
  lesson.topics.forEach((topic, index) => {
    const block = el("section", `topic${topic.id === lesson.current ? " current" : ""}`);
    const toggle = el("button", "topic-toggle");
    toggle.type = "button";
    const isOpen = expanded === topic.id;
    toggle.setAttribute("aria-expanded", String(isOpen));
    toggle.setAttribute("aria-controls", `details-${topic.id}`);
    toggle.append(el("span", "topic-index", String(index + 1).padStart(2, "0")), el("strong", "", topic.title),
      badge(topicLabels[topic.status], topic.status), el("span", "", isOpen ? "−" : "+"));
    toggle.addEventListener("click", () => {
      expanded = isOpen ? null : topic.id;
      render();
      screen.querySelector(`[aria-controls="details-${topic.id}"]`)?.focus();
    });
    block.append(toggle);
    if (topic.requires.length) block.append(el("p", "topic-deps",
      `После: ${topic.requires.map(id => lesson.topics.find(t => t.id === id)?.title).filter(Boolean).join(", ")}`));
    const details = el("div", "topic-content");
    details.id = `details-${topic.id}`;
    details.hidden = !isOpen;
    if (isOpen) {
      details.append(el("p", "lead", topic.summary));
      if (topic.material) {
        details.append(el("p", "theory prose", topic.material));
        const controls = el("div", "actions");
        controls.append(button("Практиковаться", event => action("practice", { topic_id: topic.id }, event.currentTarget, "studio")),
          button("Обсудить", () => go("battle")));
        controls.firstElementChild.disabled = Boolean(lesson.card);
        details.append(controls);
      } else if (topic.id === lesson.current) details.append(button("К текущему шагу", () => go("studio"), true));
    }
    block.append(details);
    list.append(block);
  });
  root.append(list);
  if (lesson.topics.some(t => t.material)) {
    const actions = el("div", "actions");
    const download = el("a", "button", "Скачать конспект · Markdown");
    download.href = `/api/lessons/${lesson.id}/notes.md`;
    actions.append(download);
    root.append(actions);
  }
  return root;
}

function review() {
  if (!lesson) return empty("Повторение", "После освоения первой темы здесь появятся короткие задания.");
  const root = el("div", "stack");
  root.append(sectionHead("Memory Engine", "Проверьте, что осталось в памяти", "Повторение не меняет отметки на карте и не прерывает урок."));
  const data = lesson.review;
  if (data.feedback) root.append(panel(data.feedback.title, data.feedback.text, `feedback ${data.feedback.tone}`));
  if (data.card) root.append(renderCard(data.card));
  else if (data.due.length) {
    const box = panel("Пора повторить", "Выберите одну из тем и ответьте на короткий вопрос.");
    const controls = el("div", "actions");
    lesson.topics.filter(t => data.due.includes(t.id)).forEach(t => controls.append(
      button(t.title, event => action("review_start", { topic_id: t.id }, event.currentTarget))));
    box.append(controls);
    root.append(box);
  } else {
    root.append(panel(data.next_due ? "Сегодня всё готово" : "Пока нет освоенных тем", data.next_due
      ? "Когда подойдёт срок, здесь появятся карточки. Сейчас можно продолжить урок."
      : "Первое повторение появится после успешной проверки темы."));
  }
  return root;
}

function battle() {
  if (!lesson) return empty("Knowledge Battle", "Дискуссия открывается, когда есть изученная тема.");
  const root = el("div");
  const mastered = lesson.topics.filter(t => t.status === "mastered");
  const talk = lesson.battle;
  const liveTalk = (talk?.source || lesson.source) === "live";
  root.append(sectionHead("Knowledge Battle", "Проверьте силу аргумента", liveTalk
    ? `Защитите свою позицию, разберите возражение или поправьте ИИ.${lesson.source === "demo" ? " Материал и первый вопрос подготовлены заранее. На ваши доводы отвечает модель." : ""}`
    : `${demoLabel}. Если выбрать офлайн-дискуссию, реплики будут сценарными.`));
  if (!mastered.length) {
    const box = panel("Сначала освойте тему", "Закончите проверку в Learning Studio. После этого тема появится здесь.");
    box.append(button("Вернуться к уроку", () => go("studio"), true));
    root.append(box);
    return root;
  }
  const stack = el("div", "stack");
  if (talk) {
    const context = panel(lesson.topics.find(t => t.id === talk.topic_id)?.title || "Дискуссия");
    const transcript = el("div", "stack");
    transcript.setAttribute("aria-label", "Реплики дискуссии");
    talk.messages.forEach(m => {
      const card = el("article", `message ${m.role}`);
      card.append(el("strong", "", m.role === "learner" ? "Ваш довод" : liveTalk ? "ИИ-собеседник" : "Офлайн-собеседник"),
        el("p", "prose", m.text));
      transcript.append(card);
    });
    if (talk.summary) {
      const summary = el("article", "message");
      summary.append(el("strong", "", "Итог"), el("p", "prose", talk.summary));
      transcript.append(summary);
    }
    context.append(transcript);
    if (talk.open) {
      const form = el("form", "answer-form");
      const label = el("label", "field", "Ваш аргумент");
      const input = el("textarea");
      input.required = true;
      input.maxLength = 1400;
      input.placeholder = "Я считаю, что… потому что…";
      label.append(input);
      const controls = el("div", "actions");
      const send = button("Отправить довод", null, true);
      send.type = "submit";
      controls.append(send, button("Завершить дискуссию", event => action("battle_finish", {}, event.currentTarget)));
      form.append(label, controls);
      form.addEventListener("submit", event => { event.preventDefault(); action("battle_reply", { answer: input.value }, send); });
      context.append(form);
    }
    stack.append(context);
  }
  if (!talk?.open) {
    const chooser = panel("Выберите изученную тему", "Приложение предложит вопрос, если по теме есть что аргументированно обсудить.");
    const options = el("div", "actions");
    mastered.forEach(t => {
      options.append(button(t.title, event => action("battle_start", { topic_id: t.id }, event.currentTarget)));
      if (lesson.source === "demo" && config.live_available)
        options.append(button(`${t.title} · с ИИ`, event => action("battle_start", { topic_id: t.id, use_live: true }, event.currentTarget)));
    });
    chooser.append(options);
    stack.append(chooser);
  }
  root.append(stack);
  return root;
}

function render() {
  document.querySelector("#trail").textContent = viewLabels[view];
  document.querySelectorAll("[data-view]").forEach(control => {
    if (control.dataset.view === view) control.setAttribute("aria-current", "page");
    else control.removeAttribute("aria-current");
  });
  screen.replaceChildren({ home, studio, map, battle, review }[view]());
}

async function init() {
  const indicator = document.querySelector("#connection");
  try {
    config = await api("/api/status");
    recent = await api("/api/lessons");
    const id = new URL(location.href).searchParams.get("lesson");
    if (id && /^[a-f0-9-]{36}$/i.test(id)) {
      lesson = await api(`/api/lessons/${id}`);
      view = "studio";
    }
  } catch (error) {
    alert(error.message || "Приложение не ответило.", true);
  }
  indicator.dataset.live = String(config.live_available);
  indicator.replaceChildren(el("i"), document.createTextNode(config.live_available ? "ИИ настроен" : "Офлайн-доступ"));
  render();
}

init();
