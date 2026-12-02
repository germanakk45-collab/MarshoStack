import {element as el} from "./rich-text.js";
import {button, topicLabels} from "./chat-view.js";

const svg = (tag, attrs = {}) => {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k,v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
};

// Dependencies are IDs of earlier topics in the server's ordered route.
export function drawMap(host, course, open) {
  const {topics} = course;
  const header = el("header", "map-head");
  const heading = el("div");
  heading.append(el("p","folio-label","SkillMap / Персональный маршрут"), el("h1","heading-4","Карта знаний"));
  const count = topics.filter(t=>t.status === "mastered").length;
  header.append(heading, el("span","map-count caption-3",`Освоено ${count} из ${topics.length}`));
  const frame = el("div","map-frame");
  const graph = svg("svg", {role:"group", "aria-label":"Узлы маршрута и связи между темами"});
  const edges = svg("g", {"aria-hidden":"true"});
  graph.append(edges);
  const levels = new Map(), rows = [];
  for (const topic of topics) {
    const level = Math.max(0, ...topic.requires.map(id=>(levels.get(id) ?? -1)+1));
    levels.set(topic.id,level);
    (rows[level] ||= []).push(topic);
  }
  const coords = new Map();
  rows.forEach((row, depth) => row.forEach((topic, i) => {
    coords.set(topic.id,{x:(i-(row.length-1)/2)*264 + (depth%2 ? 28 : -28), y:depth*120});
  }));
  topics.forEach((topic,i) => {
    const {x,y} = coords.get(topic.id);
    for (const id of topic.requires) {
      const from = coords.get(id);
      if (!from) continue;
      const mid = (from.y+y)/2;
      edges.append(svg("path",{class:"map-edge",d:`M${from.x} ${from.y+34} C${from.x} ${mid} ${x} ${mid} ${x} ${y-34}`}));
    }
    const node = svg("g",{class:"map-node",role:"button",tabindex:0,"data-state":topic.status,
      "data-topic":topic.id, "aria-label":`${topic.title}. ${topicLabels[topic.status]}`,transform:`translate(${x} ${y})`});
    const tooltip = svg("title"); tooltip.textContent = topic.title;
    node.append(tooltip,svg("rect",{x:-112,y:-34,width:224,height:68,rx:12}));
    const label = svg("text",{x:-96,y:-9,class:"map-meta"});
    label.textContent = `${String(i+1).padStart(2,"0")}  /  ${topicLabels[topic.status]}`;
    const name = svg("text",{x:-96,y:17,class:"map-name"});
    name.textContent = topic.title;
    node.append(label,name);
    node.addEventListener("click",()=>open(topic));
    node.addEventListener("keydown", e=>{
      if (e.key==="Enter" || e.key===" ") {e.preventDefault();open(topic);}
    });
    graph.append(node);
  });
  const position = coords.get(course.current) || coords.values().next().value;
  let x=position.x, y=position.y+76, scale=1, drag=null;
  const apply = () => {
    const w=graph.clientWidth/scale, h=graph.clientHeight/scale;
    graph.setAttribute("viewBox",`${x-w/2} ${y-h/2} ${w} ${h}`);
  };
  const zoom = factor => {scale=Math.max(.35,Math.min(2,scale*factor)); apply();};
  const tools=el("div","map-tools");
  for(const [id,title,symbol,action] of [
    ["zoom-out","Отдалить","−",()=>zoom(1/1.25)],["zoom-in","Приблизить","+",()=>zoom(1.25)],
    ["zoom-reset","К текущей теме","К теме",()=>{x=position.x;y=position.y+76;scale=1;apply();}],
  ]) {
    const b=button(symbol,"quiet",action); b.id=id; b.setAttribute("aria-label",title);tools.append(b);
  }
  graph.addEventListener("wheel",e=>{ e.preventDefault();zoom(e.deltaY<0?1.12:1/1.12); },{passive:false});
  graph.addEventListener("pointerdown",e=>{
    if(e.button!==0 || e.target.closest(".map-node")) return;
    drag={id:e.pointerId,x:e.clientX,y:e.clientY}; graph.setPointerCapture(e.pointerId);
  });
  graph.addEventListener("pointermove",e=>{
    if(drag?.id!==e.pointerId) return;
    x+=(drag.x-e.clientX)/scale;y+=(drag.y-e.clientY)/scale;
    Object.assign(drag,{x:e.clientX,y:e.clientY});apply();
  });
  graph.addEventListener("lostpointercapture",()=>{drag=null;});
  frame.append(graph,tools);
  host.replaceChildren(header,
    ...(course.assessment ? [el("p","map-assessment body-6 muted",course.assessment)] : []),
    frame,el("p","caption-5 muted","Выберите тему, чтобы открыть материал. Тяните фон для перемещения карты."));
  for (const text of graph.querySelectorAll(".map-name")) {
    const full=text.textContent;
    if(text.getComputedTextLength()>192) {
      let n=Math.min(full.length-1,36);
      do {text.textContent=full.slice(0,n--)+"…";} while(n>0 && text.getComputedTextLength()>192);
    }
  }
  apply();
  const resize = new ResizeObserver(apply); resize.observe(graph);
  return ()=>resize.disconnect();
}
