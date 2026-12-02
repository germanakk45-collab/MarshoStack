const $ = selector => document.querySelector(selector);
const menu = $("#mobile-menu");
const toggle = $(".menu-toggle");
toggle.addEventListener("click", () => { menu.showModal(); toggle.setAttribute("aria-expanded", "true"); });
menu.addEventListener("close", () => toggle.setAttribute("aria-expanded", "false"));
menu.querySelectorAll("a").forEach(link => link.addEventListener("click", () => menu.close()));

const topics = [
  ["Освоено.", "Переменная хранит значение под именем. Это основа для следующей темы."],
  ["В процессе изучения.", "Условия позволяют выбрать действие в зависимости от значения переменной."],
  ["Не изучено.", "Цикл повторяет действие. Здесь пригодятся и переменные, и условия."],
];
document.querySelectorAll("[data-topic]").forEach(button => button.addEventListener("click", () => {
  document.querySelectorAll("[data-topic]").forEach(item => item.setAttribute("aria-pressed", String(item === button)));
  const [state, detail] = topics[Number(button.dataset.topic)];
  const label = document.createElement("b");
  label.textContent = state;
  $(".map-detail").replaceChildren(label, " " + detail);
}));
const previews = {
  lesson: ["01 / Урок · Объяснение, пример и проверка понимания.", "Рабочее приложение: история, структурированный урок и строка ввода"],
  task: ["02 / Задание · Ответ на открытый вопрос вводится прямо в чате.", "Интерактивная карточка проверки понимания в приложении"],
  commands: ["03 / Команды · Локальное меню открывается символом /.", "Раскрытое меню команд рабочего приложения"],
  map: ["04 / SkillMap · Темы, зависимости и состояние маршрута.", "Панель SkillMap с темами урока и их состояниями"],
};
document.querySelectorAll("[data-preview]").forEach(button => button.addEventListener("click", () => {
  const name = button.dataset.preview;
  document.querySelectorAll("[data-preview]").forEach(item => item.setAttribute("aria-pressed", String(item === button)));
  $("#product-image").src = `/static/art/studio-${name}.webp`;
  $("#product-zoom").href = $("#product-image").src;
  $("#product-image").alt = previews[name][1];
  $("#product-note").textContent = previews[name][0];
}));

const reduce = matchMedia("(prefers-reduced-motion: reduce)");
const navObserver = new IntersectionObserver(entries => {
  const entry = entries.find(item => item.isIntersecting);
  if (!entry) return;
  document.querySelectorAll(".mast-links a").forEach(link => {
    if (link.hash === "#" + entry.target.id) link.setAttribute("aria-current", "location");
    else link.removeAttribute("aria-current");
  });
}, {rootMargin: "0px 0px -55% 0px"});
document.querySelectorAll("#about,#path,#modes").forEach(section => navObserver.observe(section));
const reveal = new IntersectionObserver(entries => entries.forEach(entry => {
  if (!entry.isIntersecting) return;
  entry.target.classList.add("is-visible");
  if (!reduce.matches) entry.target.classList.add("enter");
  reveal.unobserve(entry.target);
}), {threshold:.12});
document.querySelectorAll(".reveal").forEach(node => reveal.observe(node));

const statement = $("[data-words]");
for (const node of [...statement.childNodes]) {
  if (node.nodeType !== Node.TEXT_NODE) continue;
  node.replaceWith(...node.textContent.split(/(\s+)/).map(word => {
    if (!word.trim()) return word;
    const span = document.createElement("span");
    span.className = "word"; span.textContent = word; return span;
  }));
}
const words = [...statement.querySelectorAll(".word")];
const scene = $(".scene");
const layers = [...scene.querySelectorAll(".vapor")];
let scheduled = false;
function frame() {
  scheduled = false;
  const top = scene.getBoundingClientRect().top;
  if (top < innerHeight && top > -scene.offsetHeight) {
    layers.forEach((layer, i) => layer.style.transform =
      reduce.matches ? "none" : `translateY(${Math.max(-24, Math.min(24, -top * [.012,.029,.052][i]))}px)`);
  }
  const progress = (innerHeight * .85 - statement.getBoundingClientRect().top) / (innerHeight * .25);
  words.forEach((word, i) => word.classList.toggle("dim", !reduce.matches && progress < (i + 1) / words.length));
}
function schedule() { if (!scheduled) { scheduled = true; requestAnimationFrame(frame); } }
window.addEventListener("scroll", schedule, {passive:true});
window.addEventListener("resize", schedule);
reduce.addEventListener("change", schedule);
schedule();
