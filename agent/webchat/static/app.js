"use strict";
const $ = (id) => document.getElementById(id);
const thread = $("thread"), input = $("input"), sendBtn = $("send");
let current = null, busy = false, agentName = "Agent";

// ---- Markdown, escape-first: nothing from the model reaches the DOM as raw HTML. ----
const esc = (s) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
function inline(s) {
  const keep = [];
  s = esc(s).replace(/`([^`]+)`/g, (_, c) => `\u0000${keep.push(`<code>${c}</code>`) - 1}\u0000`);
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, t, u) => `\u0000${keep.push(`<a href="${u}" target="_blank" rel="noopener noreferrer">${t}</a>`) - 1}\u0000`);
  s = s.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, (_, p, u) => `${p}\u0000${keep.push(`<a href="${u}" target="_blank" rel="noopener noreferrer">${u}</a>`) - 1}\u0000`);
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>").replace(/(^|\W)_([^_\n]+)_(?=\W|$)/g, "$1<em>$2</em>");
  return s.replace(/\u0000(\d+)\u0000/g, (_, i) => keep[+i]);
}
const cells = (l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
const isRule = (l) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(l);
const BLOCK = /^(```|#{1,6}\s|\s*([-*]|\d+\.)\s|>|---+\s*$)/;
function md(src) {
  const out = [], lines = src.replace(/\r/g, "").split("\n");
  let i = 0;
  while (i < lines.length) {
    const l = lines[i];
    if (/^```/.test(l)) {
      const buf = []; i++;
      while (i < lines.length && !/^```/.test(lines[i])) buf.push(lines[i++]);
      i++; out.push(`<pre><code>${esc(buf.join("\n"))}</code></pre>`); continue;
    }
    const h = l.match(/^(#{1,6})\s+(.*)/);
    if (h) { const n = Math.min(h[1].length + 1, 5); out.push(`<h${n}>${inline(h[2])}</h${n}>`); i++; continue; }
    if (/^---+\s*$/.test(l)) { out.push("<hr>"); i++; continue; }
    if (/^>/.test(l)) {
      const buf = [];
      while (i < lines.length && /^>/.test(lines[i])) buf.push(lines[i++].replace(/^>\s?/, ""));
      out.push(`<blockquote>${md(buf.join("\n"))}</blockquote>`); continue;
    }
    if (l.includes("|") && i + 1 < lines.length && lines[i + 1].includes("-") && isRule(lines[i + 1])) {
      const head = cells(l), rows = []; i += 2;
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) rows.push(cells(lines[i++]));
      out.push(`<div class="tbl"><table><thead><tr>${head.map((c) => `<th>${inline(c)}</th>`).join("")}</tr></thead><tbody>` +
        rows.map((r) => `<tr>${head.map((_, k) => `<td>${inline(r[k] || "")}</td>`).join("")}</tr>`).join("") + "</tbody></table></div>");
      continue;
    }
    if (/^\s*([-*]|\d+\.)\s/.test(l)) {
      const ordered = /^\s*\d+\./.test(l), items = [];
      while (i < lines.length && /^\s*([-*]|\d+\.)\s/.test(lines[i])) items.push(lines[i++].replace(/^\s*([-*]|\d+\.)\s/, ""));
      const tag = ordered ? "ol" : "ul";
      out.push(`<${tag}>${items.map((t) => `<li>${inline(t)}</li>`).join("")}</${tag}>`); continue;
    }
    if (!l.trim()) { i++; continue; }
    const para = [];
    while (i < lines.length && lines[i].trim() && !BLOCK.test(lines[i])) para.push(lines[i++]);
    if (!para.length) para.push(lines[i++]);
    out.push(`<p>${para.map(inline).join("<br>")}</p>`);
  }
  return out.join("");
}

// ---- Rendering ----
function addUser(text, images = []) {
  const d = document.createElement("div");
  d.className = "msg user";
  d.innerHTML = `<div class="bubble"></div>`;
  for (const src of images) { const im = document.createElement("img"); im.className = "att"; im.alt = "attached image"; im.src = src; d.firstChild.appendChild(im); }
  if (text && !(images.length && text === "(image)")) { const t = document.createElement("div"); t.textContent = text; d.firstChild.appendChild(t); }
  thread.appendChild(d);
}
function addAgent(text = "", tools = []) {
  const d = document.createElement("div");
  d.className = "msg agent";
  d.innerHTML = `<img src="/static/icon.svg" alt="" width="28" height="28"><div class="rw"><div class="tools"></div><div class="body"></div></div>`;
  thread.appendChild(d);
  const body = d.querySelector(".body");
  body.innerHTML = md(text);
  const box = d.querySelector(".tools");
  for (const t of tools) AgentTools.makeTool(document, box, t);
  return { body, tools: box, live: new Map() };
}
const scrollDown = () => (thread.scrollTop = thread.scrollHeight);
function setEmpty(on) { $("empty").hidden = !on; }

// ---- Conversations ----
function ago(t) {
  const s = Date.now() / 1000 - t;
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(t * 1000).toLocaleDateString();
}
async function loadList() {
  const r = await fetch("/api/conversations");
  if (!r.ok) return;
  const list = await r.json(), nav = $("convs");
  nav.innerHTML = "";
  for (const c of list) {
    const a = document.createElement("a");
    a.href = `#${c.id}`;
    a.className = c.id === current ? "on" : "";
    a.textContent = c.title;
    const w = document.createElement("span"); w.className = "when"; w.textContent = ago(c.updated);
    a.appendChild(w);
    nav.appendChild(a);
  }
}
async function open(id) {
  current = id || null;
  thread.querySelectorAll(".msg").forEach((m) => m.remove());
  $("title").textContent = "New conversation"; $("del").hidden = !current;
  setEmpty(!current);
  if (current) {
    const r = await fetch(`/api/conversations/${current}`);
    if (r.ok) {
      const c = await r.json();
      $("title").textContent = c.title;
      for (const m of c.messages) m.role === "user" ? addUser(m.text, (m.images || []).map((n) => `/api/img/${n}`)) : addAgent(m.text, m.tools || []);
    } else { current = null; setEmpty(true); }
  }
  $("side").classList.remove("open");
  loadList(); scrollDown(); input.focus();
}

// ---- Sending, with streamed replies ----
// ---- Image attachments ----
const MAX_IMG = 5 * 1024 * 1024, MAX_N = 4, OK = ["image/png", "image/jpeg", "image/gif", "image/webp"];
let pending = [];   // {file, url}
function flash(msg) { const e = $("err"); e.textContent = msg; e.hidden = !msg; if (msg) setTimeout(() => { if (e.textContent === msg) e.hidden = true; }, 5000); }
function addFiles(files) {
  for (const f of files) {
    if (!OK.includes(f.type)) { flash(`${f.name || "That file"} isn't a PNG, JPEG, GIF or WebP image.`); continue; }
    if (f.size > MAX_IMG) { flash(`${f.name || "Image"} is ${(f.size / 1048576).toFixed(1)} MB; the limit is 5 MB.`); continue; }
    if (pending.length >= MAX_N) { flash(`At most ${MAX_N} images per message.`); break; }
    pending.push({ file: f, url: URL.createObjectURL(f) });
  }
  drawPending();
}
function drawPending() {
  const box = $("thumbs"); box.innerHTML = ""; box.hidden = !pending.length;
  pending.forEach((p, i) => {
    const w = document.createElement("div"); w.className = "thumb";
    const im = document.createElement("img"); im.src = p.url; im.alt = "";
    const x = document.createElement("button"); x.type = "button"; x.textContent = "×"; x.setAttribute("aria-label", "Remove image");
    x.onclick = () => { URL.revokeObjectURL(p.url); pending.splice(i, 1); drawPending(); };
    w.append(im, x); box.appendChild(w);
  });
}
const b64 = (f) => new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result.split(",")[1]); r.onerror = no; r.readAsDataURL(f); });

async function send(text) {
  if (busy || (!text.trim() && !pending.length)) return;
  busy = true; sendBtn.disabled = true; setEmpty(false);
  const atts = pending; pending = []; drawPending();
  addUser(text, atts.map((p) => p.url)); input.value = ""; grow();
  const view = addAgent(""); view.body.innerHTML = `<p class="thinking cursor">Thinking</p>`; scrollDown();
  let reply = "";
  try {
    const r = await fetch("/api/send", { method: "POST", headers: { "Content-Type": "application/json" },
                                         body: JSON.stringify({ id: current, text, images: await Promise.all(atts.map((p) => b64(p.file))) }) });
    if (!r.ok && r.status !== 403) { let m = ""; try { m = (await r.json()).error; } catch {} throw new Error(m || `HTTP ${r.status}`); }
    if (!r.ok || !r.body) throw new Error(r.status === 403 ? "Not signed in. Reload the page." : `HTTP ${r.status}`);
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let k;
      while ((k = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, k); buf = buf.slice(k + 2);
        const ev = (chunk.match(/^event: (.*)$/m) || [])[1], data = JSON.parse((chunk.match(/^data: (.*)$/m) || [, "{}"])[1]);
        if (ev === "conv" && !current) { current = data.id; history.replaceState(null, "", `#${current}`); $("title").textContent = data.title; $("del").hidden = false; }
        if (ev === "tool") view.live.set(data.id, AgentTools.makeTool(document, view.tools, { name: data.name }, true));
        if ((ev === "tool_input" || ev === "tool_result") && view.live.has(data.id)) AgentTools.update(document, view.live.get(data.id), data);
        if (ev === "delta") { reply += data.text; view.body.innerHTML = md(reply); view.body.classList.add("cursor"); }
        scrollDown();
      }
    }
  } catch (e) {
    reply += `\n\n_Couldn't reach ${agentName}: ${e.message}_`;
  }
  view.live.forEach((v) => AgentTools.finish(document, v));
  view.body.classList.remove("cursor");
  view.body.innerHTML = md(reply || "_(no reply)_");
  busy = false; sendBtn.disabled = false; loadList(); input.focus();
}

// ---- Wiring ----
function grow() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, innerHeight * 0.4) + "px"; }
input.addEventListener("input", grow);
input.addEventListener("paste", (e) => { const fs = [...(e.clipboardData?.files || [])].filter((f) => f.type.startsWith("image/")); if (fs.length) { e.preventDefault(); addFiles(fs); } });
$("attach").addEventListener("click", () => $("file").click());
$("file").addEventListener("change", (e) => { addFiles(e.target.files); e.target.value = ""; });
const dropZone = $("composer");
window.addEventListener("dragover", (e) => { if ([...(e.dataTransfer?.types || [])].includes("Files")) e.preventDefault(); });
window.addEventListener("drop", (e) => { if (e.dataTransfer?.files.length) { e.preventDefault(); addFiles(e.dataTransfer.files); } });
input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(input.value); } });
$("composer").addEventListener("submit", (e) => { e.preventDefault(); send(input.value); });
document.querySelectorAll(".chip").forEach((b) => b.addEventListener("click", () => send(b.dataset.prompt || b.textContent)));
$("newChat").addEventListener("click", () => { history.replaceState(null, "", "#"); open(null); });
$("menu").addEventListener("click", () => $("side").classList.toggle("open"));
$("del").addEventListener("click", async () => {
  if (!current) return;
  await fetch(`/api/conversations/${current}`, { method: "DELETE" });
  history.replaceState(null, "", "#"); open(null);
});
window.addEventListener("hashchange", () => { const id = location.hash.slice(1); if (id !== (current || "")) open(id); });
fetch("/api/meta").then((r) => r.ok ? r.json() : null).then((m) => {
  if (!m) return;
  agentName = m.name || agentName;
  document.title = agentName;
  document.querySelectorAll(".agent-name").forEach((e) => (e.textContent = agentName));
  input.placeholder = `Message ${agentName}`;
  if (m.owner) $("hello").textContent = `Hello, ${m.owner}.`;
});
open(location.hash.slice(1));
