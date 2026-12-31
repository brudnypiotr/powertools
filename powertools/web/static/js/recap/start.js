// The first look back: how far (30, 60, 90 or 365 days, each with what it costs), then the review of what it found.
import { $, api, bar, button, cap, draw, esc, plain, say, sure, toast } from "../core.js";
import { withToken } from "./connect.js";
import { R, V, loadRecap, select } from "./store.js";

let est = null, asking = false, failed = "";
const name = (i) => cap(i.name || i.action || i.summary || plain(i.title));
function tile(r) {
  const cost = R.llm && R.llm.provider === "copilot" ? (r.credits_known ? `about ${r.credits} AI credits` : `about ${r.credits} AI credits (a guess until the first ones are known)`) : "on this laptop, no credits";
  return `<label class="pick"><input type="radio" name="days" value="${r.days}" ${r.days === 90 ? "checked" : ""}><span><b>${r.days === 365 ? "A year" : r.days + " days"}</b><br>
    ${r.mail} mail threads, ${r.teams} chats; about ${r.calls} to the model<br>about ${r.minutes} min, ${cost}${r.cut ? "<br><span class=\"muted\">More than the look back reads: the newest are taken</span>" : ""}${r.days === 365 ? "<br><span class=\"muted\">Long: it runs in the background, the window can be used</span>" : ""}</span></label>`;
}
async function ask() {
  if (asking) return;
  asking = true;
  failed = "";
  try { await withToken(async () => { est = await api("GET", "/api/assistant/estimate"); }); } catch (e) { failed = e.message; }
  asking = false;
  if (V.mode !== "start") return;    // without a token the connect step shows; the count goes on after it
  bodyStart(true);
}
function bodyStart(force) {
  if (!est) {
    draw("#today-body", `<div class="form setup"><h2 class="big">How far back should it look?</h2><p class="lead">The first look reads your mail, chats and Jira of that time and turns them into tasks for you to review. It counts first, so you see what it costs.</p>
      ${failed ? `<p class="warn">Counting did not work: ${esc(failed)}</p>` : ""}<p>${button("Count", "primary", { do: "estimate", k: "est" })}</p></div>`, force);
    bar("#today-bar", "");
    return;
  }
  draw("#today-body", `<form class="form setup" data-start="1"><h2 class="big">How far back should it look?</h2>
    <p class="lead">Mail in which you are only in copy is first looked through by the cheap model; what it keeps and everything else is sorted by the main one. Nothing is sent.</p>
    ${(est.problems || []).map((p) => `<p class="warn">${esc(p)}</p>`).join("")}${est.ranges.map(tile).join("")}<div class="row0"><button class="primary">Start</button>${button("Count again", "quietbtn", { do: "estimate" })}</div></form>`, force);
  bar("#today-bar", "");
}

function bodyReview(force) {
  const rv = R.review || { tasks: [], old: [] };
  const groups = {};
  rv.tasks.forEach((t) => (groups[t.matter_title || t.suggest || "No project"] ||= []).push(t));
  const line = (t) => `<li>${button(name(t), "inbtn", { do: "row", id: t.key })} <span class="muted small">${esc(t.person || t.people || "")}${t.due ? ", until " + esc(t.due) : ""}</span></li>`;
  draw("#today-body", `<h2 class="big">Review of the first look</h2><p class="lead">${rv.tasks.length} tasks found. Open one to edit, merge, close or say it is not yours; what is left is taken as it is.</p>
    ${Object.keys(groups).sort().map((g) => `<h3>${esc(g)} <span class="muted">${groups[g].length}</span></h3><ul>${groups[g].map(line).join("")}</ul>`).join("")}
    ${rv.old.length ? `<h3>Probably done <span class="muted">${rv.old.length}</span></h3><p class="muted small">Older than 30 days, and you had the last word.</p><ul>${rv.old.map((t) => `<li>${esc(name(t))} ${button("Bring it back", "inbtn", { do: "back", id: t.key })}</li>`).join("")}</ul>` : ""}`, force);
  bar("#today-bar", button("Take the rest as it is", "primary", { do: "accept-review", k: "acc" }));
}

async function startClick(e) {
  const b = e.target.closest("[data-do]");
  if (!b || !["start", "review"].includes(V.mode)) return;
  try {
    if (b.dataset.do === "estimate") { est = null; draw("#today-body", `<p class="lead">Counting...</p>`, true); await ask(); }
    if (b.dataset.do === "accept-review") { await api("POST", "/api/assistant/accept-review"); select(""); await loadRecap(); toast("Taken"); }
    if (b.dataset.do === "back") { await api("POST", "/api/assistant/act", { key: b.dataset.id, action: "reopen" }); await loadRecap(); bodyReview(true); }
  } catch (err) { say(err.message); }
}
$("#today-body").addEventListener("click", startClick);
$("#today-bar").addEventListener("click", startClick);
$("#today-body").addEventListener("submit", async (e) => {
  const f = e.target;
  if (!f.dataset.start) return;
  e.preventDefault();
  e.stopImmediatePropagation();
  try {
    await api("POST", "/api/assistant/update", { range: { kind: "days", days: Number(f.days.value) }, scan: true });
    select("");
    setTimeout(loadRecap, 300);
  } catch (err) { say(err.message); }
}, true);

$("#start-over").addEventListener("click", (e) => sure(e.target, "All tasks go; profile, projects and rules stay.", [["Start over", async () => {
  try { await api("POST", "/api/assistant/start-over"); est = null; select(""); await loadRecap(); toast("From zero: Today shows the first look back", 5000); } catch (err) { say(err.message); }
}]]));

export { bodyReview, bodyStart };
