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

function message(event) {
  const learner = event.role === "learner";
  const row = el("article", learner ? "turn learner" : "turn tutor");
  if (event.channel === "lesson") row.classList.add("lesson-turn");
  if (!learner) {
    const mark = el("img", "turn-mark");
    mark.src = "/static/mark.svg";
    mark.alt = "";
    mark.width = mark.height = 24;
    row.append(mark);
  }
  const body = el("div", "turn-body");
  const label = event.channel === "battle" ? "Knowledge Battle" : "MarshoStack";
  body.append(el("div", "turn-name caption-3", learner ? "Вы" : label));
  if (event.title) {
    const title = el(event.channel === "lesson" ? "h2" : "div",
      `turn-title title-3 ${event.tone === "success" ? "positive" : ""}`, event.title);
    if (event.tone === "success") title.prepend(icon("check"));
    body.append(title);
  }
  body.append(rich(event.text, learner ? "learner-text" : ""));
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
  if (active) block.id = "active-card";
  const diagnosticStep = card.kind === "diagnostic" && active && !chat.adaptive ?
    ` · ${chat.diagnostic_step} из 2` : "";
  const label = compact ? "Текущее задание" :
    card.mode === "discovery" && card.kind === "study" ? "Discovery" : cardLabels[card.kind];
  block.append(el("div", "block-label caption-4", label + diagnosticStep));
  if (!compact && card.context) block.append(rich(card.context, "card-context"));
  if (!compact && card.theory) {
    const theory = el("section", "card-theory");
    theory.append(el("h3", "block-label caption-4", "Идея и пример"), rich(card.theory));
    block.append(theory);
  }
  const prompt = rich(card.prompt, "card-prompt");
  block.append(prompt);
  const review = card.kind === "review";
  const submit = (kind, more = {}) => handlers.act(kind, {item_id: card.id, ...more});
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
    if (card.answer_kind === "open") {
      controls.append(button("Ответить в чате", "quiet", handlers.focusAnswer, "chat"));
    }
    controls.append(button("Не знаю", "quiet", () => submit(review ? "review_unknown" : "unknown")));
    if (card.mode === "discovery" && card.hints.length < 3) {
      controls.append(button(`Подсказка ${card.hints.length + 1}/3`, "quiet", () => submit("hint"), "hint"));
    }
    if (card.kind === "study" && card.mode === "discovery") {
      controls.append(button("Объясните тему", "quiet", () => submit("show_theory")));
    }
    if (review) controls.append(button("Отложить", "quiet", () => submit("review_later")));
    block.append(controls);
  }
  return block;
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
    if (event.kind === "message") output.append(message(event));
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
