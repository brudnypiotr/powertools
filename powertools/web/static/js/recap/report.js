// Today, the right side: what the last Update changed. New, changed, closed by themselves (with the reason), and the pairs that
// may be the same task: the user merges them or says they are different. The whole Update can be undone here.
import { $, api, bar, button, cap, clockOf, draw, esc, plain, say, sure, toast } from "../core.js";
import { R, V, loadRecap, select } from "./store.js";

const CLOSED = { answer: "you answered", them: "it came", resolved: "done in Jira", update: "settled" };
const name = (i) => cap(i.name || i.action || i.summary || plain(i.title));
const line = (i, why) => `<li>${button(name(i), "inbtn", { do: "row", id: i.key })} <span class="muted small">${esc(plain(i.title))}${why ? ", " + esc(why) : ""}</span></li>`;
const part = (title, rows, why) => (rows.length ? `<h3>${title} <span class="muted">${rows.length}</span></h3><ul>${rows.map((i) => line(i, why && why(i))).join("")}</ul>` : "");
const pair = (u) => `<div class="unsure" data-key="${esc(u.task.key)}" data-same="${esc(u.same.key)}"><b>Is this the same task?</b>
  <div>${button(name(u.task), "inbtn", { do: "row", id: u.task.key })} <span class="muted">and</span> ${button(name(u.same), "inbtn", { do: "row", id: u.same.key })}</div>
  <div class="row0">${button("Merge them", "primary", { do: "merge-pair" })}${button("They are different", "", { do: "not-same" })}</div></div>`;

function bodyReport(force) {
  const r = R.report || {}, when = r.at ? clockOf(r.at) : "";
  draw("#today-body", `<h2 class="big">Since the last Update</h2><p class="lead">${when ? `Update of ${when}. ` : ""}Every change has its reason; open a task to see the sentence that decided it.</p>
    ${(r.unsure || []).length ? `<h3>To settle</h3>${r.unsure.map(pair).join("")}` : ""}
    ${part("New", r.new || [])}${part("Changed", r.updated || [])}${part("Closed by themselves", r.closed || [], (i) => CLOSED[i.done_by] || "")}`, force);
  bar("#today-bar", R.can_undo_update ? button("Undo this Update", "quietbtn", { do: "undo-update", k: "uu" }) : "");
}

async function reportClick(e) {
  const b = e.target.closest("[data-do]");
  if (!b || V.mode !== "report") return;
  const box = b.closest(".unsure");
  try {
    if (b.dataset.do === "merge-pair") {
      const into = box.dataset.same, key = box.dataset.key;
      await api("POST", "/api/tasks/merge", { keys: [key], into });
      await loadRecap();
      toast("Merged", 6000, ["Undo", async () => { await api("POST", "/api/tasks/split", { into, key }); await loadRecap(); }]);
    } else if (b.dataset.do === "not-same") {
      await api("POST", "/api/assistant/act", { key: box.dataset.key, action: "not_same", value: box.dataset.same });
      await loadRecap();
    } else if (b.dataset.do === "undo-update") {
      sure(b, "The lists go back to before the last Update.", [["Undo it", async () => {
        try { await api("POST", "/api/assistant/undo-update"); select(""); await loadRecap(); toast("Back to before the Update"); } catch (err) { say(err.message); }
      }]]);
    }
  } catch (err) { say(err.message); }
}
$("#today-body").addEventListener("click", reportClick);
$("#today-bar").addEventListener("click", reportClick);

export { bodyReport };
