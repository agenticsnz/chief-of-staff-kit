"use strict";
const $ = (id) => document.getElementById(id);
const thread = $("thread"), input = $("input"), sendBtn = $("send");
let current = null, busy = false, agentName = "Agent";

// ---- Markdown, escape-first: nothing from the model reaches the DOM as raw HTML. ----
const esc = (s) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
function inline(s) {
  s = esc(s);
  s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>").replace(/(^|\W)_([^_\n]+)_(?=\W|$)/g, "$1<em>$2</em>");
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
  s = s.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" target="_blank" rel="noopener noreferrer">$2</a>');
  return s;
}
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
    if (/^#{1,6}\s/.test(l)) { out.push(`<h3>${inline(l.replace(/^#+\s/, ""))}</h3>`); i++; continue; }
    if (/^\s*([-*]|\d+\.)\s/.test(l)) {
      const ordered = /^\s*\d+\./.test(l), items = [];
      while (i < lines.length && /^\s*([-*]|\d+\.)\s/.test(lines[i])) items.push(lines[i++].replace(/^\s*([-*]|\d+\.)\s/, ""));
      const tag = ordered ? "ol" : "ul";
      out.push(`<${tag}>${items.map((t) => `<li>${inline(t)}</li>`).join("")}</${tag}>`); continue;
    }
    if (!l.trim()) { i++; continue; }
    const para = [];
    while (i < lines.length && lines[i].trim() && !/^(```|#{1,6}\s|\s*([-*]|\d+\.)\s)/.test(lines[i])) para.push(lines[i++]);
    out.push(`<p>${para.map(inline).join("<br>")}</p>`);
  }
  return out.join("");
}

// ---- Rendering ----
function addUser(text) {
  const d = document.createElement("div");
  d.className = "msg user";
  d.innerHTML = `<div class="bubble"></div>`;
  d.firstChild.textContent = text;
  thread.appendChild(d);
}
function addAgent(text = "") {
  const d = document.createElement("div");
  d.className = "msg agent";
  d.innerHTML = `<img src="/static/icon.svg" alt="" width="28" height="28"><div><div class="tools"></div><div class="body"></div></div>`;
  thread.appendChild(d);
  const body = d.querySelector(".body");
  body.innerHTML = md(text);
  return { body, tools: d.querySelector(".tools") };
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
      for (const m of c.messages) m.role === "user" ? addUser(m.text) : addAgent(m.text);
    } else { current = null; setEmpty(true); }
  }
  $("side").classList.remove("open");
  loadList(); scrollDown(); input.focus();
}

// ---- Sending, with streamed replies ----
async function send(text) {
  if (busy || !text.trim()) return;
  busy = true; sendBtn.disabled = true; setEmpty(false);
  addUser(text); input.value = ""; grow();
  const view = addAgent(""); view.body.innerHTML = `<p class="thinking cursor">Thinking</p>`; scrollDown();
  let reply = "";
  try {
    const r = await fetch("/api/send", { method: "POST", headers: { "Content-Type": "application/json" },
                                         body: JSON.stringify({ id: current, text }) });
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
        if (ev === "tool") { const t = document.createElement("span"); t.className = "tool"; t.textContent = data.name.replace(/^mcp__khive__request$/, "memory"); view.tools.appendChild(t); }
        if (ev === "delta") { reply += data.text; view.body.innerHTML = md(reply); view.body.classList.add("cursor"); }
        scrollDown();
      }
    }
  } catch (e) {
    reply += `\n\n_Couldn't reach ${agentName}: ${e.message}_`;
  }
  view.body.classList.remove("cursor");
  view.body.innerHTML = md(reply || "_(no reply)_");
  busy = false; sendBtn.disabled = false; loadList(); input.focus();
}

// ---- Wiring ----
function grow() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, innerHeight * 0.4) + "px"; }
input.addEventListener("input", grow);
input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(input.value); } });
$("composer").addEventListener("submit", (e) => { e.preventDefault(); send(input.value); });
document.querySelectorAll(".chip").forEach((b) => b.addEventListener("click", () => send(b.textContent)));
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
