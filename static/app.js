import {element as el, rich} from "./rich-text.js";
import {activeCard, button, chatView, icon, modeLabels, topicLabels} from "./chat-view.js";

const $ = id => document.getElementById(id);
const input = $("message");
const panel = $("panel");
const narrow = matchMedia("(max-width: 760px)");
const commands = [
  ["learn", "Учиться с объяснениями"],
  ["discovery", "Исследовать самостоятельно"],
  ["battle", "Обсудить изученную тему"],
  ["map", "Посмотреть маршрут и прогресс"],
  ["review", "Повторить изученное"],
  ["notes", "Открыть конспект"],
  ["export", "Скачать материалы"],
];
let status = null;
let chat = null;
let chats = [];
let pending = false;
let ask = false;
let startMode = null;
let slashChoices = [];
let slashIndex = 0;
let slashDismissed = false;
let ready = false;
const drafts = new Map();

for (const node of document.querySelectorAll("[data-icon]")) {
  if (node.tagName !== "BUTTON") node.setAttribute("aria-hidden", "true");
}

class APIError extends Error {
  constructor(message, statusCode) {
    super(message);
    this.statusCode = statusCode;
  }
}

async function api(path, method = "GET", data) {
  const options = {method};
  if (data !== undefined) {
    options.headers = {"Content-Type": "application/json"};
    options.body = JSON.stringify(data);
  }
  let response;
  try {
    response = await fetch(`/api${path}`, options);
  } catch {
    throw new APIError("Нет связи с MarshoStack. Проверьте, запущен ли сервер.", 0);
  }
  if (response.status === 204) return null;
  const result = await response.json().catch(() => null);
  if (!response.ok) {
    const message = typeof result?.detail === "string" ? result.detail : "Запрос не выполнен. Проверьте данные и повторите.";
    throw new APIError(message, response.status);
  }
  return result;
}

const pathFor = id => `/lessons/${encodeURIComponent(id)}`;
const stored = key => localStorage.getItem(`marshostack:${key}`);
function store(key, value) {
  if (value) localStorage.setItem(`marshostack:${key}`, value);
  else localStorage.removeItem(`marshostack:${key}`);
}

function theme(value) {
  document.documentElement.dataset.theme = value;
  store("theme", value);
}
theme(stored("theme") === "light" ? "light" : "dark");

function notice(text = "", error = false) {
  const box = $("notice");
  box.hidden = !text;
  box.textContent = text;
  box.setAttribute("role", error ? "alert" : "status");
}

function announce(text) {
  $("announcement").textContent = text;
}

function setSidebar(open, restore = false) {
  const mobile = narrow.matches;
  document.body.classList.toggle("sidebar-open", mobile && open);
  $("sidebar").inert = mobile && !open;
  $("workspace").inert = mobile && open;
  $("sidebar-shade").hidden = !mobile || !open;
  $("open-sidebar").setAttribute("aria-expanded", String(mobile && open));
  if (mobile && open) $("close-sidebar").focus();
  if (mobile && !open && restore) $("open-sidebar").focus();
}

function renderHistory() {
  const list = $("history");
  list.replaceChildren();
  if (!chats.length) list.append(el("p", "history-empty caption-5", "Здесь появятся сохранённые чаты."));
  for (const item of chats) {
    const row = el("div", `history-row${item.id === chat?.id ? " current" : ""}`);
    const open = button(item.title, "history-open", () => selectChat(item.id));
    if (item.id === chat?.id) open.setAttribute("aria-current", "true");
    open.title = item.title;
    const more = button("", "icon-btn history-more", () => openChatMenu(item), "more");
    more.setAttribute("aria-label", `Действия: ${item.title}`);
    row.append(open, more);
    list.append(row);
  }
}

async function refreshHistory() {
  chats = await api("/lessons");
  renderHistory();
}

function pendingState(value) {
  pending = value;
  $("transcript").setAttribute("aria-busy", String(value));
  $("transcript").inert = value;
  $("composer").dataset.pending = String(value);
  updateComposer();
}

function updateComposer() {
  const card = activeCard(chat);
  const inBattle = chat?.battle?.open;
  $("ask-toggle").hidden = !card;
  $("ask-toggle").setAttribute("aria-pressed", String(ask));
  $("ask-toggle").textContent = ask ? "Режим: вопрос" : "Спросить наставника";
  input.placeholder = !chat ? "Например, разобраться в рекурсии" :
    inBattle ? "Ваш аргумент или возражение" :
    chat.phase === "clarify" ? "Ответьте своими словами" :
    ask ? "Что хотите уточнить?" :
    card?.answer_kind === "open" ? "Напишите ваш ответ" : "Напишите сообщение";
  $("composer-help").textContent = pending ? "Готовим ответ…" :
    chat?.busy ? "Ответ готовится в другой вкладке" :
    card?.answer_kind === "choice" && !ask ? "Выберите вариант в карточке" : "Enter — отправить";
  $("send").disabled = pending || Boolean(chat?.busy) || !ready || !input.value.trim();
  input.rows = Math.max(1, Math.min(5, input.value.split("\n").reduce((n, line) => n + Math.max(1, Math.ceil(line.length / 83)), 0)));
  renderCommands();
}

function updateContext() {
  const line = $("context-line");
  const labels = [];
  if (chat?.source === "demo") labels.push(["Офлайн пример · дроби", "demo-label"]);
  else if (chat) labels.push([status?.live_available ? "Ответы внешней модели могут содержать ошибки" : "Провайдер не настроен", ""]);
  else if (status) labels.push([status.live_available ? "Внешний провайдер настроен" : "Пример о дробях не использует модель", ""]);
  if (chat?.mode) labels.push([modeLabels[chat.mode], ""]);
  if (!chat && startMode) labels.push([modeLabels[startMode], ""]);
  line.replaceChildren(...labels.map(([text, cls]) => el("span", cls, text)));
}

function renderWorkspace({scroll = true} = {}) {
  $("studio").dataset.view = chat ? "chat" : "empty";
  $("welcome").hidden = Boolean(chat);
  $("quick-start").hidden = Boolean(chat);
  $("scroller").hidden = !chat;
  $("open-map").hidden = !chat;
  $("connect").hidden = Boolean(status?.live_available);
  $("chat-title").textContent = chat?.title || "Новый чат";
  $("chat-title").title = chat?.title || "";
  $("transcript").replaceChildren();
  if (chat) $("transcript").append(chatView(chat, {act, openUtility, focusAnswer}));
  updateContext();
  renderHistory();
  updateComposer();
  if (chat && scroll) scrollEnd();
}

function scrollEnd() {
  const feed = $("scroller");
  feed.scrollTop = feed.scrollHeight;
}

function focusAnswer() {
  ask = false;
  updateComposer();
  input.focus({preventScroll: true});
}

function focusComposer() {
  input.focus({preventScroll: true});
}

function newChat() {
  if (pending) return;
  drafts.set(chat?.id ?? "", input.value);
  chat = null;
  ask = false;
  startMode = null;
  drafts.delete("");
  store("last-chat", null);
  input.value = "";
  notice();
  setSidebar(false);
  renderWorkspace();
  focusComposer();
}

async function selectChat(id, {focus = true} = {}) {
  if (pending) return;
  notice();
  pendingState(true);
  try {
    const selected = await api(pathFor(id));
    drafts.set(chat?.id ?? "", input.value);
    chat = selected;
    ask = false;
    input.value = drafts.get(id) || "";
    store("last-chat", id);
    setSidebar(false);
    if (panel.open) panel.close();
    renderWorkspace();
    if (focus) focusComposer();
    if (chat.busy) notice("Ответ ещё готовится. Откройте чат снова, чтобы обновить его.");
  } catch (error) {
    if (error.statusCode === 404 && id === stored("last-chat")) store("last-chat", null);
    reportError(error);
  } finally {
    pendingState(false);
  }
}

async function start(source, goal, mode = startMode) {
  if (pending || !ready) return;
  const trimmed = goal?.trim();
  if (source === "live" && (!trimmed || [...trimmed].length > 180)) {
    notice("Введите учебную цель от 1 до 180 символов.", true);
    return;
  }
  notice();
  pendingState(true);
  try {
    chat = await api("/lessons", "POST", {source, goal: trimmed || status?.demo_goal || "Дроби", mode});
    store("last-chat", chat.id);
    drafts.delete("");
    input.value = "";
    startMode = null;
    ask = false;
    await refreshHistory().catch(reportError);
    renderWorkspace();
    announce("Учебный чат создан.");
    focusComposer();
  } catch (error) {
    reportError(error);
  } finally {
    pendingState(false);
  }
  if (source === "live" && chat?.phase === "intro") await act("next");
}

async function act(kind, extra = {}, {consume = false, focus = true, closePanel = false} = {}) {
  if (!chat || pending || chat.busy) return false;
  const id = chat.id;
  const previousPhase = chat.phase;
  const sentText = input.value;
  let startGuided = false;
  notice();
  pendingState(true);
  try {
    chat = await api(`${pathFor(id)}/actions`, "POST", {
      request_id: crypto.randomUUID(), revision: chat.revision, kind, ...extra,
    });
    if (consume && input.value === sentText) input.value = "";
    if (kind !== "ask") ask = false;
    if (closePanel && panel.open) panel.close();
    const newTheory = chat.transcript.at(-1)?.channel === "lesson";
    renderWorkspace({scroll: !newTheory});
    if (newTheory) $("transcript").querySelector(".lesson-turn:last-of-type")?.scrollIntoView({block: "start"});
    startGuided = chat.adaptive && previousPhase !== "plan" && chat.phase === "plan" && chat.mode === "guided";
    announce(chat.transcript.at(-1)?.kind === "card" ? "Новое задание в чате." : "Диалог обновлён.");
    if (focus && !panel.open) focusComposer();
  } catch (error) {
    if (error.statusCode === 409) {
      try {
        chat = await api(pathFor(id));
        renderWorkspace();
      } catch {
        // A deleted chat is handled by the history on the next navigation.
      }
    }
    reportError(error);
    return false;
  } finally {
    pendingState(false);
  }
  if (startGuided) await act("next", {}, {focus: false});
  return true;
}

function renderCommands() {
  const match = input.value.match(/^\/([a-z]*)$/i);
  slashChoices = match && !slashDismissed && !pending ? commands.filter(([name]) => name.startsWith(match[1].toLowerCase())) : [];
  slashIndex = Math.max(0, Math.min(slashIndex, slashChoices.length - 1));
  const open = slashChoices.length > 0;
  $("command-popup").hidden = !open;
  $("slash").setAttribute("aria-expanded", String(open));
  input.removeAttribute("aria-activedescendant");
  const list = $("command-list");
  list.replaceChildren();
  if (!open) return;
  for (const [index, [name, description]] of slashChoices.entries()) {
    const item = el("div", "command-option");
    item.id = `cmd-${name}`;
    item.setAttribute("role", "option");
    item.setAttribute("aria-selected", String(index === slashIndex));
    item.append(el("code", "", `/${name}`), el("span", "body-6", description));
    item.addEventListener("pointerdown", event => event.preventDefault());
    item.addEventListener("click", () => runCommand(name));
    list.append(item);
  }
  input.setAttribute("aria-activedescendant", `cmd-${slashChoices[slashIndex][0]}`);
}

function clearCommand() {
  input.value = "";
  slashDismissed = true;
  updateComposer();
}

async function runCommand(name, argument = "") {
  if (pending || !ready) return;
  const mode = name === "learn" ? "guided" : name === "discovery" ? "discovery" : null;
  slashDismissed = true;
  updateComposer();
  if (argument && (chat || !mode)) {
    notice(`Команда /${name} здесь не принимает текст. Отправьте сообщение отдельно.`, true);
    return;
  }
  if (mode && !chat) {
    startMode = mode;
    updateContext();
    if (argument) await start("live", argument, mode);
    else {
      clearCommand();
      notice(`Выбран режим ${modeLabels[mode]}. Напишите цель или откройте офлайн пример.`);
      focusComposer();
    }
  } else if (mode) {
    await act("set_mode", {mode}, {consume: true});
  } else if (commands.some(([value]) => value === name)) {
    clearCommand();
    openUtility(name);
  } else {
    notice(`Команда /${name} не найдена. Нажмите / слева, чтобы открыть список.`, true);
  }
}

function submitMessage() {
  const text = input.value.trim();
  if (!text || pending || !ready) return;
  if (slashChoices.length) return runCommand(slashChoices[slashIndex][0]);
  const command = text.match(/^\/([a-z]+)(?:\s+([\s\S]*))?$/i);
  if (command) return runCommand(command[1].toLowerCase(), command[2]?.trim());
  if (text === "/") {
    notice("Введите название команды или снова откройте список кнопкой /.");
    return;
  }
  if (!chat) return start("live", text);
  if (chat.battle?.open) return act("battle_reply", {answer: text}, {consume: true});
  if (chat.phase === "clarify") return act("clarify", {answer: text}, {consume: true});
  if (chat.phase === "intro") return act("next");
  const card = activeCard(chat);
  if (card && !ask) {
    const review = card.kind === "review";
    if (/^не\s+знаю[.!]?$/iu.test(text)) {
      return act(review ? "review_unknown" : "unknown", {item_id: card.id}, {consume: true});
    }
    if (card.answer_kind === "open") {
      return act(review ? "review_answer" : "answer", {item_id: card.id, answer: text}, {consume: true});
    }
  }
  return act("ask", {answer: text}, {consume: true});
}

function showPanel(title, ...content) {
  $("panel-title").textContent = title;
  $("panel-body").replaceChildren(...content);
  if (!panel.open) panel.showModal();
  $("panel-title").focus();
}

function reportError(error) {
  if (panel.open) {
    const area = $("panel-body");
    let node = area.querySelector(".panel-error");
    if (!node) {
      node = el("p", "panel-error notice body-6");
      node.setAttribute("role", "alert");
      area.prepend(node);
    }
    node.textContent = error.message;
  } else {
    notice(error.message, true);
  }
}

const muted = text => el("p", "body-6 muted", text);

function openUtility(name) {
  const labels = {map: "SkillMap", review: "Повторение", notes: "Конспект", export: "Экспорт", battle: "Knowledge Battle"};
  const title = labels[name];
  if (!chat) {
    showPanel(title, muted("Сначала начните учебный чат. Здесь появятся материалы именно этого чата."));
    return;
  }
  const mastered = chat.topics.filter(topic => topic.status === "mastered");
  if (name === "map") {
    const content = el("div", "utility-stack");
    if (!chat.topics.length) content.append(muted("Маршрут появится, когда станут понятны цель и исходный уровень."));
    for (const [i, topic] of chat.topics.entries()) {
      const section = el("section", "topic-box");
      const header = el("div", "topic-header");
      header.append(el("h3", "title-3", `${i + 1}. ${topic.title}`));
      header.append(el("span", `topic-state state-${topic.status} caption-4`, topicLabels[topic.status]));
      section.append(header, muted(topic.summary));
      if (topic.requires.length) {
        const names = topic.requires.map(id => chat.topics.find(t => t.id === id)?.title).filter(Boolean);
        section.append(el("p", "caption-5 muted", `Опирается на: ${names.join(", ")}`));
      }
      if (topic.status === "mastered") {
        const practice = button("Практика", "quiet", () => act("practice", {topic_id: topic.id}, {closePanel: true}), "next");
        practice.disabled = Boolean(chat.card || chat.review.card || chat.battle?.open);
        section.append(practice);
      }
      content.append(section);
    }
    if (mastered.length && (chat.card || chat.review.card || chat.battle?.open)) {
      content.append(muted("Чтобы открыть практику, завершите активное задание или дискуссию."));
    }
    showPanel(title, content);
  } else if (name === "review") {
    const content = el("div", "utility-stack");
    if (chat.review.card) {
      content.append(button("Вернуться к карточке", "primary", () => {
        panel.close();
        scrollEnd();
        focusComposer();
      }));
    } else if (chat.battle?.open) {
      content.append(muted("Завершите дискуссию, чтобы открыть повторение."));
    } else if (!chat.review.due.length) {
      const due = chat.review.next_due;
      content.append(muted(due ? `Следующее повторение: ${new Date(due).toLocaleString("ru-RU")}.` :
        "Карточки повторения появятся после освоения первой темы."));
    } else {
      for (const id of chat.review.due) {
        const topic = chat.topics.find(item => item.id === id);
        if (topic) content.append(button(topic.title, "quiet utility-choice",
          () => act("review_start", {topic_id: id}, {closePanel: true}), "next"));
      }
    }
    showPanel(title, content);
  } else if (name === "notes") {
    const content = el("div", "utility-stack");
    if (!mastered.length) content.append(muted("Конспект появится после освоения первой темы."));
    for (const topic of mastered) {
      const section = el("section", "topic-box");
      section.append(el("h3", "title-3", topic.title), rich(topic.material));
      content.append(section);
    }
    if (mastered.length) content.append(download("Скачать конспект", "notes.md"));
    showPanel(title, content);
  } else if (name === "export") {
    const content = el("div", "utility-stack");
    content.append(muted("Файлы Markdown содержат материалы только этого чата."));
    content.append(download("Скачать переписку", "chat.md"));
    if (mastered.length) content.append(download("Скачать конспект", "notes.md"));
    showPanel(title, content);
  } else if (name === "battle") {
    const content = el("div", "utility-stack");
    if (chat.battle?.open) {
      content.append(button("Вернуться в дискуссию", "primary", () => {
        panel.close();
        scrollEnd();
        focusComposer();
      }));
    } else if (chat.review.card) {
      content.append(muted("Завершите карточку повторения, чтобы открыть дискуссию."));
    } else if (!mastered.length) {
      content.append(muted("Дискуссия доступна после освоения хотя бы одной темы."));
    } else {
      content.append(muted("Выберите изученную тему. Можно оспаривать доводы наставника и выйти без оценки."));
      if (chat.source === "demo") content.append(muted("В офлайн примере собеседник отвечает по готовому сценарию."));
      for (const topic of mastered) {
        content.append(button(topic.title, "quiet utility-choice",
          () => act("battle_start", {topic_id: topic.id}, {closePanel: true}), "chat"));
      }
    }
    showPanel(title, content);
  }
}

function download(label, file) {
  const link = el("a", "quiet utility-choice");
  link.href = `/api${pathFor(chat.id)}/${file}`;
  link.append(icon("download"), label);
  return link;
}

function searchChats() {
  setSidebar(false);
  const field = el("input");
  field.type = "search";
  field.maxLength = 180;
  field.placeholder = "Название или учебная цель";
  field.setAttribute("aria-label", "Название или учебная цель");
  const results = el("div", "search-results");
  results.setAttribute("aria-live", "polite");
  function filter() {
    const term = field.value.trim().toLocaleLowerCase("ru");
    const found = chats.filter(item => `${item.title}\n${item.goal}`.toLocaleLowerCase("ru").includes(term));
    results.replaceChildren(...found.map(item =>
      button(item.title, "quiet utility-choice", () => selectChat(item.id), "chat")));
    if (!found.length) results.append(muted(term ? "Ничего не найдено." : "Сохранённых чатов пока нет."));
  }
  field.addEventListener("input", filter);
  filter();
  showPanel("Поиск по чатам", field, results);
  field.focus();
}

function openChatMenu(item) {
  if (pending) return;
  setSidebar(false);
  showPanel("Действия с чатом", muted(item.title),
    button("Переименовать", "quiet utility-choice", () => renameChat(item)),
    button("Удалить", "quiet utility-choice danger", () => deleteChat(item)));
}

function renameChat(item) {
  const form = el("form", "utility-stack");
  const field = el("input");
  field.maxLength = 180;
  field.required = true;
  field.value = item.title;
  field.setAttribute("aria-label", "Название чата");
  const save = el("button", "primary fit", "Сохранить");
  form.append(field, save);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (pending) return;
    const title = field.value.trim();
    if (!title) return reportError(new Error("Введите название чата."));
    pendingState(true);
    try {
      const renamed = await api(pathFor(item.id), "PATCH", {title});
      if (chat?.id === item.id) chat = renamed;
      await refreshHistory();
      if (panel.open) panel.close();
      renderWorkspace({scroll: false});
      announce("Название чата сохранено.");
    } catch (error) {
      reportError(error);
    } finally {
      pendingState(false);
    }
  });
  showPanel("Переименовать чат", form);
  field.focus();
  field.select();
}

function deleteChat(item) {
  const confirm = button("Удалить чат", "quiet danger", async () => {
    if (pending) return;
    pendingState(true);
    try {
      await api(pathFor(item.id), "DELETE");
      drafts.delete(item.id);
      if (chat?.id === item.id) {
        chat = null;
        input.value = "";
        ask = false;
        store("last-chat", null);
      }
      chats = chats.filter(entry => entry.id !== item.id);
      if (panel.open) panel.close();
      notice();
      renderWorkspace();
      announce("Чат удалён.");
      focusComposer();
    } catch (error) {
      reportError(error);
    } finally {
      pendingState(false);
    }
  });
  showPanel("Удалить чат?", muted(`Переписка и прогресс «${item.title}» будут удалены из этой базы.`),
    button("Отмена", "quiet", () => panel.close()), confirm);
}

function field(name, label, value, options = {}) {
  const wrapper = el("label", "field body-5", label);
  const node = Object.assign(el("input"), {name, value, ...options});
  wrapper.append(node);
  return wrapper;
}

async function openSettings() {
  setSidebar(false);
  const themeRow = el("label", "theme-row body-5", "Тема");
  const select = el("select");
  for (const [value, label] of [["dark", "Тёмная"], ["light", "Светлая"]]) {
    const option = el("option", "", label);
    option.value = value;
    select.append(option);
  }
  select.value = document.documentElement.dataset.theme;
  select.addEventListener("change", () => theme(select.value));
  themeRow.append(select);
  const provider = el("section", "utility-stack provider-settings");
  provider.append(el("h3", "title-3", "Внешний провайдер"), muted("Читаем настройки…"));
  const legal = el("p", "caption-5 settings-legal");
  for (const [url, label] of [["/notice", "Авторство"], ["/license", "Лицензия"]]) {
    const link = el("a", "", label);
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener";
    legal.append(link);
  }
  showPanel("Настройки", themeRow, provider, legal);
  try {
    const config = await api("/settings");
    const form = el("form", "utility-stack");
    form.append(
      field("url", "Базовый URL API", config.url, {type: "url", maxLength: 400, required: true}),
      field("model", "Идентификатор модели", config.model, {maxLength: 180, placeholder: "Имя модели у провайдера"}),
      field("key", "Ключ API", "", {type: "password", maxLength: 1000, autocomplete: "off",
        placeholder: config.has_key ? "Ключ сохранён, введите новый для замены" : "Введите ключ провайдера"}),
    );
    const checkbox = el("input");
    checkbox.name = "clear";
    checkbox.type = "checkbox";
    const loss = el("label", "check-row body-6");
    loss.append(checkbox, "Очистить сохранённый ключ");
    const save = el("button", "primary fit", "Сохранить провайдер");
    const feedback = el("p", "body-6 muted");
    feedback.setAttribute("role", "status");
    form.append(loss, muted("Нужна поддержка JSON Schema. Цель, сообщения и фрагменты урока отправляются провайдеру. " +
      "Изменения действуют до перезапуска, ключ не отправляется обратно в браузер."), save, feedback);
    form.addEventListener("submit", async event => {
      event.preventDefault();
      const data = new FormData(form);
      save.disabled = true;
      $("panel-body").querySelector(".panel-error")?.remove();
      try {
        const updated = await api("/settings", "PUT", {
          url: data.get("url"), model: data.get("model"), key: data.get("key"), clear_key: checkbox.checked,
        });
        form.elements.key.value = "";
        form.elements.key.placeholder = updated.has_key ? "Ключ сохранён, введите новый для замены" : "Введите ключ провайдера";
        form.elements.url.value = updated.url;
        checkbox.checked = false;
        status = {...status, live_available: updated.live_available};
        ready = true;
        $("connect").hidden = status.live_available;
        updateContext();
        updateComposer();
        feedback.textContent = updated.live_available ? "Настройки сохранены. Связь с моделью ещё не проверена." :
          "Настройки сохранены. Для запуска укажите модель и, для облака, ключ.";
      } catch (error) {
        if (provider.isConnected) reportError(error);
      } finally {
        save.disabled = false;
      }
    });
    provider.replaceChildren(el("h3", "title-3", "Внешний провайдер"), form);
  } catch (error) {
    if (provider.isConnected) {
      provider.replaceChildren(el("h3", "title-3", "Внешний провайдер"));
      reportError(error);
    }
  }
}

input.addEventListener("input", () => {
  slashDismissed = false;
  slashIndex = 0;
  updateComposer();
});
input.addEventListener("keydown", event => {
  if (event.isComposing) return;
  if (slashChoices.length && ["ArrowUp", "ArrowDown", "Escape", "Tab"].includes(event.key)) {
    if (event.key === "Escape") {
      event.preventDefault();
      slashDismissed = true;
      renderCommands();
    } else if (event.key === "Tab" && !event.shiftKey) {
      event.preventDefault();
      input.value = `/${slashChoices[slashIndex][0]}`;
      slashDismissed = true;
      updateComposer();
    } else if (event.key !== "Tab") {
      event.preventDefault();
      slashIndex = (slashIndex + (event.key === "ArrowUp" ? -1 : 1) + slashChoices.length) % slashChoices.length;
      renderCommands();
    }
  } else if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    submitMessage();
  }
});
document.addEventListener("pointerdown", event => {
  if (slashChoices.length && !$("composer").contains(event.target)) {
    slashDismissed = true;
    renderCommands();
  }
  if (event.target === panel) {
    const rect = panel.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) {
      panel.close();
    }
  }
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && document.body.classList.contains("sidebar-open")) setSidebar(false, true);
});
$("composer").addEventListener("submit", event => {
  event.preventDefault();
  submitMessage();
});
$("ask-toggle").addEventListener("click", () => {
  ask = !ask;
  updateComposer();
  focusComposer();
});
$("slash").addEventListener("click", () => {
  if (slashChoices.length) {
    slashDismissed = true;
  } else if (!input.value.trim() || /^\/[a-z]*$/i.test(input.value)) {
    input.value = "/";
    slashDismissed = false;
    slashIndex = 0;
  } else {
    notice("Чтобы открыть список команд, введите / в пустом поле.");
  }
  updateComposer();
  focusComposer();
});
$("open-sidebar").addEventListener("click", () => setSidebar(true));
$("close-sidebar").addEventListener("click", () => setSidebar(false, true));
$("sidebar-shade").addEventListener("click", () => setSidebar(false, true));
$("new-chat").addEventListener("click", newChat);
$("search-chats").addEventListener("click", searchChats);
$("settings").addEventListener("click", openSettings);
$("connect").addEventListener("click", openSettings);
$("open-map").addEventListener("click", () => openUtility("map"));
$("demo").addEventListener("click", () => start("demo"));
narrow.addEventListener("change", () => setSidebar(false));

async function initialize() {
  setSidebar(false);
  renderWorkspace();
  const results = await Promise.allSettled([api("/status"), refreshHistory()]);
  if (results[0].status === "fulfilled") {
    status = results[0].value;
    ready = true;
  } else reportError(results[0].reason);
  if (results[1].status === "rejected") reportError(results[1].reason);
  renderWorkspace();
  const previous = stored("last-chat");
  if (previous && chats.some(item => item.id === previous)) await selectChat(previous, {focus: false});
  else if (results[1].status === "fulfilled") store("last-chat", null);
}
initialize();
