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
  const row = el("article", "chapter-section");
  const lesson = event.channel === "lesson";
  if (lesson) row.classList.add("lesson-turn");
  if (event.channel === "battle") row.classList.add("battle-turn");
  const body = el("div", "turn-body");
  const topicIndex = lesson ? chat.topics.findIndex(topic=>topic.title === event.title) : -1;
  if(lesson) body.append(el("p","folio-label",topicIndex<0 ? "Теория" : `Теория / Урок ${String(topicIndex+1).padStart(2,"0")}`));
  if (event.title) {
    const title = el(event.channel === "lesson" ? "h2" : "div",
      `turn-title title-3 ${event.tone === "success" ? "positive" : ""}`, event.title);
    if (event.tone === "success") title.prepend(icon("check"));
    body.append(title);
  }
  const material = rich(event.text);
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

function cardView(card, chat, handlers, {active = false, compact = false, hideHint = false} = {}) {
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
      controls.append(button("Написать ответ", "quiet", handlers.focusAnswer, "chat"));
    }
    controls.append(button("Не знаю", "quiet", () => submit(review ? "review_unknown" : "unknown")));
    if (!hideHint && card.mode === "discovery" && card.hints.length < 3) {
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

// The public API encodes verdicts in feedback tone and title, not in
// the free-form explanation. Never infer a score from the explanation.
function isGradedEvent(event, previous) {
  if (!event?.tone) return false;
  if (event.tone === "success" || ["Уточните ответ", "Ещё одна попытка", "Разбор ответа"].includes(event.title)) return true;
  const skipped = previous?.role === "learner" && /^не\s+знаю[.!]?$/iu.test(previous.text.trim());
  return event.title === "Разберём этот шаг" && !skipped;
}

function latestCheck(chat, recent) {
  for (const event of recent.toReversed()) {
    const index = chat.transcript.indexOf(event);
    if (!isGradedEvent(event, chat.transcript[index - 1])) continue;
    for (const [feedback, review] of [[chat.review.feedback, true], [chat.feedback, false]]) {
      if (!feedback || event.title !== feedback.title || event.text !== feedback.text || event.tone !== feedback.tone) continue;
      const needsClarification = feedback.title === "Уточните ответ" || (review && feedback.title === "Разбор ответа" && chat.review.card);
      return {outcome: feedback.tone === "success" ? "correct" : needsClarification ? "uncertain" : "incorrect", feedback, review};
    }
  }
  return null;
}

function focusQuestion(handlers) {
  const field = document.querySelector("#active-card :is(#solution, .option)");
  if (field) field.focus();
  else {
    document.getElementById("active-card")?.scrollIntoView({block: "nearest"});
    handlers.focusAnswer();
  }
}

function checkResult(result, chat, active, handlers) {
  const {outcome, feedback, review} = result;
  const box = el("section", "check-result");
  box.dataset.checkResult = outcome;
  const label = {correct: "Верно!", incorrect: "Неверно. Попробуй ещё раз", uncertain: "Уточни ответ"}[outcome];
  const title = el("h3", "title-3 check-title", label);
  title.tabIndex = -1;
  if (outcome === "correct") title.prepend(icon("check"));
  box.append(title);
  const explanation = rich(feedback.text);
  const full = [...explanation.children].map(node => node.textContent).join(" ").replace(/\s+/g, " ").trim();
  const first = new Intl.Segmenter("ru", {granularity: "sentence"}).segment(full).containing(0)?.segment.trim() || full;
  const brief = first.length > 180 ? first.slice(0, 179).replace(/\s+\S*$/u, "") + "…" : first;
  box.append(el("p", "body-6", brief));
  if (feedback.theory || full !== brief) {
    const details = el("details", "check-details");
    details.append(el("summary", "body-5", "Объяснить подробнее"));
    if (full !== brief) details.append(explanation);
    if (feedback.theory) details.append(rich(feedback.theory));
    box.append(details);
  }
  if (feedback.title === "Теперь самостоятельно") box.append(el("p", "body-6", feedback.title));
  const actions = el("div", "inline-actions");
  if (outcome === "correct") {
    actions.append(button("Продолжить", "primary", () => {
      if (active) focusQuestion(handlers);
      else if (chat.phase === "complete") handlers.openUtility("map");
      else handlers.act("next");
    }, "next"));
    if (chat.phase === "complete" && !active) actions.append(button("Конспект", "quiet", () => handlers.openUtility("notes")));
  } else {
    const retry = button("Попробовать снова", "primary", () => {
      if (active) focusQuestion(handlers);
      else handlers.act("next");
    });
    retry.disabled = review && active?.kind !== "review";
    actions.append(retry);
    const hint = button("Получить подсказку", "quiet", () => handlers.act("hint", {item_id: active.id}), "hint");
    hint.disabled = review || active?.mode !== "discovery" || active.hints.length >= 3;
    actions.append(hint);
    if (hint.disabled) box.append(el("p", "caption-5 muted", "Подсказка для этого задания недоступна."));
    if (retry.disabled) box.append(el("p", "caption-5 muted", "Повторение можно пройти в следующий запланированный срок."));
  }
  box.append(actions);
  return box;
}

export function chatView(chat, handlers) {
  const output = document.createDocumentFragment();
  const active = activeCard(chat);
  const events = chat.transcript;
  const latest = events.findLast(e=>e.kind==="message" && e.role!=="learner" &&
    !e.text.startsWith("После диагностики продолжим в режиме "));
  if(!chat.topics.length) {
    output.append(el("h2","heading-5","Подготовка курса"));
    if(active) output.append(cardView(active,chat,handlers,{active:true}));
    if(latest && (!active || events.indexOf(latest)>events.findLastIndex(e=>e.kind==="card"))) output.append(message(latest,chat));
    if(!active) output.append(continueRow(chat,handlers));
    return output;
  }
  const lesson = events.findLast(e=>e.channel==="lesson" && e.title===chat.topics.find(t=>t.id===chat.current)?.title);
  if(lesson && !chat.battle?.open && (!active || active.kind==="study")) output.append(message(lesson,chat));
  const boundary = events.findLastIndex(e=>e.kind==="card" || e.channel==="lesson" || e.kind==="plan");
  if(chat.battle?.open) {
    const opening=events.findLastIndex(e=>e.channel==="battle" && e.title==="Knowledge Battle");
    const arguments_=events.slice(Math.max(0,opening)).filter(e=>e.channel==="battle");
    for (const [i,event] of arguments_.entries()) {
      output.append(message({...event,title:i===0 ? "Тезис" : event.role==="learner" ? "Аргумент" : "Разбор аргумента"},chat));
    }
    output.append(continueRow(chat,handlers));
    return output;
  }
  const recent = events.slice(boundary+1).filter(e=>e.kind==="message" && e.role!=="learner" && !active?.hints.includes(e.text));
  const result = latestCheck(chat, recent);
  if(active) output.append(cardView(active,chat,handlers,{active:true,hideHint:Boolean(result && !result.review && result.outcome !== "correct")}));
  const otherMessages = recent.filter(event => {
    const index = events.indexOf(event);
    return !isGradedEvent(event, events[index-1]) &&
      !(event.title === "Как это работает" && isGradedEvent(events[index-1], events[index-2]));
  });
  for(const event of otherMessages.slice(-4)) output.append(message(event,chat));
  if(result) output.append(checkResult(result,chat,active,handlers));
  if(active) for(const [index,text] of active.hints.entries()) {
    output.append(message({title:`Подсказка ${index+1} из 3`,text},chat));
  }
  if(!active && (!result || (result.review && result.outcome !== "correct"))) output.append(continueRow(chat,handlers));
  return output;
}
