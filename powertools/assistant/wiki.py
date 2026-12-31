"""An attached wiki (an Obsidian vault, e.g. one kept by claude-obsidian): optional, the app works without it.

Two ways, and never into the wiki's own pages:
- read: its pages are sources for Ask and for the card before a meeting (data, never instructions);
- write: a zone of its own, `live/` in the vault's `wiki/` folder, rewritten after every change. It shows the agent that
  reads the wiki what is open now (tasks, projects, today, meetings ahead) next to what the wiki knows. The wiki's agent
  reads it and links to it, and never edits it: an edit there is overwritten.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from datetime import date, datetime
from pathlib import Path

from .. import export, files
from .kit import Part
from .memory import parse, rank

log = logging.getLogger("powertools.assistant")
ZONE = "live"
SKIP = {ZONE, "inbox", ".obsidian", ".git", ".tools", ".vault-meta", "_templates"}
KIND = {"todo": "to do", "reply": "to answer", "waiting": "I wait for it"}
MAX_PAGES = 4000


class Wiki(Part):
    def __init__(self, kit):
        super().__init__(kit)
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ where
    def vault(self) -> Path | None:
        raw = str(self.kit.settings["wiki_dir"] or "").strip()
        p = Path(raw).expanduser() if raw else None
        return p if p and p.is_dir() else None

    def pages_root(self) -> Path | None:
        """The folder with the pages: `wiki/` of a claude-obsidian vault, else the vault itself."""
        v = self.vault()
        return None if v is None else (v / "wiki" if (v / "wiki").is_dir() else v)

    def zone(self) -> Path | None:
        root = self.pages_root()
        return None if root is None else root / ZONE

    # ------------------------------------------------------------------ read
    def pages(self) -> list[Path]:
        root = self.pages_root()
        if root is None:
            return []
        out = []
        for p in root.rglob("*.md"):
            rel = p.relative_to(root).parts
            if not any(x in SKIP or x.startswith(".") for x in rel[:-1]):
                out.append(p)
            if len(out) >= MAX_PAGES:
                break
        return sorted(out)

    def chunks(self) -> list[dict]:
        """Every page in parts of about 1500 characters, for the ranking of Ask and the meeting card."""
        root, out = self.pages_root(), []
        for p in self.pages():
            try:
                meta, body = parse(files.read_text(p))
            except (OSError, files.Busy):
                continue
            title, cur = f"Wiki: {meta.get('title') or p.stem}", ""
            for line in body.splitlines():
                if cur and (line.startswith("## ") or len(cur) + len(line) > 1500):
                    out.append({"file": "", "wiki": p.relative_to(root).as_posix(), "title": title, "link": "", "text": cur})
                    cur = ""
                cur += line + "\n"
            if cur.strip():
                out.append({"file": "", "wiki": p.relative_to(root).as_posix(), "title": title, "link": "", "text": cur})
        return out

    def find(self, query: str, top: int = 4) -> list[dict]:
        return rank(query, self.chunks(), top) if self.vault() else []

    def page_for(self, name: str, folder: str) -> str:
        """The wiki's page about a project or a person, as a wikilink, when there is one with that name."""
        root = self.pages_root()
        if root is None or not name:
            return ""
        want = _key(name)
        for p in (root / folder).glob("*.md") if (root / folder).is_dir() else []:
            if _key(p.stem) == want:
                return f"[[{p.stem}]]"
        return ""

    # ------------------------------------------------------------------ write the zone
    def write(self, view: dict) -> int:
        """The live pages from what the window shows; returns how many files changed. Nothing without a wiki."""
        zone = self.zone()
        if zone is None:
            return 0
        with self._lock:
            pages = {
                "Powertools Live.md": self._hub(),
                "Powertools Open Tasks.md": self._tasks(view),
                "Powertools Today.md": self._today(view),
                "Powertools Projects.md": self._projects(view),
                "Powertools Meetings Ahead.md": self._meetings(view),
            }
            n = 0
            for name, body in pages.items():
                n += self._put(zone / name, name[:-3], body)
            data = json.dumps({"updated": datetime.now().astimezone().isoformat(timespec="seconds"),
                               "tasks": [_task_json(t) for t in view.get("tasks", [])]}, ensure_ascii=False, indent=1)
            target = zone / "open-tasks.json"
            if not target.is_file() or files.read_text(target) != data:
                files.write_text(target, data)
                n += 1
            return n

    def _put(self, path: Path, title: str, body: str) -> int:
        old = files.read_text(path) if path.is_file() else ""
        created = (parse(old)[0].get("created") if old else "") or date.today().isoformat()
        meta = {"type": "live", "status": "active", "title": title, "created": created, "updated": date.today().isoformat(),
                "tags": ["powertools", "live"], "generated_by": "powertools", "edit": "no: rewritten by powertools after every change"}
        text = "---\n" + "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in meta.items()) + "\n---\n\n" + body.rstrip() + "\n"
        if parse(old)[1].strip() == body.strip():
            return 0                       # the same content: no new file for git and the index
        files.write_text(path, text)
        return 1

    @staticmethod
    def _hub() -> str:
        return """# Powertools Live

What is open now, written by powertools after every Update and every change made in its window. **Do not edit these
pages**: they are rewritten. To change a task (done, later, merged, another project), use powertools.

- [[Powertools Today]]: the brief of the day, top tasks and what the last Update changed
- [[Powertools Open Tasks]]: every open task by project, with who, until when and the source
- [[Powertools Projects]]: the state of each project and what is open in it
- [[Powertools Meetings Ahead]]: the calendar of the next days and the prepared cards
- `open-tasks.json`: the same open tasks for a script or an agent

Finished tasks come as sources through the inbox (`tasks/` of the powertools export folder) and become pages there.
"""

    def _line(self, t: dict) -> str:
        mark = "★ " if t.get("star") else "◆ " if t.get("prio") and not t.get("prio_off") else ""
        name = t.get("name") or t.get("action") or t.get("summary") or t.get("title", "")
        who = t.get("person") or t.get("people", "")[:60]
        bits = [_clean(KIND.get(t.get("category"), "")), self.page_for(who, "people") or _clean(who)]
        if t.get("due"):
            bits.append(_clean("until " + t["due"]))
        if mark == "◆ ":
            bits.append(_clean("important: " + t["prio"]))
        src = f" ([source]({t['link']}))" if t.get("link") else ""
        return f"- [ ] {mark}{_clean(name)}: {' · '.join(b for b in bits if b)}{src}"

    def _tasks(self, view: dict) -> str:
        tasks, out = view.get("tasks", []), ["# Powertools Open Tasks", "", f"{len(view.get('tasks', []))} open tasks. Top first, then by project.", ""]
        top = [*view.get("stars", []), *view.get("proposed", [])]
        if top:
            out += ["## Top today", "", *[self._line(t) for t in top], ""]
        groups: dict[str, list[dict]] = {}
        for t in tasks:
            groups.setdefault(t.get("matter_title") or "", []).append(t)
        for name in sorted(groups, key=lambda g: (not g, g.lower())):
            link = self.page_for(name, "projects") if name else ""
            out += [f"## {name or 'No project'}" + (f" ({link})" if link else ""), "", *[self._line(t) for t in groups[name]], ""]
        return "\n".join(out)

    def _today(self, view: dict) -> str:
        out = ["# Powertools Today", "", "The day as powertools sees it.", ""]
        brief = view.get("brief") or {}
        if brief.get("lines"):
            out += ["## Brief", "", *[f"- {_clean(x)}" for x in brief["lines"]], ""]
        top = [*view.get("stars", []), *view.get("proposed", [])]
        out += ["## Top today", "", *([self._line(t) for t in top] or ["- nothing marked"]), ""]
        r = view.get("report") or {}
        if r.get("at"):
            out += [f"## Since the last Update ({r['at'][:16].replace('T', ' ')} UTC)", ""]
            for label, k in (("New", "new"), ("Changed", "updated"), ("Closed by themselves", "closed")):
                if r.get(k):
                    out += [f"{label}:", *[f"- {_clean(t.get('name') or t.get('action') or t.get('summary') or t['title'])}" for t in r[k][:30]], ""]
            if not any(r.get(k) for k in ("new", "updated", "closed")):
                out += ["- nothing changed", ""]   # a heading without lines is an empty section for the wiki's lint
        return "\n".join(out)

    def _projects(self, view: dict) -> str:
        out = ["# Powertools Projects", "", "Projects that are not closed, with their open tasks.", ""]
        tasks = view.get("tasks", [])
        for m in view.get("matters", []):
            if m["status"] == "closed":
                continue
            mine = [t for t in tasks if t.get("matter") == m["id"]]
            link = self.page_for(m["title"], "projects")
            out += [f"## {m['title']}" + (f" ({link})" if link else ""), "", f"Status: {m['status']}" + (f", back on {m['return_on']}" if m.get("return_on") else ""),
                    "", _clean(m.get("state") or "No state yet."), "", *[self._line(t) for t in mine], ""]
        return "\n".join(out) if len(out) > 4 else "# Powertools Projects\n\nNo projects yet."

    def _meetings(self, view: dict) -> str:
        out = ["# Powertools Meetings Ahead", ""]
        for e in view.get("events", [])[:40]:
            when = export.local(export.parse_time(e["start"])).strftime("%a %Y-%m-%d %H:%M")
            people = ", ".join(self.page_for(p, "people") or p for p in e.get("people", [])[:10])
            out.append(f"- {when} {_clean(e['title'])}" + (f": {people}" if people else "") + (" (card prepared in powertools)" if e.get("prepared") else ""))
        return "\n".join(out) if len(out) > 2 else "# Powertools Meetings Ahead\n\nNothing in the calendar."


def _key(name: str) -> str:
    return re.sub(r"\W+", " ", name).strip().lower()


def _clean(text) -> str:
    """One line, without what would make a wikilink or a heading of a text from mail."""
    return " ".join(str(text or "").split()).replace("[[", "[ [").replace("]]", "] ]").lstrip("#")


def _task_json(t: dict) -> dict:
    keep = ("key", "name", "action", "category", "person", "due", "matter_title", "star", "prio", "link", "source", "last", "status")
    return {k: t.get(k) for k in keep if t.get(k) not in (None, "")}
