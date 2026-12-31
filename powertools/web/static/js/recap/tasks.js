// Tasks: every open task, filtered and grouped, several at once (done, later, project, star, merge), and a new one by hand.
// A click opens the task in Today.
import { $, api, button, cap, draw, esc, originPill, plain, plusDays, say, toast } from "../core.js";
import { onTab, showTab } from "../tabs.js";
import { showItem } from "./body.js";
import { R, V, loadRecap, onRecap } from "./store.js";

const picked = new Set();
const KIND = { todo: "To do", reply: "To answer", waiting: "I wait for it" };
const name = (t) => cap(t.name || t.action || t.summary || plain(t.title));
const mark = (t) => (t.star ? "★ " : t.prio && !t.prio_off ? "◆ " : "");
const groupOf = (t, by) => (by === "category" ? KIND[t.category] : t[by]) || (by === "matter_title" ? "No project" : by === "person" ? "Nobody named" : "");

function shown() {
  const q = $("#tasks-q").value.trim().toLowerCase(), kind = $("#tasks-kind").value, project = $("#tasks-project").value, onlyTop = $("#tasks-top").checked;
  return (R.tasks || []).filter((t) => (!kind || t.category === kind) && (!project || (t.matter || "") === project) && (!onlyTop || t.star || (t.prio && !t.prio_off))
    && (!q || [t.name, t.action, t.summary, t.title, t.person, t.people, t.matter_title].join(" ").toLowerCase().includes(q)));
}
function row(t) {
  const sub = [KIND[t.category], t.person || t.people, t.due && "until " + t.due, t.matter_title, t.sources_n > 1 && `${t.sources_n} conversations`].filter(Boolean).join(" · ");
  return `<div class="trow"><input type="checkbox" data-pick="${esc(t.key)}" aria-label="Pick" ${picked.has(t.key) ? "checked" : ""}>
    <span class="ttext" data-open="${esc(t.key)}" role="button" tabindex="0"><b>${originPill(t.source || "")}${esc(mark(t) + name(t))}</b><span>${esc(sub)}</span></span></div>`;
}
function renderTasks() {
  if (!R) return;
  const projects = R.matters.filter((m) => m.status !== "closed");
  const sel = $("#tasks-project"), now = sel.value;
  const opts = `<option value="">Every project</option>${projects.map((m) => `<option value="${esc(m.id)}">${esc(m.title)}</option>`).join("")}`;
  if (sel.dataset.html !== opts) { sel.innerHTML = opts; sel.dataset.html = opts; sel.value = now; }
  const rows = shown(), by = $("#tasks-group").value;
  for (const k of [...picked]) if (!R.tasks.some((t) => t.key === k)) picked.delete(k);
  let html = "";
  if (!by) html = rows.map(row).join("");
  else {
    const groups = {};
    rows.forEach((t) => (groups[groupOf(t, by)] ||= []).push(t));
    html = Object.keys(groups).sort().map((g) => `<h2>${esc(g)} <span class="muted">${groups[g].length}</span></h2>${groups[g].map(row).join("")}`).join("");
  }
  draw("#tasks-rows", html || `<div class="empty"><b>No task here.</b><br>Add one above, or run an Update in Today.</div>`);
  $("#tasks-count").textContent = `${rows.length} of ${(R.tasks || []).length}`;
  renderBulk(projects);
}
function renderBulk(projects) {
  const n = picked.size, box = $("#tasks-bulk");
  box.classList.toggle("hidden", !n);
  if (!n) return draw("#tasks-bulk", "");
  const move = `<select data-bulk-move aria-label="Move to a project"><option value="">Move to a project...</option>${projects.map((m) => `<option value="${esc(m.id)}">${esc(m.title)}</option>`).join("")}</select>`;
  draw("#tasks-bulk", `<b>${n} picked</b>${button("Done", "primary", { bulk: "done" })}${button("Tomorrow", "", { bulk: "snooze" })}${button("Star", "", { bulk: "star" })}
    ${n > 1 ? button("Merge into the first", "", { bulk: "merge" }) : ""}${move}${button("Clear", "quietbtn", { bulk: "clear" })}`, true);
}
async function bulk(action, value = "") {
  const keys = [...picked];
  if (action === "merge") {
    const [into, ...rest] = keys;
    await api("POST", "/api/tasks/merge", { keys: rest, into });
    picked.clear();
    await loadRecap();
    return toast(`${rest.length} merged`, 6000, ["Undo", async () => { for (const key of rest) await api("POST", "/api/tasks/split", { into, key }); loadRecap(); }]);
  }
  await api("POST", "/api/tasks/bulk", { keys, action, value });
  picked.clear();
  await loadRecap();
  const undo = action === "star" ? null : ["Undo", async () => { for (const key of keys) await api("POST", "/api/assistant/act", { key, action: "undo" }).catch(() => {}); loadRecap(); }];
  toast(`${keys.length} ${{ done: "done", snooze: "for tomorrow", matter: "moved", star: "starred" }[action]}`, 6000, action === "done" || action === "snooze" ? undo : undefined);
}

$("#tasks-rows").addEventListener("change", (e) => {
  const b = e.target.closest("[data-pick]");
  if (!b) return;
  b.checked ? picked.add(b.dataset.pick) : picked.delete(b.dataset.pick);
  renderTasks();
});
async function open(key) {
  const t = R.tasks.find((x) => x.key === key);
  V.tab = t && t.category === "waiting" ? "wait" : "me";
  showTab("recap");
  await showItem(key);
}
$("#tasks-rows").addEventListener("click", (e) => { const t = e.target.closest("[data-open]"); if (t) open(t.dataset.open); });
$("#tasks-rows").addEventListener("keydown", (e) => { const t = e.target.closest("[data-open]"); if (t && e.key === "Enter") open(t.dataset.open); });
$("#tasks-bulk").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-bulk]");
  if (!b) return;
  try {
    if (b.dataset.bulk === "clear") { picked.clear(); return renderTasks(); }
    await bulk(b.dataset.bulk, b.dataset.bulk === "snooze" ? plusDays(1) : "");
  } catch (err) { say(err.message); }
});
$("#tasks-bulk").addEventListener("change", async (e) => {
  const s = e.target.closest("[data-bulk-move]");
  if (s && s.value) try { await bulk("matter", s.value); } catch (err) { say(err.message); }
});
for (const id of ["#tasks-q", "#tasks-kind", "#tasks-project", "#tasks-group", "#tasks-top"]) $(id).addEventListener("input", renderTasks);
$("#task-new").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  try {
    const project = $("#tasks-project").value;
    await api("POST", "/api/tasks", { name: f.name.value, kind: f.kind.value, due: f.due.value, person: f.person.value, matter: project });
    f.reset();
    await loadRecap();
    toast("Added");
    f.name.focus();
  } catch (err) { say(err.message); }
});

onRecap("tasks", renderTasks);
onTab("tasks", renderTasks);

export { renderTasks };
