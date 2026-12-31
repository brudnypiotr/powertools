// Today, the list on the left.
import { $, SRC, ago, button, cap, clockOf, draw, esc, isToday, plain, rowHtml, segments, setText } from "../core.js";
import { renderBody } from "./body.js";
import { connectDone, tokenMin } from "./connect.js";
import { renderSetup } from "./setup.js";
import { R, V, meetingsToday, onRecap, openOfMine, opened, running } from "./store.js";

// ---------------------------------------------------------------- rows: { id, kind, title, sub, tag, hot } and i, p or d (item, promise, draft)
const TABS = [["me", "For me"], ["wait", "Waiting"], ["chg", "Changed"]];
const TOP = new Set();      // keys shown in Top, left out of the other groups
const kindOf = (i) => (i.category === "waiting" ? "wait" : "me");
const item = (kind) => (i) => {
  const who = i.person || i.people || SRC[i.source] || "";
  return { id: i.key, i, kind, src: i.source || "", title: i.error ? "Not sorted: " + plain(i.title) : cap(i.name || i.action || i.summary || plain(i.title)),
    mark: i.star ? "★" : i.prio && !i.prio_off && kind !== "closed" ? "◆" : "",
    sub: [who, plain(i.title), i.matter_title].filter(Boolean).join(", "), tag: itemTag(kind, i), hot: kind !== "closed" && (!!i.due || i.quiet), unread: !!i.unread };
};
const CLOSED = { answer: "you answered", them: "they answered", resolved: "done in Jira", update: "settled" };
function itemTag(kind, i) {
  if (kind === "closed" && CLOSED[i.done_by]) return CLOSED[i.done_by];
  if (kind !== "closed" && !i.star && i.prio && !i.prio_off && TOP.has(i.key)) return i.prio;
  return kind === "me" && i.wrote ? "you wrote" : i.due || ago(i.last);
}
const promise = (p) => ({ id: "p:" + p.id, p, kind: "promise", title: cap(p.what), tag: p.due || ago(p.last), hot: !!p.due,
  sub: `${p.mine ? "You promised" + (p.to ? " " + p.to : "") : p.who + " promised"}, ${plain(p.title)}` });
const text = (d) => ({ id: "d:" + d.id, d, kind: "text", title: d.title, sub: "Draft", tag: d.created.slice(5, 10) });
const group = (name, rows, folded = false) => ({ name, rows, folded });
const notTop = (l) => l.filter((i) => !TOP.has(i.key));
function top() {     // my stars first, then what the model finds important today (at most five, with the reason)
  const rows = [...R.stars, ...R.proposed];
  TOP.clear();
  rows.forEach((i) => TOP.add(i.key));
  return rows.map((i) => item(kindOf(i))(i));
}
const GROUPS = {
  me: () => [
    group("Top today", top()),
    group("Decide", notTop(R.decisions).map(item("me"))),
    group("Do", [...notTop(R.mine).filter((i) => i.category === "todo").map(item("me")), ...R.promised.map(promise)]),
    group("Answer", notTop(R.mine).filter((i) => i.category === "reply").map(item("me"))),
    group("Not sorted yet", R.unsorted.map(item("chg"))),
    group("Answered", R.answered.map(item("closed")), true),
    group("My texts", R.draft_list.filter((d) => !d.key).map(text))],
  wait: () => [
    group("Quiet for long", notTop(R.waiting).filter((i) => i.quiet).map(item("wait"))),
    group("Still in time", notTop(R.waiting).filter((i) => !i.quiet).map(item("wait"))),
    group("Promised to me", R.owed.map(promise))],
  chg: () => [
    group("Changed", R.changed.map(item("chg"))),
    group("Ignored", R.ignored.map(item("chg")), true),
    group("Done and later", R.closed.map(item("closed")), true)],
};
const shownRows = (tab) => GROUPS[tab]().filter((g) => !g.folded).flatMap((g) => g.rows);
const find = (id) => Object.values(GROUPS).flatMap((f) => f()).flatMap((g) => g.rows).find((r) => r.id === id);
function next(id) {   // the row after this one, so the work goes on
  const rows = shownRows(V.tab), at = rows.findIndex((r) => r.id === id);
  return at < 0 ? "" : (rows[at + 1] || rows[at - 1] || { id: "" }).id;
}
const openRows = () => [...shownRows("me"), ...shownRows("wait")];
const mineFirst = () => openOfMine().sort((a, b) => !!b.due - !!a.due).slice(0, 3);

// ---------------------------------------------------------------- the head: when, how far, Update or Stop
function renderHead() {
  const job = R.job || {}, w = running(), l = R.last || {};
  setText("#today-status", w ? doing(job) : asOf(l));
  $("#today-status").title = [l.found !== undefined && `${l.found} conversations read in ${l.seconds} s`, l.credits && `${l.credits} AI credits`,
    R.reviewed && `you checked ${R.reviewed}, right ${R.agreed}`].filter(Boolean).join(", ");
  $("#recap-progress").classList.toggle("hidden", !w && job.state !== "needs_token");
  $("#recap-progress span").style.width = (job.total ? Math.round(100 * job.done / job.total) : 3) + "%";
  setText("#recap-update", w ? "Stop" : startOfDay() ? "Start my day" : "Update");
  $("#recap-update").classList.toggle("primary", !w && startOfDay());
  $("#recap").classList.toggle("solo", !R.setup_done);
}
const startOfDay = () => R.setup_done && (!R.updated || !isToday(R.updated * 1000));   // token, Update and the brief in one click
const doing = (job) => (R.ahead.length && job.state === "queued" ? "After: " + R.ahead.join(", ") : R.current || "Starting");
function asOf(last) {
  if (!R.updated) return "Nothing read yet";
  const when = new Date(R.updated * 1000), day = isToday(when) ? "" : when.toLocaleDateString([], { day: "numeric", month: "short" }) + " ";
  return `As of ${day}${clockOf(when)}, ${last.new || 0} new`;
}

// ---------------------------------------------------------------- the rows
function renderToday() {
  const job = R.job || {};
  renderHead();
  if (!R.setup_done) return renderSetup();
  if (job.state === "needs_token" && V.mode !== "connect" && V.asked !== job.id) { V.asked = job.id; V.mode = "connect"; V.connectMin = tokenMin(); }
  connectDone(job);
  if (!R.updated && !running() && job.state !== "needs_token" && V.mode === "brief") { V.sel = "start"; V.mode = "start"; }   // the first look back
  if (R.updated && V.mode === "start") { V.sel = ""; V.mode = "brief"; }
  segments("#today-tabs", TABS.map(([id, name]) => [id, name, shownRows(id).length]), V.tab, "seg");
  const groups = GROUPS[V.tab]().filter((g) => g.rows.length), me = V.tab === "me";
  draw("#today-rows", [problems(job), me ? startRows() + briefRow() + reportRow() + ruleOffer() + checkLine() : "", ...groups.map(groupHtml), me ? suggestions() + KEYS : "",
    groups.length || !R.updated ? "" : `<div class="empty"><b>Nothing here.</b></div>`, V.tab === "chg" && R.ask_feedback ? MISSED : ""].join(""));
  renderBody();
}
const current = (r) => ({ ...r, title: (r.mark ? r.mark + " " : "") + r.title, kind: r.hot ? "hot" : TOP.has(r.id) && r.mark === "◆" ? "why" : "",
  current: V.mode === "item" && V.sel === r.id });
const KEYS = `<p class="keys"><kbd>x</kbd> done · <kbd>s</kbd> star · <kbd>l</kbd> tomorrow · <kbd>e</kbd> edit · <kbd>↑↓</kbd> move</p>`;
function startRows() {   // before the first look back, and the review after it
  const rv = R.review || { tasks: [], old: [] }, n = rv.tasks.length + rv.old.length;
  if (!R.updated) return rowHtml({ id: "start", title: "First look back", sub: "Choose how far, see what it costs", current: V.mode === "start" });
  return n ? rowHtml({ id: "review", title: "Review of the first look", sub: `${rv.tasks.length} tasks, ${rv.old.length} probably done`, tag: "to review", kind: "hot", current: V.mode === "review" }) : "";
}
function ruleOffer() {   // two alike corrections: keep it as a rule?
  if (!R.rule_offer) return "";
  return `<div class="unsure" data-rule="${esc(R.rule_offer)}"><b>Keep this as a rule?</b><span>${esc(R.rule_offer)}</span>
    <div class="row0">${button("Save the rule", "primary", { do: "rule-yes" })}${button("No", "quietbtn", { do: "rule-no" })}</div></div>`;
}
function reportRow() {    // since the last Update: new, changed, closed by themselves, to settle
  const r = R.report || {}, n = (k) => (r[k] || []).length;
  if (!r.at || !(n("new") + n("updated") + n("closed") + n("unsure"))) return "";
  const parts = [n("new") && `+${n("new")} new`, n("updated") && `${n("updated")} changed`, n("closed") && `${n("closed")} closed by themselves`,
    n("unsure") && `${n("unsure")} to settle`].filter(Boolean);
  return rowHtml({ id: "report", title: "Since the last Update", sub: parts.join(" · "), tag: n("unsure") ? "to settle" : "", kind: n("unsure") ? "hot" : "",
    current: V.mode === "report" });
}
function groupHtml(g) {
  const rows = () => g.rows.map(current).map(rowHtml).join("");
  if (!g.folded) return `<h2>${esc(g.name)}</h2>${rows()}`;
  return `<button type="button" class="foldbtn" data-fold="${esc(g.name)}" data-k="fold-${esc(g.name)}" aria-expanded="${!!opened[g.name]}">${esc(g.name)} <i>${g.rows.length}</i></button>${opened[g.name] ? rows() : ""}`;
}
function problems(job) {
  const said = job.state === "error" ? [`The last Update stopped: ${job.error}. Nothing is lost, press Update again.`] : (R.last || {}).problems || [];
  return !running() && said.length ? `<div class="note">${said.map(esc).join("<br>")}</div>` : "";
}
function briefRow() {
  const n = meetingsToday().length, sub = mineFirst().length ? `${shownRows("me").length} for you, ${n === 1 ? "1 meeting" : n + " meetings"} today` : "The day at a glance";
  return rowHtml({ id: "", title: "Morning brief", sub, current: V.mode === "brief" });
}
function checkLine() {   // did I answer in the meantime?
  if (!R.updated || running() || !openOfMine().some((i) => ["mail", "teams"].includes(i.source))) return "";
  const again = (label) => button(label, "inbtn", { do: "check", k: "check" });
  const said = R.checking ? "Looking for your answers..." : R.check_error ? `Looking for your answers did not work: ${esc(R.check_error)} ${again("Try again")}`
    : `Answers seen until ${clockOf((R.checked || R.updated) * 1000)}. ${again("Check now")}`;
  const news = R.unread ? ` ${R.unread} new. ${button("All seen", "inbtn", { do: "seen", k: "seen" })}` : "";
  return `<p class="checkline muted small">${said}${news}</p>`;
}
function suggestions() {
  const one = (s) => `<div class="suggest" data-key="${esc(s.items[0].key)}"><input aria-label="Name of the matter" value="${esc(s.name)}">
    <span class="muted small">${esc(s.items.map((x) => plain(x.title)).join(", "))}</span>
    <div>${button("Create it", "", { do: "new_matter" })}${button("No", "quietbtn", { do: "no_matter" })}</div></div>`;
  return R.suggested.length ? `<h2>A new project?</h2>${R.suggested.map(one).join("")}` : "";
}
const MISSED = `<form class="feedback"><label>What did the Recap miss today?<input name="t" placeholder="One sentence; the next Update learns from it"></label><button>Save</button></form>`;

onRecap("recap", renderToday);

export { find, mineFirst, next, openRows, renderToday, startOfDay };
