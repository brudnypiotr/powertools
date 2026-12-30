// Today, the right side: one item, a promise, or a text of the user's own. First the next step, last "this is wrong".
import { GAP, SRC, bar, button, cap, draw, esc, link, outLink, plain, tag, url } from "../core.js";
import { micButton } from "../mic.js";
import { draftCard, draftOf } from "./draft.js";
import { find, openRows } from "./list.js";
import { R, V } from "./store.js";

const BODY = "#today-body", BAR = "#today-bar";
function bodyItem(force) {
  const r = find(V.sel);
  return r.p ? promiseBody(r.p, force) : r.i ? conversationBody(r, force) : textBody(r.d, force);
}
function promiseBody(p, force) {
  const to = p.to && !/^me$/i.test(p.to) ? " to " + esc(p.to) : "";
  if (V.editing) return editForm({ action: p.what, due: p.due }, false, force);
  draw(BODY, `<h2 class="big">${esc(cap(p.what))}</h2><p class="lead">${p.mine ? "You promised it" : `${esc(p.who)} promised it`}${to}.</p>
    <dl><dt>Due</dt><dd>${esc(p.due || "no date")}</dd><dt>From</dt><dd>${SRC[p.source] || ""}, ${link(p.link, plain(p.title))}</dd><dt>Why here</dt><dd><q>${esc(p.quote)}</q></dd></dl>`, force);
  bar(BAR, button("Done", "primary", { do: "p-done", k: "p1" }) + button("Edit", "", { do: "edit", k: "pe" }) + GAP + button("Not a promise", "quietbtn", { do: "p-no", k: "p2" }));
}
function textBody(d, force) {
  draw(BODY, `<input class="titleedit" data-k="title" aria-label="Title" value="${esc(d.title)}">${draftCard(d)}`, force);
  bar(BAR, button("Copy", "primary", { do: "copy", k: "c" }) + button("Done", "", { do: "used", k: "u" }));
}

// ---------------------------------------------------------------- a conversation
function conversationBody(r, force) {
  const i = r.i, d = draftOf(r), who = i.person || i.people || "";
  if (V.editing) return editForm(i, true, force);
  if (V.merging) return mergeForm(r, force);
  const manual = i.source === "manual";
  draw(BODY, `<h2 class="big">${i.star ? "★ " : ""}${esc(cap(i.name || i.action || i.summary || plain(i.title)))}</h2>${i.name && i.action && i.name !== i.action ? `<p class="lead">Next: ${esc(i.action)}</p>` : ""}${i.action && i.summary ? `<p class="lead">${esc(i.summary)}</p>` : ""}
    ${prioNote(i)}
    ${i.orders ? `<div class="note">This text gives orders to an AI. Check it yourself.</div>` : ""}
    <dl><dt>${manual ? "Who" : "From"}</dt><dd>${who ? `<b>${esc(who)}</b>` : ""}${manual ? (who ? "" : "nobody named") : `${who ? ", " : ""}${SRC[i.source] || ""}, ${link(i.link, plain(i.title))}`}</dd>
    <dt>When</dt><dd>${whenOf(i.last)} ${tag(i.due, "hot")} ${i.quiet ? tag(`quiet for ${i.days} days`, "hot") : ""}</dd>
    <dt>Project</dt><dd>${matterPicker(i)}</dd>${manual ? "" : `<dt>Why here</dt><dd>${why(i)}</dd>`}${merged(i)}${others(r)}${notes(i)}</dl>${d ? draftCard(d) : ""}
    ${noteForm()}${history(i)}`, force);
  bar(BAR, r.kind === "closed" ? button("Bring it back", "primary", { do: "reopen", k: "a1" }) + GAP + button("Delete", "quietbtn", { do: "delete", k: "a5" }) : actions(r, d));
}
const KINDS = [["todo", "To do"], ["reply", "To answer"], ["waiting", "I wait for it"]];
function editForm(x, withPerson, force) {   // the user's own words: they stay when the conversation goes on
  const field = (name, label, value) => `<label>${label}<span class="microw"><input name="${name}" data-k="e-${name}" value="${esc(value || "")}">${micButton()}</span></label>`;
  const kind = withPerson ? `<label>Kind<select name="kind" data-k="e-kind">${KINDS.map(([k, l]) => `<option value="${k}" ${x.category === k ? "selected" : ""}>${l}</option>`).join("")}</select></label>` : "";
  draw(BODY, `<form class="form" data-edit="1"><h2 class="big">Edit</h2>${withPerson ? field("name", "Task", x.name || x.action || x.summary) : ""}${field("action", withPerson ? "Next step" : "What to do", x.action || x.summary)}${field("due", "Until when", x.due)}${withPerson ? field("person", "Who", x.person) + kind : ""}
    <div class="row0"><button class="primary">Save</button>${button("Cancel", "quietbtn", { do: "edit" })}</div></form>`, force);
  bar(BAR, "");
}
function mergeForm(r, force) {   // this task and others into one
  const rows = (R.tasks || []).filter((t) => t.key !== r.id);
  draw(BODY, `<form class="form" data-merge="1"><h2 class="big">Merge into this task</h2><p class="lead">${esc(cap(r.i.name || r.i.action || plain(r.i.title)))}</p>
    <p class="muted">The tasks you tick become part of this one: their conversations, notes and history. Undo splits them again.</p>
    <div class="pane-scroll" style="max-height:50vh">${rows.map((t) => `<label class="check"><input type="checkbox" name="k" value="${esc(t.key)}"> ${esc(cap(t.name || t.action || t.summary || plain(t.title)))} <span class="muted small">${esc(t.person || "")} ${esc(plain(t.title))}</span></label>`).join("") || `<p class="muted">No other open task.</p>`}</div>
    <div class="row0"><button class="primary">Merge</button>${button("Cancel", "quietbtn", { do: "merge" })}</div></form>`, force);
  bar(BAR, "");
}
function prioNote(i) {   // the model's "important today", with the reason
  if (i.star || !i.prio || i.prio_off) return "";
  return `<div class="note">◆ Important today: ${esc(i.prio)}. ${button("★ Take it", "inbtn", { do: "star", k: "pstar" })} ${button("Not important", "inbtn", { do: "prio_off", k: "poff" })}</div>`;
}
function merged(i) {    // the tasks merged into this one, each can be split again
  const rows = (R.merged || {})[i.key] || [];
  return rows.length ? `<dt>Merged</dt><dd>${rows.map((x) => `${link(x.link, plain(x.title))} ${button("Split", "inbtn", { do: "split", key: x.key })}`).join("<br>")}</dd>` : "";
}
const notes = (i) => ((i.notes || []).length ? `<dt>Notes</dt><dd>${i.notes.map((n) => esc(n.text || n)).join("<br>")}</dd>` : "");
const noteForm = () => `<form class="fixline" data-note="1"><input name="note" data-k="tnote" aria-label="Note" placeholder="A note on this task">${micButton("Dictate the note")}<button data-k="tadd">Add</button></form>`;
const BYW = { you: "you", update: "Update", model: "model" };
function history(i) {
  const rows = [...(i.history || [])].reverse().slice(0, 12);
  return rows.length ? `<details><summary class="muted small">History</summary><ul class="history">${rows.map((h) => `<li><time>${esc(whenOf(h.at))}</time><span class="by">${esc(BYW[h.by] || h.by)}</span><span>${esc(h.what)}</span></li>`).join("")}</ul></details>` : "";
}
function others(r) {   // the other things in the same conversation
  const conv = r.i.parent || r.i.key, rows = openRows().filter((x) => x.i && x.id !== r.id && (x.i.parent || x.i.key) === conv);
  return rows.length ? `<dt>Also in it</dt><dd>${rows.map((x) => button(x.title, "inbtn", { do: "row", id: x.id })).join("<br>")}</dd>` : "";
}
const whenOf = (iso) => new Date(iso).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
function matterPicker(i) {
  const matters = R.matters.filter((m) => m.status !== "closed" || m.id === i.matter);
  const options = matters.map((m) => `<option value="${esc(m.id)}" ${m.id === i.matter ? "selected" : ""}>${esc(m.title)}</option>`).join("");
  return `<select data-do-change="matter" data-k="matter" aria-label="Matter"><option value="">none</option>${options}</select>
    ${i.maybe_title ? button(i.maybe_title + "?", "inbtn", { do: "maybe", k: "maybe" }) : ""}`;
}
const BY = { rule: "Automatic sender.", you: "You decided it." };
function why(i) {
  if (i.error) return `<span class="err">${esc(i.error)}</span>`;
  const proof = i.quote ? `<q>${esc(i.quote)}</q>` : `<span class="muted">${BY[i.by] || "The model gave no sentence that proves it: check the source."}</span>`;
  return `${proof} ${i.reviewed ? `<span class="muted small">Checked by you</span>` : button("That is right", "inbtn", { do: "right", k: "right" })}`;
}
function actions(r, d) {
  const i = r.i, canDraft = ["mail", "teams"].includes(i.source) && ["me", "wait"].includes(r.kind);
  const done = d || canDraft ? button("Done", "", { do: "done", k: "a2" }) : "";
  return firstAction(r, d, canDraft) + done + starBtn(i) + LATER + MORE + GAP + button("This is wrong", "quietbtn", { do: "wrong", k: "a4" }, `aria-expanded="${V.wrong}"`) + (V.wrong ? wrongChips(i) : "");
}
function firstAction(r, d, canDraft) {
  const main = (text, what) => button(text, "primary", { do: what, k: "a1" });
  if (d && r.i.source === "mail") {
    if (!d.outlook) return main("To Outlook drafts", "outlook");
    if (!d.same) return main("New text to Outlook drafts", "outlook");
    return url(d.outlook) ? outLink(d.outlook, "Open it in Outlook", "primary") : `<button type="button" class="primary" disabled>In Outlook drafts</button>`;
  }
  if (d) return main("Copy for Teams", "copy");
  if (canDraft) return main(r.kind === "wait" ? "Write a reminder" : "Write a draft", "draft");
  return main(r.kind === "chg" ? "Got it" : "Done", "done");
}
const LATER = `<details class="menu up"><summary data-k="later">Later</summary><div>${[["Tomorrow", 1], ["In 3 days", 3], ["In a week", 7]]
  .map(([label, days]) => button(label, "", { do: "snooze", days })).join("")}</div></details>`;
const MORE = `<details class="menu up"><summary class="dots" data-k="more" title="Edit, merge or delete" aria-label="More">⋯</summary><div>${button("Edit", "", { do: "edit" })}${button("Merge with...", "", { do: "merge" })}${button("Delete", "", { do: "delete" })}</div></details>`;
const starBtn = (i) => button(i.star ? "★ Starred" : "☆ Star", i.star ? "pillbtn" : "", { do: "star", k: "star" }, `title="On top of Today (s)" aria-pressed="${!!i.star}"`);
const WRONG = [["not_mine", "", "Not mine"], ["category", "todo", "For me to do"], ["category", "reply", "For me to answer"], ["category", "waiting", "I wait for it"],
  ["category", "fyi", "Only good to know"], ["mute", "", "Ignore this conversation"]];
const wrongChips = (i) => `<div class="chipsrow">${WRONG.filter(([a, c]) => a !== "category" || c !== i.category)
  .map(([a, c, label]) => button(label, "pillbtn", { do: a, value: c, k: `w-${a}${c}` })).join("")}</div>`;

export { bodyItem };
