// Matters, people and the memory files.
import { $, GAP, ago, api, attrs, bar, busyBtn, button, draw, esc, link, list, plusDays, rowHtml, say, segments, tag, toast, typingIn, url } from "../core.js";
import { done, editableList } from "../edit.js";
import { micButton } from "../mic.js";
import { showItem } from "./body.js";
import { find } from "./list.js";
import { R, V, loadRecap, onRecap, openOfMine } from "./store.js";
import { showTab } from "../tabs.js";

const parts = (text) => { const out = {}; let cur = ""; for (const ln of text.split("\n")) { if (ln.startsWith("## ")) out[(cur = ln.slice(3).trim())] = []; else if (cur && ln.trim()) out[cur].push(ln.replace(/^- /, "")); } return out; };
const mdLine = (t) => { const m = t.match(/^(.*?)\s*\(\[source\]\((https?:[^)]+)\)\)\s*$/); return m ? `${esc(m[1])} <a href="${url(m[2])}" target="_blank" rel="noopener">source</a>` : esc(t); };
const LIVE = ["active", "waiting"];
const matters = (live) => R.matters.filter((m) => LIVE.includes(m.status) === live);
const forMe = (id) => openOfMine().filter((i) => i.matter === id);
function matterTag(m) {
  if (m.silent) return "Still active?";
  if (m.status === "closed") return "closed";
  if (m.status === "parked") return m.return_on ? "back " + m.return_on.slice(5) : "";
  const n = forMe(m.id).length;
  return n ? `${n} for me` : "";
}
const matterRow = (m) => ({ id: m.id, title: m.title, sub: m.state || m.reason || "No news yet", tag: matterTag(m), kind: m.silent ? "hot" : "" });
const personRow = (p) => ({ id: p.name, title: p.name, sub: p.title || `${p.mine} from me, ${p.theirs} from them`, tag: p.last ? ago(p.last) : "" });
const fileRow = (f) => ({ id: f, title: f.split("/").pop().replace(/\.md$/, ""), sub: f });
// each tab: its rows, what to say when there are none, and the right side for the chosen one
const TABS = {
  on: { rows: () => matters(true).map(matterRow), none: ["No projects yet.", "Add one, or accept the ones Today suggests."], body: (id) => matterBody(id), add: "New project: a project, a case, a problem" },
  off: { rows: () => matters(false).map(matterRow), none: ["No projects yet.", ""], body: (id) => matterBody(id) },
  people: { rows: () => R.people.map(personRow), none: ["Nobody yet.", "Your direct reports come with an Update."], body: (id) => personBody(id), add: "Add a person, as in Outlook" },
  rules: { rows: () => [{ id: "rules", title: "My rules", sub: `${R.rules.length} rules; the model follows them, "Ignore: ..." needs no model` }], none: ["", ""], body: () => rulesBody(), add: "A new rule, e.g. Ignore: Weekly digest" },
  files: { rows: async () => (await api("GET", "/api/memory")).files.filter((x) => !x.startsWith("drafts/")).map(fileRow), none: ["No files yet.", ""], body: (id) => matterFile(id) },
};
async function renderMatters() {
  const tab = TABS[V.mTab], f = $("#matters-new"), asked = V.mTab;
  segments("#matters-tabs", [["on", "Running", matters(true).length], ["off", "Parked", matters(false).length], ["people", "People", R.people.length], ["rules", "Rules", R.rules.length], ["files", "Files"]], V.mTab, "seg");
  f.classList.toggle("hidden", !tab.add);
  f.name.placeholder = tab.add || "";
  const rows = await tab.rows();
  if (V.mTab !== asked) return;
  if (V.mTab !== "files" && !rows.some((r) => r.id === V.mSel)) V.mSel = (rows[0] || {}).id || "";
  const chosen = V.mTab === "files" ? V.mFile : V.mSel;
  draw("#matters-rows", rows.map((r) => rowHtml({ ...r, current: r.id === chosen })).join("") || `<div class="empty"><b>${tab.none[0]}</b><br>${tab.none[1]}</div>`);
  return chosen ? tab.body(chosen) : clearMatter();
}
function clearMatter() { draw("#matters-body", ""); bar("#matters-bar", ""); }
const openRows = (l, withWho) => list(l.map((i) => [button(i.action || i.summary, "inbtn", { do: "go", id: i.key }), tag(i.due, "hot"),
  withWho ? `<span class="muted">${esc(i.person || "")}${i.days ? `, ${i.days} d` : ""}</span>` : ""].join(" ")));
function happened(line) {
  const s = line.match(/^(\d{4}-\d\d-\d\d) · (.*)$/);
  return `${s ? `<time>${s[1].slice(5)}</time> ` : ""}${mdLine(s ? s[2] : line)}`;
}
const noteForm = (data, hint) => `<form class="fixline grow"${attrs(data)}><input name="note" data-k="note" aria-label="Note" placeholder="${hint}">${micButton("Dictate the note")}<button data-k="add">Add</button></form>`;
const renameForm = (title) => `<form class="fixline" data-rename="1"><input name="title" data-k="rename" aria-label="Name" value="${esc(title)}"><button class="primary">Rename</button></form>`;
async function remove(file) {
  const e = await api("DELETE", "/api/memory/file?name=" + encodeURIComponent(file));
  V.mSel = ""; V.mFile = "";
  clearMatter();
  await loadRecap();
  done("Deleted", e.id);
}
async function matterBody(id) {
  const m = R.matters.find((x) => x.id === id), file = `matters/${id}.md`, p = parts((await api("GET", "/api/memory/file?name=" + encodeURIComponent(file))).text);
  if (V.mSel !== id || !["on", "off"].includes(V.mTab)) return;
  const tl = [...(p.Timeline || [])].reverse().slice(0, 30);
  draw("#matters-body", `${V.renaming === id ? renameForm(m.title) : `<h2 class="big">${esc(m.title)}</h2>`}${(p.State || []).length ? editableList(file, p.State).replace("elines", "elines lead") : ""}
    <div class="two"><div><h3>Mine</h3>${openRows(forMe(id))}</div><div><h3>Waiting for</h3>${openRows(R.waiting.filter((i) => i.matter === id), true)}</div></div>
    <h3>Decided</h3>${editableList(file, p.Decisions || [])}${(p.Notes || []).length ? `<h3>Notes</h3>${editableList(file, p.Notes)}` : ""}
    <h3>What happened</h3>${editableList(file, tl, happened)}`);
  const status = LIVE.includes(m.status) ? button("Park", "", { st: "parked", k: "park" }) : button("Make it active", "", { st: "active", k: "act" });
  if (V.mergingProject === id) {
    const others = R.matters.filter((x) => x.id !== id && x.status !== "closed");
    return bar("#matters-bar", `<form class="fixline grow" data-mergeproject="${esc(id)}"><select name="into" aria-label="Into">${others.map((x) => `<option value="${esc(x.id)}">${esc(x.title)}</option>`).join("")}</select><button class="primary">Merge ${esc(m.title)} into it</button></form>${button("Cancel", "quietbtn", { mergeinto: "" })}`);
  }
  bar("#matters-bar", noteForm({ note: file }, "Add a note, or say what is different") + status + `<details class="menu up"><summary class="dots" data-k="more" title="More" aria-label="More">⋯</summary><div>${LIVE.includes(m.status) ? button("Close", "", { st: "closed" }) : ""}${button("Rename", "", { rename: id })}${button("Merge into another...", "", { mergeinto: id })}${button("Open the file", "", { file })}${button("Delete", "", { del: file })}</div></details>`);
}
function rulesBody() {
  draw("#matters-body", `<h2 class="big">My rules</h2><p class="lead">Made from your corrections, or written here. Each one can be changed or deleted; the file is rules.md in the memory.</p>
    ${R.rules.length ? editableList("rules.md", R.rules.map((r) => r + " (you)")) : `<p class="muted">No rules yet. When you correct the same thing twice, Today offers one.</p>`}`);
  bar("#matters-bar", "");
}
async function personBody(name) {
  const p = await api("GET", "/api/people/card?name=" + encodeURIComponent(name));
  if (V.mSel !== name || V.mTab !== "people") return;
  const rows = (l) => list(l.map((x) => `${link(x.link, x.action || x.title)} ${tag(x.due, "hot")}`));
  draw("#matters-body", `<h2 class="big">${esc(name)}</h2><p class="lead">${p.last ? "Last contact " + ago(p.last) : "No contact in the data yet."}</p>
    <div class="two"><div><h3>I owe</h3>${rows(p.mine)}</div><div><h3>They owe</h3>${rows(p.theirs)}</div></div>
    <h3>Notes</h3>${editableList(p.file, p.notes.map((n) => n.replace(/^- /, "")))}`);
  bar("#matters-bar", noteForm({ person: name }, "A note from your 1:1") + button("Prepare a 1:1", "", { one: name, k: "one" }) + button("Remove", "quietbtn", { rm: name, k: "rm" }));
}
async function matterFile(name) {
  if ($("#matters-body").file === name && typingIn($("#matters-body"))) return;
  const f = await api("GET", "/api/memory/file?name=" + encodeURIComponent(name));
  if (V.mFile !== name || V.mTab !== "files") return;
  const drawn = draw("#matters-body", `<h2 class="big">${esc(name)}</h2><p class="muted">Plain Markdown. Lines with (you) are yours and stay.</p>
    <textarea id="mem-text" data-k="mem" aria-label="File" rows="20" spellcheck="false">${esc(f.text)}</textarea>`);
  if (drawn) Object.assign($("#matters-body"), { file: name, opened: f.text });
  bar("#matters-bar", button("Save", "primary", { save: name, k: "save" }) + GAP + button("Open the folder", "quietbtn", { folder: 1, k: "fold" }) + button("Delete", "quietbtn", { del: name, k: "del" }));
}
async function saveFile() {   // true when there is nothing left to save
  const box = $("#matters-body"), ta = $("#mem-text");
  if (!ta || ta.value === box.opened) return true;
  try { await api("POST", "/api/memory/file", { name: box.file, text: ta.value, opened: box.opened }); box.opened = ta.value; toast("Saved"); return true; }
  catch (err) { say(err.message); return false; }
}
$("#matters-tabs").addEventListener("click", async (e) => { const b = e.target.closest("[data-seg]"); if (b && await saveFile()) { V.mTab = b.dataset.seg; V.mSel = ""; renderMatters(); } });
$("#matters-rows").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-row]");
  if (!b || !await saveFile()) return;
  V[V.mTab === "files" ? "mFile" : "mSel"] = b.dataset.row;
  document.activeElement.blur();
  renderMatters();
  $("#matters-body").scrollTop = 0;
});
$("#matters-new").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  try {
    if (V.mTab === "rules") await api("POST", "/api/rules", { text: f.name.value });
    else if (V.mTab === "people") { await api("POST", "/api/people", { name: f.name.value }); V.mSel = f.name.value.trim(); } else V.mSel = (await api("POST", "/api/matters", { title: f.name.value })).id;
    f.name.value = "";
    loadRecap();
  } catch (err) { say(err.message); }
});
$("#matters-body").addEventListener("submit", async (e) => {
  const f = e.target.closest("[data-rename]");
  if (!f) return;
  e.preventDefault();
  try { await api("POST", `/api/matters/${encodeURIComponent(V.mSel)}/rename`, { title: f.title.value }); V.renaming = ""; document.activeElement.blur(); await loadRecap(); } catch (err) { say(err.message); }
});
$("#matters-body").addEventListener("click", (e) => {
  const b = e.target.closest("[data-do=go]"), r = b && find(b.dataset.id);
  if (r) { V.tab = r.kind === "wait" ? "wait" : "me"; showTab("recap"); showItem(r.id); }
});
$("#matters-bar").addEventListener("click", async (e) => {
  const b = e.target.closest("button");
  if (!b || b.form) return;
  const d = b.dataset;
  try {
    if (d.st) {
      const parked = d.st === "parked" ? { reason: "parked in the window", return_on: plusDays(30) } : {};
      await api("POST", `/api/matters/${encodeURIComponent(V.mSel)}/status`, { status: d.st, ...parked });
      toast({ parked: "Parked; it comes back in 30 days", closed: "Closed", active: "Active again" }[d.st]);
      return loadRecap();
    }
    if (d.del) return await remove(d.del);
    if (d.mergeinto !== undefined) { V.mergingProject = d.mergeinto; return renderMatters(); }
    if (d.rename) { V.renaming = d.rename; await renderMatters(); $("[data-rename] input").select(); return; }
    if (d.file) { V.mTab = "files"; V.mFile = d.file; return renderMatters(); }
    if (d.one) return busyBtn(b, async () => { V.card = await api("POST", "/api/assistant/prep", { person: d.one }); V.meetTab = "ahead"; V.meet = V.card.id; showTab("meetings"); });
    if (d.rm) {
      await api("POST", "/api/people/remove", { name: d.rm });
      V.mSel = "";
      await loadRecap();
      return toast("Removed", 6000, ["Undo", async () => { await api("POST", "/api/people", { name: d.rm }); V.mSel = d.rm; loadRecap(); }]);
    }
    if (d.folder) return await api("POST", "/api/memory/open");
    if (d.save) await saveFile();
  } catch (err) { say(err.message); }
});
$("#matters-bar").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (e.target.dataset.mergeproject) {
    const src = e.target.dataset.mergeproject, into = e.target.into.value;
    try {
      const entry = await api("POST", "/api/projects/merge", { from: src, into });
      V.mergingProject = ""; V.mSel = into;
      await loadRecap();
      return done("Merged", entry.id);
    } catch (err) { return say(err.message); }
  }
  const f = e.target, note = f.note.value.trim();
  if (!note) return f.note.focus();
  try {
    if (f.dataset.person) await api("POST", "/api/people/note", { name: f.dataset.person, note });
    else { const x = await api("POST", "/api/memory/edit", { file: f.dataset.note, old: "", new: note }); if (x[0] && x[0].error) throw new Error(x[0].error); }
    f.note.value = ""; toast("Noted"); document.activeElement.blur(); renderMatters();
  } catch (err) { say(err.message); }
});

onRecap("matters", renderMatters);
