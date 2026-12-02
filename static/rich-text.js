// Only DOM nodes and text are emitted. Links, images and raw HTML are never interpreted.
export function element(tag, className = "", text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function inline(node, text) {
  let end = 0;
  for (const match of text.matchAll(/`([^`\n]+)`|\*\*([^*\n]+)\*\*|__([^_\n]+)__/g)) {
    node.append(text.slice(end, match.index));
    node.append(element(match[1] ? "code" : "strong", "", match[1] || match[2] || match[3]));
    end = match.index + match[0].length;
  }
  node.append(text.slice(end));
}

const words = {
  python: "and as assert async await break class continue def del elif else except False finally for from global if import in is lambda match None nonlocal not or pass raise return True try while with yield",
  javascript: "async await break case catch class const continue default delete do else export extends false finally for from function if import in instanceof let new null of return static super switch this throw true try typeof undefined var void while yield",
  typescript: "any as boolean declare enum implements infer interface keyof namespace never number private protected public readonly string type unknown",
  sql: "select as from where join on inner left right outer and or not in is null distinct order by asc desc group having limit union insert into values update set delete create table drop alter count sum avg case when then else end",
  shell: "if then fi else elif for while do done case esac function export local",
  c: "auto break case char const continue default do double else enum extern float for goto if int long register return short signed sizeof static struct switch typedef union unsigned void volatile while",
  java: "abstract boolean break byte case catch char class continue default do double else enum extends false final finally float for if implements import instanceof int interface long new null package private protected public return short static super switch this throw throws true try void while",
  rust: "as async await break const continue crate else enum extern false fn for if impl in let loop match mod move mut pub ref return self Self static struct super trait true type unsafe use where while",
  go: "break case chan const continue default defer else fallthrough false for func go if import interface map nil package range return select struct switch true type var",
  json: "true false null",
};
const aliases = {py: "python", js: "javascript", jsx: "javascript", ts: "typescript", tsx: "typescript",
  bash: "shell", sh: "shell", powershell: "shell", ps1: "shell", cpp: "c", "c++": "c", cs: "java", rs: "rust"};

function codeBlock(lines, language) {
  const pre = element("pre");
  const code = element("code");
  const text = lines.join("\n");
  const lang = Object.hasOwn(aliases, language) ? aliases[language] : language;
  const wordList = Object.hasOwn(words, lang) ? words[lang] : "";
  const keyword = new Set((wordList + (lang === "typescript" ? " " + words.javascript : "")).split(" "));
  const comment = /^(python|shell|ruby|yaml)$/.test(lang) ? "#[^\\n]*|" :
    lang === "sql" ? "--[^\\n]*|/\\*[\\s\\S]*?\\*/|" :
    /^(json|html|xml|text|)$/.test(lang) ? "" : "//[^\\n]*|/\\*[\\s\\S]*?\\*/|";
  const tokens = new RegExp(comment + "\"(?:\\\\.|[^\"\\\\])*\"|'(?:\\\\.|[^'\\\\])*'|`(?:\\\\.|[^`\\\\])*`|\\b(?:0x[\\da-fA-F]+|\\d+(?:\\.\\d+)?)\\b|\\b[A-Za-z_][A-Za-z_0-9]*\\b", "g");
  let end = 0;
  for (const part of text.matchAll(tokens)) {
    code.append(text.slice(end, part.index));
    const token = part[0];
    const style = /^(?:#|\/\/|\/\*|--)/.test(token) ? "comment" :
      /^["'`]/.test(token) ? "string" : /^\d/.test(token) ? "number" :
      keyword.has(lang === "sql" ? token.toLowerCase() : token) ? "keyword" : "";
    code.append(style ? element("span", `syntax-${style}`, token) : token);
    end = part.index + token.length;
  }
  code.append(text.slice(end));
  pre.append(code);
  const wrapper = element("div", "code-frame");
  if (language) wrapper.append(element("div", "code-language caption-5", language));
  wrapper.append(pre);
  return wrapper;
}

function tableCells(line = "") {
  const text = line.trim();
  if (!/(?<!\\)\|/.test(text)) return null;
  return text.replace(/^\||(?<!\\)\|$/g, "").split(/(?<!\\)\|/)
    .map(cell => cell.trim().replace(/\\\|/g, "|"));
}

function tableBlock(headings, rows) {
  const table = element("table");
  const head = table.createTHead().insertRow();
  for (const value of headings) {
    const th = element("th");
    th.scope = "col";
    inline(th, value);
    head.append(th);
  }
  const body = table.createTBody();
  for (const values of rows) {
    const row = body.insertRow();
    for (const value of values) inline(row.insertCell(), value);
  }
  const wrapper = element("div", "table-frame");
  wrapper.append(table);
  return wrapper;
}

export function rich(text, className = "") {
  const out = element("div", `rich ${className}`.trim());
  const lines = String(text).replace(/\r\n?/g, "\n").split("\n");
  const fence = /^\s*(```+|~~~+)\s*([\w+#.-]*)\s*$/;
  const heading = /^\s*(#{1,6})\s+(.+)$/;
  const listItem = /^\s*([-*+]|\d+[.)])\s+(.+)$/;
  const tableHead = i => {
    const labels = tableCells(lines[i]);
    const divider = tableCells(lines[i + 1]);
    return labels && divider?.length === labels.length && divider.every(cell => /^:?-{3,}:?$/.test(cell)) ?
      labels : null;
  };
  const startsBlock = i => fence.test(lines[i]) || heading.test(lines[i]) || listItem.test(lines[i]) || tableHead(i);
  for (let i = 0; i < lines.length;) {
    const line = lines[i++];
    if (!line.trim()) continue;
    const block = line.match(fence);
    const title = line.match(heading);
    const bullet = line.match(listItem);
    const columns = !block && !title && !bullet && tableHead(i - 1);
    if (block) {
      const code = [];
      const closing = new RegExp(`^\\s*${block[1][0]}{${block[1].length},}\\s*$`);
      while (i < lines.length && !closing.test(lines[i])) code.push(lines[i++]);
      if (i < lines.length) i++;
      out.append(codeBlock(code, block[2].toLowerCase()));
    } else if (title) {
      const node = element(title[1].length <= 2 ? "h3" : "h4", "heading-6");
      inline(node, title[2]);
      out.append(node);
    } else if (columns) {
      const rows = [];
      i++; // Markdown divider.
      for (let cells; (cells = tableCells(lines[i]))?.length === columns.length; i++) rows.push(cells);
      out.append(tableBlock(columns, rows));
    } else if (bullet) {
      const ordered = /^\d/.test(bullet[1]);
      const list = element(ordered ? "ol" : "ul");
      if (ordered) list.start = parseInt(bullet[1], 10);
      let next = bullet;
      while (next && /^\d/.test(next[1]) === ordered) {
        const li = element("li");
        inline(li, next[2]);
        list.append(li);
        next = lines[i]?.match(listItem);
        if (next && /^\d/.test(next[1]) === ordered) i++;
      }
      out.append(list);
    } else {
      const body = [line];
      while (i < lines.length && lines[i].trim() && !startsBlock(i)) body.push(lines[i++]);
      const p = element("p");
      body.forEach((value, index) => {
        if (index) p.append(element("br"));
        inline(p, value);
      });
      out.append(p);
    }
  }
  return out;
}
