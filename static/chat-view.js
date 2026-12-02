import {element as el, rich} from "./rich-text.js";

export function icon(name) {
  const node = el("span");
  node.dataset.icon = name;
  node.setAttribute("aria-hidden", "true");
  return node;
}

export function button(text, className, onClick, iconName) {
  const node = el("button", className);
  node.type = "button";
  if (iconName) node.append(icon(iconName));
  node.append(text);
  node.addEventListener("click", onClick);
  return node;
}

const cardLabels = {
  diagnostic: "Диагностика", study: "Проверка понимания", practice: "Практика", review: "Повторение",
};
export const modeLabels = {guided: "Guided Learning", discovery: "Discovery"};
export const topicLabels = {unseen: "Не изучено", active: "В процессе изучения", mastered: "Освоено"};
export const activeCard = chat => chat && !chat.battle?.open ? chat.review.card || chat.card : null;

function message(event, chat) {
  const learner = event.role === "learner";
  const row = el("article", learner ? "turn learner" : "turn tutor");
  const lesson = event.channel === "lesson";
  if (lesson) row.classList.add("lesson-turn");
  if (event.channel === "battle") row.classList.add("battle-turn");
  if (!learner) {
    const mark = el("img", "turn-mark");
    mark.src = "/static/mark.svg";
    mark.alt = "";
    mark.width = mark.height = 24;
    row.append(mark);
  }
  const body = el("div", "turn-body");
  const label = event.channel === "battle" ? "Knowledge Battle" : "MarshoStack";
  const topicIndex = lesson ? chat.topics.findIndex(topic=>topic.title === event.title) : -1;
  body.append(el("div", "turn-name caption-3", lesson ?
    `Guided Learning  /  ${topicIndex < 0 ? "Урок" : "Урок " + String(topicIndex+1).padStart(2,"0")}` :
    learner ? "Вы" : label));
  if (event.title) {
    const title = el(event.channel === "lesson" ? "h2" : "div",
      `turn-title title-3 ${event.tone === "success" ? "positive" : ""}`, event.title);
    if (event.tone === "success") title.prepend(icon("check"));
    body.append(title);
  }
  const material = rich(event.text, learner ? "learner-text" : "");
  if (lesson) {
    const sheet = el("div", "lesson-spread");
    const contents = el("nav","lesson-index");
    contents.setAttribute("aria-label","Разделы урока");
    contents.append(el("p","folio-label","В этом уроке"));
    const headings = [...material.querySelectorAll("h3,h4")];
    for (const [i, heading] of headings.entries()) {
      heading.tabIndex = -1;
      const link = button("", "chapter-link", () => {
        heading.focus({preventScroll:true}); heading.scrollIntoView({block:"start"});
      });
      link.append(el("span","folio-number",String(i+1).padStart(2,"0")), heading.textContent);
      contents.append(link);
      // These callouts style only sections explicitly named in the supplied lesson.
      if (/^(?:определение|главное|ключевые выводы|итоги|итог|выводы)(?:\s|:|$)/iu.test(heading.textContent)) {
        heading.classList.add("key-section-title");
        for (let next=heading.nextElementSibling; next && !next.matches("h3,h4"); next=next.nextElementSibling) {
          next.classList.add("key-section-body");
        }
      }
    }
    if(headings.length > 1) sheet.append(contents);
    sheet.append(material); body.append(sheet);
  } else body.append(material);
  row.append(body);
  return row;
}

function plan(event) {
  const block = el("article", "lesson-block plan-block");
  block.append(el("div", "block-label caption-4", "Учебный маршрут"));
  block.append(rich(event.assessment));
  const list = el("ol", "route-list");
  for (const [i, topic] of event.topics.entries()) {
    const row = el("li", "route-row");
    row.append(el("span", "route-number caption-3", String(i + 1)));
    const about = el("div");
    about.append(el("div", "title-3", topic.title), el("p", "body-6 muted", topic.summary));
    row.append(about);
    list.append(row);
  }
  block.append(list);
  return block;
}

function cardView(card, chat, handlers, {active = false, compact = false} = {}) {
  const block = el("article", "lesson-block question-block");
  block.dataset.cardId = card.id;
  block.dataset.kind = card.kind;
  block.dataset.mode = card.mode || "guided";
  if (active) block.id = "active-card";
  const diagnosticStep = card.kind === "diagnostic" && active && !chat.adaptive ?
    ` · ${chat.diagnostic_step} из 2` : "";
  const label = compact ? "Текущее задание" :
    card.mode === "discovery" && card.kind === "study" ? "Discovery" : cardLabels[card.kind];
  const practice = card.kind === "practice";
  block.append(el("div", "block-label caption-4", practice ? "Рабочий лист / Практика" : label + diagnosticStep));
  if (practice) {
    const title = chat.topics.find(topic=>topic.id === card.topic_id)?.title;
    block.append(el("h3","worksheet-title",title || "Самостоятельная практика"));
  }
  if (!compact && card.context) {
    if(practice) block.append(el("h4","task-label","Условие"));
    block.append(practice ? taskText(card.context,"card-context") : rich(card.context, "card-context"));
  }
  if (!compact && card.theory) {
    const theory = el("section", "card-theory");
    theory.append(el("h3", "block-label caption-4", "Идея и пример"), rich(card.theory));
    block.append(theory);
  }
  if(practice) block.append(el("h4","task-label","Задание"));
  const prompt = practice ? taskText(card.prompt, "card-prompt") : rich(card.prompt, "card-prompt");
  block.append(prompt);
  const review = card.kind === "review";
  const submit = (kind, more = {}) => handlers.act(kind, {item_id: card.id, ...more});
  if (active && card.revealed) {
    const controls = el("div", "inline-actions");
    controls.append(button("Продолжить", "primary", () => submit("continue_revealed"), "next"));
    block.append(el("h3", "task-label", "Разбор решения"), rich(card.revealed), controls);
    return block;
  }
  if (card.answer_kind === "choice") {
    const options = el(active ? "div" : "ul", `options${active ? "" : " historical"}`);
    for (const [index, option] of card.options.entries()) {
      if (active) {
        const control = button("", "option", () => submit(review ? "review_answer" : "answer", {option_id: option.id}));
        control.dataset.optionId = option.id;
        control.append(el("span", "option-number caption-3", String(index + 1)), el("span", "", option.text));
        options.append(control);
      } else {
        const row = el("li");
        row.append(rich(option.text));
        options.append(row);
      }
    }
    block.append(options);
  }
  if (active) {
    const controls = el("div", "inline-actions");
    if (practice && card.answer_kind === "open") {
      const key = `${chat.id}/${card.id}`;
      const form = el("form","solution-form");
      const caption = el("label","task-label","Самостоятельное решение");
      caption.htmlFor = "solution";
      const editor = el("textarea");
      editor.id = "solution"; editor.rows = 3; editor.spellcheck = false;
      editor.placeholder = "Запишите решение или вставьте код";
      editor.value = handlers.solutions.get(key) || "";
      editor.addEventListener("input", () => {
        handlers.solutions.set(key,editor.value); handlers.updateComposer();
      });
      const submit = el("button","primary","Проверить решение");
      submit.id = "check-solution"; submit.type = "submit";
      form.addEventListener("submit",event=>{ event.preventDefault(); handlers.submitSolution(card,editor.value); });
      form.id = "practice-solution";
      form.append(caption,editor); block.append(form);
      submit.setAttribute("form",form.id);
      controls.append(submit);
    } else if (card.answer_kind === "open") {
      controls.append(button("Ответить в чате", "quiet", handlers.focusAnswer, "chat"));
    }
    controls.append(button("Не знаю", "quiet", () => submit(review ? "review_unknown" : "unknown")));
    const hintLimit = card.hint_limit ?? 3;
    if (card.mode === "discovery" && card.hints.length < hintLimit) {
      controls.append(button(`Подсказка ${card.hints.length + 1}/${hintLimit}`, "quiet", () => submit("hint"), "hint"));
    }
    if (card.kind === "study" && card.mode === "discovery") {
      controls.append(button("Объясните тему", "quiet", () => submit("show_theory")));
    }
    if (review) controls.append(button("Отложить", "quiet", () => submit("review_later")));
    block.append(controls);
  }
  return block;
}

// Promote only explicit standalone labels in existing copy. Keep fenced code intact.
function taskText(text, className) {
  const box = el("div", className + " task-text");
  let chunk = [], fence = null;
  const flush = () => {
    if (chunk.some(line => line.trim())) box.append(rich(chunk.join("\n")));
    chunk = [];
  };
  for (const line of text.split(/\r?\n/)) {
    const marker = line.match(/^\s*(`{3,}|~{3,})/);
    if(marker) {
      if (!fence) fence=marker[1];
      else if(marker[1][0]===fence[0] && marker[1].length>=fence.length && !line.trim().slice(marker[1].length)) fence=null;
      chunk.push(line); continue;
    }
    const label = !fence && line.match(/^\s*(?:#{1,4}\s+)?(?:\*\*)?(Входные данные|Ожидаемый результат|Выходные данные|Пример|Условие|Описание|Задача)(?:\*\*)?:\s*(?:\*\*)?\s*(.*)$/iu);
    if (label) {flush();box.append(el("h4","task-label",label[1]));chunk.push(label[2]);}
    else chunk.push(line);
  }
  flush(); return box;
}

function continueRow(chat, handlers) {
  const row = el("div", "inline-actions followups");
  if (chat.battle?.open) {
    row.append(button("Завершить дискуссию", "quiet", () => handlers.act("battle_finish")));
  } else if (chat.phase === "intro") {
    row.append(button("Запросить ответ наставника", "primary", () => handlers.act("next"), "next"));
  } else if (chat.phase === "plan") {
    row.append(
      button("С объяснениями", chat.mode !== "discovery" ? "primary" : "quiet",
        () => handlers.act("choose_mode", {mode: "guided"}), "next"),
      button("Исследовать самостоятельно", chat.mode === "discovery" ? "primary" : "quiet",
        () => handlers.act("choose_mode", {mode: "discovery"})),
    );
  } else if (chat.phase === "learning") {
    const label = chat.adaptive ?
      ({check: "Проверить понимание", practice: "Открыть практику"}[chat.next_step] || "Продолжить обучение") :
      (chat.feedback?.tone === "success" ? "Следующая тема" : "Продолжить обучение");
    row.append(button(label, "primary", () => handlers.act("next"), "next"));
    if (chat.next_step === "check") {
      row.append(button("Исследовать самостоятельно", "quiet", () => handlers.act("set_mode", {mode: "discovery"})));
    }
  } else if (chat.phase === "complete") {
    row.append(
      button("Практика", "primary", () => handlers.openUtility("map"), "next"),
      button("Конспект", "quiet", () => handlers.openUtility("notes")),
    );
  }
  return row;
}

export function chatView(chat, handlers) {
  const output = document.createDocumentFragment();
  const active = activeCard(chat);
  const events = chat.transcript;
  let attached = false;
  for (const [i, event] of events.entries()) {
    if (event.kind === "message") output.append(message(event,chat));
    else if (event.kind === "plan") output.append(plan(event));
    else if (event.kind === "card") {
      // Only a current card can act, even when an old card appears identical.
      attached = i === events.length - 1 && active?.id === event.card.id;
      output.append(cardView(attached ? active : event.card, chat, handlers, {active: attached}));
    }
  }
  if (active && !attached) {
    if (events.some(event => event.kind === "card" && event.card.id === active.id)) {
      output.append(cardView(active, chat, handlers, {active: true, compact: true}));
    } else {
      output.append(cardView(active, chat, handlers, {active: true}));
    }
  } else if (!active) {
    output.append(continueRow(chat, handlers));
  }
  return output;
}
