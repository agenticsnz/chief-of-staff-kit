"use strict";
// Tool tags: each tool call is a button that expands to show its input and output.
// Text only: everything from the model goes in through textContent, never innerHTML.
(function (root) {
  const label = (name) => (name === "mcp__khive__request" ? "memory" : String(name || "tool"));
  const size = (n) => (n >= 1024 ? `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB` : `${n} chars`);
  let seq = 0;

  function section(doc, title, text, cut) {
    const h = doc.createElement("div"); h.className = "tp-h"; h.textContent = title;
    const pre = doc.createElement("pre"); pre.textContent = text;
    const out = [h, pre];
    if (cut) {
      const n = doc.createElement("div"); n.className = "tp-note";
      n.textContent = `Truncated: showing the first ${size(text.length)} of ${size(cut)}.`;
      out.push(n);
    }
    return out;
  }

  function draw(doc, v) {
    const t = v.t, waiting = v.live ? "(running…)" : "(no result recorded)";
    v.btn.classList.toggle("err", !!t.is_error);
    v.panel.replaceChildren(
      ...section(doc, "Input", typeof t.input === "string" ? t.input : (v.live ? "…" : "(not recorded)"), t.input_cut),
      ...section(doc, t.is_error ? "Error" : "Output", typeof t.output === "string" ? (t.output || "(empty)") : waiting, t.output_cut));
  }

  // t: {name, input?, input_cut?, output?, output_cut?, is_error?}; live: still streaming.
  function makeTool(doc, container, t, live = false) {
    const btn = doc.createElement("button"), panel = doc.createElement("div");
    btn.type = "button"; btn.className = "tool"; btn.textContent = label(t.name);
    panel.className = "tool-panel"; panel.hidden = true; panel.id = `tp${++seq}`;
    btn.setAttribute("aria-expanded", "false"); btn.setAttribute("aria-controls", panel.id);
    btn.addEventListener("click", () => {
      const open = panel.hidden;
      panel.hidden = !open; btn.setAttribute("aria-expanded", String(open));
    });
    container.append(btn, panel);
    const v = { btn, panel, live, t: { ...t } };
    draw(doc, v);
    return v;
  }

  function update(doc, v, patch) {
    const { id, ...rest } = patch;
    Object.assign(v.t, rest);
    draw(doc, v);
  }

  function finish(doc, v) { v.live = false; draw(doc, v); }

  root.AgentTools = { makeTool, update, finish, label };
  if (typeof module === "object" && module.exports) module.exports = root.AgentTools;
})(typeof window === "undefined" ? globalThis : window);
