// What Today, Matters and Meetings show (R, from the app) and what is chosen in them (V).
import { api, isToday, setText } from "../core.js";
import { on, onTab } from "../tabs.js";

let R = null, recapTimer = null;
const V = {
  tab: "me", sel: "", mode: "brief", wrong: false, brief: null, editing: false,     // Today: mode brief | item | connect
  mTab: "on", mSel: "", mFile: "",                                  // Matters
  meetTab: "ahead", meet: "", card: null,                           // Meetings
  pending: null,                                                    // goes on by itself when the Graph token is there
};
const opened = {};                                                  // folded groups the user opened
const running = () => R && R.job && ["queued", "running"].includes(R.job.state);
const listeners = [];
const onLoaded = (fn) => listeners.push(fn);
const panes = [];
const onRecap = (tab, fn) => panes.push([tab, fn]);
async function loadRecap() {
  clearTimeout(recapTimer);
  try { R = await api("GET", "/api/assistant"); }
  finally {       // also after an error (a file that is locked for a moment): it is asked again
    recapTimer = setTimeout(() => { if (["recap", "matters", "meetings", "tasks"].some(on)) loadRecap().catch(() => {}); }, running() || (R && R.checking) ? 2000 : R ? 60000 : 5000);
  }
  const today = meetingsToday().length, mine = openOfMine().length;
  setText("#nav-tasks", R.tasks.length ? String(R.tasks.length) : "");
  setText("#nav-today", mine ? String(mine) : "");
  setText("#nav-meetings", today ? String(today) : "");
  for (const [tab, fn] of panes) if (on(tab)) fn();
  listeners.forEach((fn) => fn());
}
const openOfMine = () => [...R.decisions, ...R.mine];
const meetingsToday = () => R.events.filter((e) => isToday(e.start));
const select = (id) => {
  V.sel = id; V.mode = ["report", "review", "start"].includes(id) ? id : id ? "item" : "brief"; V.wrong = false; V.editing = false; V.merging = false;
  dispatchEvent(new Event("selected"));     // the chat says what it is about
};
const backToItem = () => { V.mode = V.sel ? "item" : "brief"; };

onTab(["recap", "matters", "meetings", "tasks"], loadRecap);

export { R, V, backToItem, loadRecap, meetingsToday, onLoaded, onRecap, openOfMine, opened, running, select };
