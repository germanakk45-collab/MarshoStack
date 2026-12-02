import {element as el, rich} from "./rich-text.js";
import {button, modeLabels} from "./chat-view.js";

const mounts = new WeakMap();
const phaseNames = {
  intro: "Начало маршрута", clarify: "Уточнение цели", diagnosis: "Диагностика",
  plan: "Учебный маршрут", learning: "Обучение", complete: "Маршрут пройден",
};
const cardNames = {
  diagnostic: "Диагностика", study: "Проверка понимания", practice: "Практика", review: "Повторение",
};
const levelNames = {active: "Текущий", mastered: "Пройден", unseen: "Впереди"};
const toolNames = {notes: "Конспект", battle: "Knowledge Battle", review: "Повторение"};
const stageNames = {check: "Проверка понимания", context: "Задача в контексте", practice: "Самостоятельная практика"};
const blockNames = {explanation: "Объяснение", example: "Пример", exercise: "Упражнение",
  feedback: "Разбор", route: "Маршрут", question: "Вопрос"};
const number = i => String(i).padStart(2, "0");
const eyebrow = text => el("p", "eyebrow folio-label", text);
const muted = text => el("p", "muted body-6", text);
const group = () => el("div", "stage-actions");
const notes = topic => topic.notebook || topic.material;

function block(parent, title, text, cls = "") {
  if (!text) return;
  const section = el("section", cls);
  section.append(el("h3", "title-3", title), rich(text));
  parent.append(section);
}

function feedback(parent, data) {
  if (!data) return;
  const box = el("section", "stage-feedback");
  box.dataset.tone = data.tone || "neutral";
  box.append(el("h3", "title-3", data.title), rich(data.text));
  block(box, "Как это работает", data.theory);
  parent.append(box);
}

function battleRounds(parent, items) {
  const [thesis, ...turns] = items;
  block(parent, "Тезис для дискуссии", thesis?.text, "battle-thesis");
  for (let i = 0; i < turns.length; i += 2) {
    const previous = i + 2 < turns.length;
    const round = el(previous ? "details" : "section", "battle-round");
    const title = `Раунд ${i / 2 + 1}`;
    round.append(previous ? el("summary", "title-3", title) : eyebrow(title));
    block(round, "Аргумент", turns[i].text, "battle-argument");
    block(round, "Контраргумент", turns[i + 1]?.text, "battle-counterargument");
    parent.append(round);
  }
}

function origin(lesson, card) {
  if (lesson.source === "demo" && !lesson.prepared) return "Демо · готовый сценарий";
  if (!card) return lesson.prepared ? "Авторский маршрут" : "Персональный маршрут · ИИ";
  if (card?.origin === "ai" || card?.origin === "live") return "Создано ИИ";
  if (card?.origin === "prepared") return "Авторский материал";
  if (card?.origin === "demo") return "Демо · готовый сценарий";
  if (card.kind === "review") return "Из пройденной темы";
  return card?.origin ? card.origin : "Создано ИИ";
}

async function request(url, signal, body) {
  const response = await fetch(url, {
    method: body ? "POST" : "GET", signal, mode: "same-origin", credentials: "same-origin",
    cache: "no-store",
    ...(body && {headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)}),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    const error = new Error(typeof data?.detail === "string" ? data.detail : "Не удалось получить ответ сервера.");
    error.status = response.status;
    throw error;
  }
  return data;
}

/** Mount one saved lesson. Replacing the host or invoking cleanup invalidates all pending UI updates. */
export async function mountCourse(sessionId, host) {
  mounts.get(host)?.();
  const path = `/api/lessons/${encodeURIComponent(sessionId)}`;
  const abort = new AbortController();
  const root = el("section", host.classList.contains("course-stage") ? "stage-player" : "course-stage stage-player");
  root.dataset.sessionId = sessionId;
  const view = el("div", "stage-view");
  const dialog = el("dialog", "tool-panel");
  const notice = el("div", "stage-notice");
  const announcement = el("div", "stage-status");
  announcement.setAttribute("role", "status");
  root.append(view, announcement, notice);
  host.replaceChildren(root);
  let state, tool, chapter, opener, pending = false, fault, refreshRequired = false;
  let liveAvailable = null;
  const drafts = new Map();
  const live = () => !abort.signal.aborted && root.isConnected && root.parentNode === host;
  function cleanup() {
    abort.abort();
    if (dialog.open) dialog.close();
    root.remove();
    if (mounts.get(host) === cleanup) mounts.delete(host);
  }
  mounts.set(host, cleanup);

  function control(label, key, fn, primary = false) {
    const b = button(label, primary ? "action primary" : "action quiet", () => {
      if (live() && root.contains(b) && !b.disabled) fn();
    });
    b.dataset.action = key;
    return b;
  }
  const action = (label, kind, extra = {}, primary = false, done) =>
    control(label, kind, () => act(kind, extra, done), primary);
  const find = id => state.topics.find(t => t.id === id);
  const mastered = () => state.topics.filter(t => t.status === "mastered");
  const activeTopic = () => state.battle?.open ? state.battle.topic_id :
    state.review?.card?.topic_id || state.card?.topic_id || state.current ||
    (state.phase === "complete" ? state.topics.at(-1)?.id : null);
  const blocksFor = id => find(id)?.blocks ?? (state.learning_blocks || []).filter(b => (b.topic_id ?? null) === (id ?? null));
  let recentIds = [];
  let demoReply;

  function paintNotice() {
    (dialog.open ? dialog : root).append(announcement, notice);
    notice.replaceChildren();
    notice.hidden = !fault;
    if (!fault) return;
    const message = el("p", "body-5", fault.message);
    message.setAttribute("role", "alert");
    notice.append(message, control(fault.label, "retry", fault.retry));
    if (fault.provider) {
      const link = el("a", "quiet", "Настройки провайдера");
      link.href = "/studio";
      notice.append(link);
    }
  }

  function sync() {
    const blocked = pending || state?.busy || refreshRequired;
    for (const node of root.querySelectorAll("button,input,textarea")) {
      node.disabled = Boolean(node.dataset.unavailable || pending ||
        (blocked && !node.hasAttribute("data-local") && node.dataset.action !== "retry"));
    }
    root.setAttribute("aria-busy", String(pending));
  }

  // A lost network response can mean a committed turn. Reload before allowing another mutation.
  async function update(body, done) {
    if (!live() || pending) return;
    pending = true;
    fault = null;
    paintNotice();
    announcement.textContent = body ? "Обрабатываем запрос…" : "Загружаем занятие…";
    sync();
    try {
      const next = await request(body ? `${path}/actions` : path, abort.signal, body);
      if (!live()) return;
      if (next.id !== sessionId || !Number.isInteger(next.revision) ||
          (state && next.revision < state.revision)) throw new Error("Состояние занятия изменилось.");
      const previous = state;
      state = next;
      demoReply = null;
      if (body?.kind === "ask") {
        const before = new Set((previous.learning_blocks || []).map(b => b.id));
        const reply = next.mentor_messages?.slice(previous.mentor_messages?.length || 0)
          .findLast(m => m.role === "tutor")?.text;
        // A repeated request can return an existing block without appending a new record.
        recentIds = (next.learning_blocks || []).filter(b => !before.has(b.id) ||
          reply?.includes([b.title, b.body, b.prompt].filter(Boolean).join("\n\n"))).map(b => b.id);
        if (next.source === "demo" && !recentIds.length) demoReply = reply;
      } else if (body?.kind === "block_answer") recentIds = [body.item_id];
      else recentIds = [];
      refreshRequired = false;
      if (body && done) done();
      if (body?.kind.startsWith("review_") && !next.review.card && next.review.feedback) tool = "review";
      if (next.busy) fault = {
        message: "Запрос по этому занятию ещё выполняется.", label: "Обновить занятие", retry: load,
      };
      render();
      if (body && !dialog.open) {
        const result = ["ask", "block_answer"].includes(body.kind) && view.querySelector(".learning-desk h3");
        (result || view.querySelector(".reading h2"))?.focus();
      }
    } catch (error) {
      if (!live()) return;
      const provider = error.status === 502 || error.status === 503 || error.status === 504;
      refreshRequired = !body || !error.status || [200, 409].includes(error.status) ||
        (error.status >= 500 && error.status !== 503);
      fault = {
        message: error.status ? error.message : "Не удалось связаться с сервером. Проверьте соединение и обновите занятие.",
        label: refreshRequired ? "Обновить занятие" : "Повторить запрос",
        retry: refreshRequired ? load : () => act(body.kind, body, done),
        provider,
      };
    } finally {
      if (live()) {
        pending = false;
        announcement.textContent = "";
        paintNotice();
        sync();
        if (fault) notice.querySelector("button")?.focus();
      }
    }
  }
  function load() { return update(null); }
  function act(kind, extra, done) {
    if (!state || state.busy || refreshRequired || pending || !live()) return;
    return update({...extra, kind, revision: state.revision, request_id: crypto.randomUUID()}, done);
  }

  function openTool(name, id) {
    if (!dialog.open) opener = root.ownerDocument.activeElement;
    tool = name;
    chapter = id;
    renderTool();
    showDialog();
    paintNotice();
    sync();
    dialog.querySelector("h2")?.focus();
  }
  function closeTool() {
    if (dialog.open) dialog.close();
    dialog.remove();
    tool = chapter = null;
    if (opener?.isConnected && root.contains(opener)) opener.focus({preventScroll: true});
    else view.querySelector(".reading h2")?.focus({preventScroll: true});
    paintNotice();
  }
  function showDialog() {
    if (!dialog.open) {
      root.append(dialog);
      dialog.showModal();
    }
  }
  dialog.addEventListener("cancel", e => {
    e.preventDefault();
    closeTool();
  });
  function toolButton(label, name, id) {
    const b = control(label, `open-${name}`, () => openTool(name, id));
    b.dataset.local = "";
    return b;
  }

  function editor(parent, {key, label, cta, kind, extra = {}, cardId, rows = 4, done}) {
    const form = el("form", `stage-form ${kind === "ask" ? "request-form" : "solution-form"}`);
    const field = el("textarea");
    field.name = "answer";
    field.rows = rows;
    field.required = true;
    field.maxLength = 20000;
    field.value = drafts.get(key) || "";
    const caption = el("label", "task-label", label);
    caption.append(field);
    const submit = el("button", "action primary", cta);
    submit.type = "submit";
    submit.dataset.action = kind;
    field.addEventListener("input", () => {
      field.setCustomValidity("");
      drafts.set(key, field.value);
    });
    form.addEventListener("submit", e => {
      e.preventDefault();
      if (!live() || !root.contains(form) || pending) return;
      const answer = field.value.trim();
      if (!answer) {
        field.setCustomValidity("Введите текст ответа.");
        field.reportValidity();
        return;
      }
      act(kind, {...extra, answer}, () => {
        if (!cardId || (state.review?.card || state.card)?.id !== cardId) drafts.delete(key);
        done?.();
      });
    });
    form.append(caption, submit);
    parent.append(form);
  }

  function learningBlock(item) {
    const section = el("article", "learning-block");
    section.dataset.blockId = item.id;
    section.dataset.kind = item.kind;
    const title = el("h3", "title-3", item.title || blockNames[item.kind]);
    title.tabIndex = -1;
    section.append(eyebrow(blockNames[item.kind] || "Материал"), title);
    if (item.body) section.append(rich(item.body));
    if (item.prompt && item.prompt !== item.body) section.append(rich(item.prompt, "card-prompt"));
    if (item.feedback) block(section, "Разбор ответа", item.feedback, "stage-feedback");
    if (["exercise", "question"].includes(item.kind) && !item.resolved) {
      editor(section, {key:`block:${item.id}`, label:"Ответ на этот материал", cta:"Отправить ответ",
        kind:"block_answer", extra:{item_id:item.id}, rows:2});
    }
    return section;
  }

  function requestArea() {
    const area = el("section", "learning-desk");
    area.setAttribute("aria-label", "Запрос к ИИ");
    const topicId = activeTopic();
    editor(area, {key:"ask", label:"Что хотите разобрать с ИИ?", cta:"Отправить запрос",
      kind:"ask", extra:{educational:true, ...(topicId && {topic_id:topicId})}, rows:2});
    area.querySelector("textarea").placeholder = "Например, попросите другой пример или упражнение";
    if (state.source !== "demo") providerNote(area);
    if (demoReply) {
      block(area, "Справка по демо", demoReply, "demo-reference");
      area.querySelector(".demo-reference h3").tabIndex = -1;
    }
    const active = blocksFor(topicId);
    const fresh = (state.learning_blocks || []).filter(b => recentIds.includes(b.id));
    const visible = fresh.length ? fresh : active.slice(-2).reverse();
    for (const id of new Set(visible.map(b => b.topic_id))) {
      const section = el("section", "topic-material");
      section.dataset.topicId = id || "";
      section.append(eyebrow(find(id)?.title || "Материалы курса"));
      for (const item of visible.filter(b => b.topic_id === id)) section.append(learningBlock(item));
      if (id && blocksFor(id).length > section.querySelectorAll(".learning-block").length)
        section.append(toolButton("Все материалы темы", "chapter", id));
      area.append(section);
    }
    return area;
  }

  function heading(parent, label, title) {
    const h = el("h2", "stage-title", title);
    h.tabIndex = -1;
    parent.append(eyebrow(label), h);
  }
  function cardStage(parent, card) {
    const review = card.kind === "review";
    const title = stageNames[card.stage] || cardNames[card.kind] || "Задание";
    const topic = find(card.topic_id);
    const target = {item_id: card.id};
    parent.dataset.cardId = card.id;
    parent.dataset.kind = card.kind;
    if (card.mode) parent.dataset.mode = card.mode;
    heading(parent, topic?.title || (card.kind === "diagnostic" ?
      `Вопрос ${state.diagnostic_step}${state.adaptive ? "" : " из 2"}` : phaseNames[state.phase]), title);
    const badges = el("div", "stage-meta");
    badges.append(el("span", "origin-badge", origin(state, card)));
    if (card.mode) badges.append(el("span", "mode-badge", modeLabels[card.mode]));
    parent.append(badges);
    if (card.origin === "prepared" && !card.revealed) {
      parent.append(muted("Авторские варианты проверяются на устройстве. Иные формулировки оценивает подключённая модель по цели, условию и вашему ответу."));
    }
    if (card.kind === "diagnostic") {
      const log = state.transcript || [];
      const i = log.findIndex(e => e.kind === "card" && e.card.id === card.id);
      const intro = log[i - 1];
      if (intro?.kind === "message" && intro.role === "tutor" && !intro.channel && intro.text !== card.prompt) {
        parent.append(rich(intro.text, "probe-context"));
      }
    }
    if (card.stage !== "context") block(parent, "Идея и пример", card.theory, "card-theory");
    block(parent, "Условие", card.context, "card-context");
    parent.append(rich(card.prompt, "card-prompt"));
    if (!card.revealed) feedback(parent, review ? state.review.feedback : state.feedback);
    for (const [i, text] of (card.hints || []).entries()) {
      block(parent, `Подсказка ${i + 1}`, text, "stage-hint");
    }
    const actions = group();
    if (card.revealed) {
      block(parent, "Разбор решения", card.revealed, "stage-revealed");
      if (state.feedback?.theory !== card.theory) block(parent, "Как это работает", state.feedback?.theory);
      actions.append(action("Продолжить", "continue_revealed", target, true));
    } else {
      const kind = review ? "review_answer" : "answer";
      if (card.answer_kind === "choice") {
        const choices = el("fieldset", "stage-choices options");
        choices.append(el("legend", "task-label", "Выберите ответ"));
        for (const item of card.options) {
          const b = action(item.text, kind, {...target, option_id: item.id});
          b.classList.add("option");
          b.dataset.optionId = item.id;
          choices.append(b);
        }
        parent.append(choices);
      } else {
        editor(parent, {
          key: card.id, label: "Ваш ответ", cta: card.kind === "practice" ? "Проверить решение" : "Ответить",
          kind, extra: target, cardId: card.id,
        });
      }
      actions.append(action("Не знаю", review ? "review_unknown" : "unknown", target));
      const hintsAvailable = card.mode === "discovery" || card.stage === "context";
      const limit = card.hint_limit ?? (hintsAvailable ? 3 : 0);
      const used = card.hints?.length || 0;
      if (!review && hintsAvailable && limit > 0) {
        const b = control(used < limit ? `Подсказка ${used + 1}/${limit}` : `Подсказки использованы: ${used}/${limit}`,
          "hint", () => act("hint", {...target, answer: drafts.get(card.id) || ""}));
        if (used >= limit) b.dataset.unavailable = "true";
        actions.append(b);
      }
      if (card.kind === "study" && card.mode === "discovery" && card.stage !== "context") {
        actions.append(action("Объясните тему", "show_theory", target));
      }
      if (state.adaptive && ["study", "practice"].includes(card.kind)) actions.append(action("Показать решение", "reveal", target));
      if (review) actions.append(action("Отложить", "review_later", target, false, () => { tool = "review"; }));
    }
    parent.append(actions);
  }

  function modeControls(plan) {
    const row = group();
    row.setAttribute("role", "group");
    row.setAttribute("aria-label", "Режим обучения");
    const activeMode = state.card?.kind === "study" ? state.card.mode : state.mode;
    for (const [mode, label] of Object.entries(modeLabels)) {
      const start = mode === "guided" ? "Начать с объяснениями" : "Начать самостоятельно";
      const kind = plan ? (state.mode === mode ? "next" : "choose_mode") : "set_mode";
      const b = action(plan ? start : label, kind, kind === "next" ? {} : {mode},
        plan && mode === (state.mode || "guided"));
      b.dataset.mode = mode;
      if (!plan) {
        b.setAttribute("aria-pressed", String(mode === activeMode));
        if (mode === activeMode) b.dataset.unavailable = "true";
      }
      row.append(b);
    }
    return row;
  }

  function courseStage(parent) {
    const current = find(state.current);
    if (state.battle?.open) {
      const battle = state.battle;
      heading(parent, find(battle.topic_id)?.title || "Дискуссия", "Knowledge Battle");
      parent.append(muted(battle.source === "live" ? "Дискуссия с ИИ" : "Дискуссия по готовому сценарию"));
      battleRounds(parent, battle.messages);
      if (battle.messages.length < 13) editor(parent, {
        key: "battle", label: "Ваш аргумент", cta: "Ответить", kind: "battle_reply",
      });
      parent.append(action("Завершить дискуссию", "battle_finish", {}, false, () => { tool = "battle"; }));
    } else if (state.review?.card || state.card) {
      cardStage(parent, state.review?.card || state.card);
    } else if (state.phase === "intro") {
      heading(parent, "Старт", "С чего начнём");
      block(parent, "Ваша цель", state.goal);
      const actions = group();
      actions.append(action("Начать занятие", "next", {}, true));
      parent.append(actions);
    } else if (state.phase === "clarify") {
      heading(parent, "Перед первым уровнем", "Уточнение цели");
      parent.append(rich(state.clarification || ""));
      editor(parent, {key: `clarify:${state.clarification}`, label: "Ваш ответ", cta: "Продолжить", kind: "clarify"});
    } else if (state.phase === "plan") {
      heading(parent, "Маршрут", "Ваш план обучения");
      if (state.assessment) parent.append(rich(state.assessment));
      if (current) block(parent, `Первый уровень · ${current.title}`, current.summary);
      parent.append(modeControls(true));
    } else if (state.phase === "learning") {
      const reading = state.next_step === "check" && state.current_theory;
      const recap = state.next_step === "practice" && state.feedback;
      heading(parent, reading ? "Теория" : recap ? "Разбор решения" : stageNames[state.next_step] || "Следующий шаг",
        current?.title || "Продолжить обучение");
      feedback(parent, state.feedback);
      if (reading) parent.append(rich(state.current_theory, "stage-theory"));
      else if (current?.summary) parent.append(muted(current.summary));
      if (state.next_step === "practice") block(parent, "Предстоящая практика", current?.practice_prompt);
      const next = {check: "Проверить понимание", context: "Перейти к задаче в контексте", practice: "Открыть практику"};
      const actions = group();
      actions.append(action(next[state.next_step] || "Продолжить обучение", "next", {}, true));
      parent.append(actions);
    } else if (state.phase === "complete") {
      heading(parent, "Финиш", "Маршрут пройден");
      feedback(parent, state.feedback);
      parent.append(muted("Вернитесь к пройденному уровню для практики или сохраните конспект."));
      const actions = group();
      if (state.adaptive) actions.append(action("Продолжить курс с ИИ", "extend_course", {}, true));
      actions.append(toolButton("Открыть конспект", "notes"));
      parent.append(actions);
      if (state.adaptive) providerNote(parent);
    } else {
      heading(parent, "Занятие", phaseNames[state.phase] || "Текущее состояние");
      parent.append(control("Обновить занятие", "retry", load));
    }
  }

  function levelMap() {
    const nav = el("nav", "level-map");
    nav.setAttribute("aria-label", "Карта уровней");
    nav.append(eyebrow("Маршрут"), el("h2", "title-2", "Карта уровней"));
    const list = el("ol", "level-list");
    for (const [i, topic] of state.topics.entries()) {
      const li = el("li", "level-item");
      const b = toolButton("", "chapter", topic.id);
      b.className = "level-link";
      b.dataset.topicId = topic.id;
      li.dataset.state = b.dataset.state = topic.status;
      if (topic.id === state.current) b.setAttribute("aria-current", "step");
      b.append(el("span", "level-number", number(i + 1)), el("span", "level-title", topic.title),
        el("small", "level-state", levelNames[topic.status]));
      li.append(b);
      list.append(li);
    }
    nav.append(state.topics.length ? list : muted("Уровни появятся после уточнения цели и исходных знаний."));
    return nav;
  }

  function render() {
    if (!live()) return;
    root.dataset.phase = state.phase;
    const banner = el("header", "stage-banner");
    banner.append(eyebrow(state.course_module || "Учебное пространство"),
      el("h1", "stage-heading", state.title || state.goal));
    const meta = el("div", "stage-meta");
    meta.append(el("span", "origin-badge", origin(state)), el("span", "phase-badge", phaseNames[state.phase]));
    if (state.topics.length) {
      const count = mastered().length;
      const progress = el("progress", "stage-progress");
      progress.max = state.topics.length;
      progress.value = count;
      progress.setAttribute("aria-label", "Пройденные уровни");
      meta.append(el("span", "level-count", `Пройдено: ${count} из ${state.topics.length}`), progress);
    }
    banner.append(meta);
    const grid = el("div", "stage-grid");
    const reading = el("article", "reading");
    reading.dataset.stage = state.battle?.open ? "battle" : state.review?.card?.kind || state.card?.stage || state.card?.kind ||
      (state.phase === "learning" && state.next_step === "check" && state.current_theory ? "theory" :
        state.phase === "learning" && state.next_step === "practice" && state.feedback ? "feedback" : state.phase);
    courseStage(reading);
    const workspace = el("div", "stage-workspace");
    workspace.append(requestArea(), reading);
    grid.append(levelMap(), workspace);
    const tools = el("aside", "stage-tools");
    tools.setAttribute("aria-label", "Инструменты занятия");
    tools.append(eyebrow("Инструменты занятия"));
    const links = group();
    for (const [name, title] of Object.entries(toolNames)) links.append(toolButton(title, name));
    tools.append(links);
    if (!state.battle?.open && !state.review?.card && !state.card?.revealed &&
        state.phase !== "plan" && state.phase !== "complete") {
      tools.append(eyebrow(state.card?.kind === "practice" ? "Режим следующих уроков" : "Режим обучения"), modeControls(false));
    }
    view.replaceChildren(banner, grid, tools);
    if (tool) {
      renderTool();
      showDialog();
      dialog.querySelector("h2")?.focus({preventScroll: true});
    }
  }

  function chapterBody(parent, topic, includeSummary) {
    if (includeSummary && topic.summary) parent.append(muted(topic.summary));
    if (notes(topic)) parent.append(rich(notes(topic), "chapter-theory"));
    for (const task of topic.note_tasks || []) {
      const item = el("section", "note-task");
      item.append(eyebrow("Задание"));
      if (task.context) item.append(rich(task.context));
      item.append(rich(task.prompt));
      parent.append(item);
    }
    for (const item of blocksFor(topic.id)) parent.append(learningBlock(item));
  }
  function providerNote(parent) {
    const hint = el("p", "muted provider-note");
    const link = el("a", "", "Настройки провайдера");
    link.href = "/studio";
    hint.append("Для ответа ИИ подключите модель. ", link);
    hint.hidden = liveAvailable !== false;
    parent.append(hint);
  }
  function renderTool() {
    const topic = tool === "chapter" && find(chapter);
    const title = topic?.title || toolNames[tool];
    dialog.setAttribute("aria-label", title);
    dialog.dataset.tool = tool;
    const h = el("h2", "tool-title", title);
    h.tabIndex = -1;
    const close = control("Закрыть", "close-tool", closeTool);
    close.dataset.local = "";
    const header = el("header", "tool-header");
    header.append(h, close);
    const body = el("div", "tool-body");
    if (topic) {
      body.append(eyebrow(`Уровень ${number(state.topics.indexOf(topic) + 1)} · ${levelNames[topic.status]}`));
      chapterBody(body, topic, true);
      if (topic.status === "unseen") {
        const required = topic.requires.map(id => find(id)?.title).filter(Boolean);
        body.append(muted(required.length ? `Сначала пройдите: ${required.join(", ")}.` : "Этот уровень откроется позже по маршруту."));
      } else if (!notes(topic) && !topic.note_tasks?.length && !blocksFor(topic.id).length) body.append(muted("Материалы появятся по ходу занятия."));
      if (topic.status === "mastered") {
        if (state.card || state.review?.card || state.battle?.open) body.append(muted("Для новой практики завершите текущее задание."));
        else body.append(action("Открыть практику", "practice", {topic_id: topic.id}, true, closeTool));
      }
    } else if (tool === "notes") {
      const saved = state.topics.filter(t => notes(t) || t.note_tasks?.length || blocksFor(t.id).length);
      const general = blocksFor(null);
      if (!saved.length && !general.length) body.append(muted("Здесь появятся материалы и задания, которые вы уже открыли."));
      const openChapters = new Set(Array.from(dialog.querySelectorAll("details[open]"), d => d.dataset.topicId));
      if (general.length) {
        const section = el("details", "notebook-chapter");
        section.dataset.topicId = "";
        section.open = openChapters.has("");
        section.append(el("summary", "title-3", "Материалы курса"), ...general.map(learningBlock));
        body.append(section);
      }
      for (const t of saved) {
        const section = el("details", "notebook-chapter");
        section.dataset.topicId = t.id;
        section.open = openChapters.has(t.id);
        section.append(el("summary", "title-3", t.title));
        chapterBody(section, t, false);
        body.append(section);
      }
      if (saved.length || general.length) {
        const link = el("a", "action quiet notebook-export", "Скачать конспект");
        link.href = `${path}/notebook.md`;
        link.download = "";
        body.append(link);
      }
    } else if (tool === "review") {
      const review = state.review;
      feedback(body, review.feedback);
      if (review.card) body.append(control("Вернуться к повторению", "close-tool", closeTool, true));
      else if (state.battle?.open) body.append(muted("Завершите дискуссию, чтобы открыть повторение."));
      else if (!review.due.length) body.append(muted(review.next_due ?
        `Следующее повторение: ${new Date(review.next_due).toLocaleString("ru-RU")}.` :
        "Карточки повторения появятся после освоения первой темы."));
      else for (const id of review.due) {
        const t = find(id);
        if (t) body.append(action(t.title, "review_start", {topic_id: id}, false, closeTool));
      }
    } else if (tool === "battle") {
      if (state.battle?.summary) block(body, "Итог дискуссии", state.battle.summary);
      if (state.battle?.open) body.append(control("Вернуться к дискуссии", "close-tool", closeTool, true));
      else if (state.review?.card) body.append(muted("Завершите повторение, чтобы открыть дискуссию."));
      else if (!mastered().length) body.append(muted("Дискуссия откроется после первого пройденного уровня."));
      else {
        body.append(muted("Выберите освоенную тему для дискуссии."));
        if (state.source !== "demo") providerNote(body);
        for (const t of mastered()) body.append(action(t.title, "battle_start", {topic_id: t.id}, false, closeTool));
      }
    }
    dialog.replaceChildren(header, body);
  }

  // Provider availability is advisory; the action response remains authoritative after a settings change.
  request("/api/settings", abort.signal).then(({live_available}) => {
    if (!live()) return;
    liveAvailable = live_available;
    for (const hint of root.querySelectorAll(".provider-note")) hint.hidden = liveAvailable !== false;
  }).catch(() => {});
  await load();
  return cleanup;
}
