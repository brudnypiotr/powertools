// Today: what a click does. ON: the things that need no item; ITEM: the ones done with the open item (r).
import { $, api, busyBtn, plusDays, say, toast } from "../core.js";
import { tokenSaved, watchGraphToken } from "../graph.js";
import { showTab } from "../tabs.js";
import { renderBody, showItem } from "./body.js";
import { briefTitle, makeBrief, shownBrief } from "./brief.js";
import { openConnect, withToken } from "./connect.js";
import { rewrite, saveDraft } from "./draft.js";
import { find, next, renderToday, startOfDay } from "./list.js";
import { R, V, backToItem, loadRecap, opened, running, select } from "./store.js";

// ---------------------------------------------------------------- what leaves the list can be taken back
const UNDO = { delete: "Deleted", done: "Done", not_mine: "Not yours", mute: "Ignored from now on", snooze: "Later", category: "Moved" };
const post = (key, action, value = "") => api("POST", "/api/assistant/act", { key, action, value });
const undoToast = (text, id, undo) => toast(text, 6000, ["Undo", async () => {
  try { await undo(); select(id); await loadRecap(); } catch (e) { say(e.message); }
}]);
async function act(key, action, value) {
  const leaves = !!UNDO[action], to = next(key);
  await post(key, action, value);
  if (leaves) select(to);
  await loadRecap();
  if (leaves) undoToast(UNDO[action], key, () => post(key, "undo"));
}
async function closePromise(r, state) {
  const to = next(r.id), set = (s) => api("POST", "/api/assistant/promise", { id: r.p.id, state: s });
  await set(state);
  select(to);
  await loadRecap();
  undoToast("Closed", r.id, () => set("open"));
}
async function closeDraft(r, status) {
  const did = $("#today-body .draftcard").dataset.did, to = r.d ? next(r.id) : r.id;
  await api("POST", `/api/drafts/${did}/close`, { status });
  select(to);
  await loadRecap();
  renderBody(true);
  if (status === "dropped") undoToast("Thrown away", r.id, () => api("POST", `/api/drafts/${did}/restore`));
}
async function saveEdit(form) {
  const r = find(V.sel), v = (n) => form[n].value.trim();
  if (r.p) await api("POST", "/api/assistant/promise", { id: r.p.id, state: "open", what: v("action"), due: v("due") });
  else {
    const name = r.i.name || v("name") !== form.name.defaultValue ? v("name") : "";      // a name not typed follows the next step
    await post(r.id, "edit", JSON.stringify({ name, action: v("action") || name, due: v("due"), person: v("person") }));
    if (form.kind && form.kind.value !== r.i.category) await post(r.id, "category", form.kind.value);
  }
  V.editing = false;
  document.activeElement.blur();
  await loadRecap();
  renderBody(true);
  if (r.i) undoToast("Saved", r.id, () => post(r.id, "undo"));
}
async function newText(title, body) {   // a draft of the user's own, opened
  const d = await api("POST", "/api/drafts", { title, body });
  V.tab = "me";
  await loadRecap();
  return "d:" + d.id;
}
const ON = {
  brief: (b) => makeBrief(b.dataset.kind),
  "brief-close": () => { V.brief = null; V.noBrief = true; renderBody(true); },
  "brief-draft": async () => showItem(await newText(briefTitle(shownBrief().kind), shownBrief().lines.map((x) => "- " + x).join("\n"))),
  meet: (b) => { V.meet = b.dataset.id; V.card = null; showTab("meetings"); },
  "brief-stop": () => api("POST", "/api/ai/stop"),
  "token-get": async () => { await api("POST", "/api/graph/token/fetch"); watchGraphToken(0); await loadRecap(); },
  "token-no": () => { V.pending = null; backToItem(); renderToday(); },
  row: (b) => showItem(b.dataset.id),
  seen: async () => { await api("POST", "/api/assistant/seen", { keys: [] }); await loadRecap(); },
  "rule-yes": async (b) => { await api("POST", "/api/rules", { text: b.closest("[data-rule]").dataset.rule }); await loadRecap(); toast("Saved: Projects > Rules"); },
  "rule-no": async (b) => { await api("POST", "/api/rules/no", { text: b.closest("[data-rule]").dataset.rule }); await loadRecap(); },
  check: () => withToken(async () => { await api("POST", "/api/assistant/check"); setTimeout(loadRecap, 600); }),
};
const ITEM = {
  "p-done": (r) => closePromise(r, "done"),
  "p-no": (r) => closePromise(r, "dropped"),
  edit: () => { V.editing = !V.editing; renderBody(true); },
  wrong: () => { V.wrong = !V.wrong; renderBody(true); },
  draft: (r, b) => busyBtn(b, async () => { await api("POST", "/api/drafts", { key: r.id }); await loadRecap(); renderBody(true); }),
  copy: async () => { await saveDraft(); await navigator.clipboard.writeText($("#draft-text").value); toast("Copied"); },
  outlook: async () => {
    const d = await saveDraft();
    await withToken(async () => { await api("POST", `/api/drafts/${d.id}/outlook`); toast("In the Outlook drafts; you send it there", 4000); await loadRecap(); renderBody(true); });
  },
  drop: (r) => closeDraft(r, "dropped"),
  used: (r) => closeDraft(r, "used"),
  maybe: (r) => act(r.id, "matter", r.i.maybe),
  snooze: (r, b) => act(r.id, "snooze", plusDays(Number(b.dataset.days))),
  right: async (r) => { await act(r.id, "right"); toast("Noted"); },
  star: async (r) => { await post(r.id, "star"); await loadRecap(); renderBody(true); },
  merge: () => { V.merging = !V.merging; renderBody(true); },
  split: async (r, b) => {
    await api("POST", "/api/tasks/split", { into: r.id, key: b.dataset.key });
    await loadRecap(); renderBody(true);
    undoToast("Split", r.id, () => api("POST", "/api/tasks/merge", { keys: [b.dataset.key], into: r.id }));
  },
};
async function mergeInto(form) {
  const r = find(V.sel), keys = [...form.querySelectorAll("input[name=k]:checked")].map((x) => x.value);
  if (!keys.length) return say("Tick the tasks that belong to this one");
  await api("POST", "/api/tasks/merge", { keys, into: r.id });
  V.merging = false;
  await loadRecap();
  renderBody(true);
  undoToast(keys.length === 1 ? "Merged" : `${keys.length} merged`, r.id, async () => { for (const key of keys) await api("POST", "/api/tasks/split", { into: r.id, key }); });
}
async function addNote(form) {
  const text = form.note.value.trim();
  if (!text) return form.note.focus();
  await api("POST", "/api/tasks/note", { key: V.sel, text });
  form.note.value = "";
  await loadRecap();
  renderBody(true);
}
async function todayClick(e) {
  const b = e.target.closest("[data-do]");
  if (!b) return;
  const a = b.dataset.do, menu = b.closest("details.menu"), r = V.mode === "item" && find(V.sel);
  if (menu) menu.open = false;
  try {
    if (ON[a]) return await ON[a](b);
    if (!r) return;
    if (ITEM[a]) return await ITEM[a](r, b);
    await saveDraft();
    await act(r.id, a, b.dataset.value);
  } catch (err) { if (err.message === "token") openConnect(); else say(err.message); }
}
$("#today-body").addEventListener("click", todayClick);
$("#today-bar").addEventListener("click", todayClick);
$("#today-body").addEventListener("change", async (e) => {
  const s = e.target.closest("[data-do-change]");
  if (s) try { s.blur(); await act(V.sel, s.dataset.doChange, s.value); } catch (err) { say(err.message); }
});
$("#today-body").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  if (f.dataset.edit) { try { await saveEdit(f); } catch (err) { say(err.message); } return; }
  if (f.dataset.merge) { try { await mergeInto(f); } catch (err) { say(err.message); } return; }
  if (f.dataset.note) { try { await addNote(f); } catch (err) { say(err.message); } return; }
  if (f.id !== "token-form") return rewrite(f);
  try { await api("POST", "/api/graph/token", { token: f.token.value.trim() }); f.token.value = ""; tokenSaved(); } catch (err) { say(err.message); }
});

// ---------------------------------------------------------------- the list and its head
$("#today-rows").addEventListener("click", async (e) => {
  const row = e.target.closest("[data-row]"), fold = e.target.closest("[data-fold]"), b = e.target.closest("[data-do]"), s = b && b.closest(".suggest");
  if (row) return showItem(row.dataset.row);
  if (fold) { opened[fold.dataset.fold] = !opened[fold.dataset.fold]; return renderToday(); }
  if (s) try { return await act(s.dataset.key, b.dataset.do, s.querySelector("input").value); } catch (err) { return say(err.message); }
  todayClick(e);
});
const KEYS = { x: (r) => act(r.id, "done"), s: async (r) => { await post(r.id, "star"); await loadRecap(); }, l: (r) => act(r.id, "snooze", plusDays(1)),
  e: (r) => { V.editing = true; renderBody(true); } };
$("#today-rows").addEventListener("keydown", async (e) => {   // a key does it to the task the focus is on
  const row = e.target.closest(".prow"), fn = !e.ctrlKey && !e.metaKey && !e.altKey && KEYS[e.key];
  if (!row || !fn) return;
  const r = find(row.dataset.row);
  if (!r || !r.i || r.kind === "closed") return;
  e.preventDefault();
  if (V.sel !== r.id) await showItem(r.id);
  try { await fn(r); } catch (err) { say(err.message); }
  const again = document.querySelector(`#today-rows [data-row="${CSS.escape(V.sel)}"]`);
  if (again && e.key !== "e") again.focus();
});
$("#today-rows").addEventListener("keydown", (e) => {   // arrows walk the list
  const d = { ArrowDown: 1, ArrowUp: -1 }[e.key], rows = [...$("#today-rows").querySelectorAll(".prow")], at = rows.indexOf(document.activeElement);
  if (!d || at < 0 || !rows[at + d]) return;
  e.preventDefault();
  rows[at + d].focus();
  showItem(rows[at + d].dataset.row);
});
$("#today-rows").addEventListener("submit", async (e) => {
  e.preventDefault();
  try { await api("POST", "/api/assistant/feedback", { text: e.target.t.value }); toast("Thank you"); document.activeElement.blur(); loadRecap(); } catch (err) { say(err.message); }
});
$("#today-tabs").addEventListener("click", (e) => { const b = e.target.closest("[data-seg]"); if (b) { V.tab = b.dataset.seg; select(""); renderToday(); } });
$("#recap-range").addEventListener("change", (e) => $("#recap-since").classList.toggle("hidden", e.target.value !== "since"));
function range() {
  const v = $("#recap-range").value;
  return v === "new" ? { kind: "new" } : v === "since" ? { kind: "since", date: $("#recap-since").value } : { kind: "days", days: Number(v) };
}
$("#recap-update").addEventListener("click", async () => {
  try {
    if (running()) { await api("POST", "/api/assistant/stop"); toast("Stopping; what is sorted stays", 3000); }
    else {
      const day = startOfDay(), token = R.graph.has_token;
      await api("POST", "/api/assistant/update", { range: range(), brief: day });
      V.asked = null; V.noBrief = false;
      if (day) { V.tab = "me"; select(""); }
      if (day && !token) await ON["token-get"]();          // one click less: Graph Explorer opens right away
    }
    setTimeout(loadRecap, 300);
  } catch (e) { say(e.message); }
});
addEventListener("click", (e) => document.querySelectorAll("details.menu[open]").forEach((m) => { if (!m.contains(e.target)) m.open = false; }));
addEventListener("keydown", (e) => { if (e.key === "Escape") document.querySelectorAll("details.menu[open]").forEach((m) => (m.open = false)); });

export { newText };
