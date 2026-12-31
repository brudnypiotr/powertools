"""The memory: Markdown files the user can read and edit in any editor (Documents\\powertools\\memory by default).

profile.md  style.md  matters/<slug>.md  people/<slug>.md  meetings/  days/  weeks/  drafts/

Files are read from disk every time, so an edit made outside is never lost. Lines marked "(you)" are the user's: no
automatic update removes them. Every write keeps the version before it in .history, so it can be undone.
"""

from __future__ import annotations

import itertools
import json
import logging
import re
import shutil
import threading
import time
from datetime import date, datetime
from pathlib import Path

from .. import export, files

log = logging.getLogger("powertools.memory")
STATUSES = ["active", "waiting", "parked", "closed"]
YOU = "(you)"
SECTIONS = ["State", "Open", "Decisions", "Timeline", "Notes"]
HEAD = re.compile(r"\A---\n(.*?)\n---\n", re.S)
WORD = re.compile(r"\w{3,}", re.U)
KEEP_HISTORY = 400
DATED = re.compile(r"\d{4}-\d\d-\d\d · ")
_serial = itertools.count(1)


def parse(text: str) -> tuple[dict, str]:
    """(frontmatter, body); values are JSON, anything else stays text."""
    text = text.replace("\r\n", "\n")
    m = HEAD.match(text)
    meta: dict = {}
    if m:
        for line in m.group(1).splitlines():
            k, sep, v = line.partition(":")
            if sep:
                try:
                    meta[k.strip()] = json.loads(v.strip())
                except ValueError:
                    meta[k.strip()] = v.strip()
        text = text[m.end():]
    return meta, text


def render(meta: dict, body: str) -> str:
    return "---\n" + "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in meta.items()) + "\n---\n" + body


def section(body: str, name: str) -> list[str]:
    m = re.search(rf"^## {re.escape(name)}\n(.*?)(?=^## |\Z)", body, re.S | re.M)
    return [ln for ln in m.group(1).splitlines() if ln.strip()] if m else []


def with_section(body: str, name: str, lines: list[str]) -> str:
    block = f"## {name}\n\n" + "\n".join(lines) + ("\n\n" if lines else "\n")
    rx = re.compile(rf"^## {re.escape(name)}\n.*?(?=^## |\Z)", re.S | re.M)
    return rx.sub(lambda _: block, body, count=1) if rx.search(body) else body.rstrip() + "\n\n" + block


def one(text: str) -> str:
    return " ".join(text.split())


def bare(line: str) -> str:
    return line.strip().removeprefix("- ").strip()


def edited(text: str, old: str, new: str) -> str | None:
    """The text with the line `old` replaced by `new` ("" removes it); a new line goes to Notes. None: nothing to do."""
    rows = text.splitlines()
    # the timeline is history with sources: a correction of it is a new line, never a rewrite
    at = [n for n, ln in enumerate(rows) if old and bare(ln) == bare(old) and not DATED.match(bare(ln))]
    if len(at) > 1:
        raise ValueError("that line is there more than once")
    if at:
        bullet = "- " if rows[at[0]].lstrip().startswith("- ") and not new.startswith("- ") else ""
        rows[at[0]:at[0] + 1] = [bullet + new] if new else []
        return "\n".join(rows) + "\n"
    if not new:
        if old:
            raise ValueError("that line is not in the file")
        return None
    meta, body = parse(text)
    body = with_section(body, "Notes", [*section(body, "Notes"), new if new.startswith("- ") else "- " + new])
    return render(meta, body) if meta else body.lstrip()


class Memory:
    def __init__(self, root, history: Path | None = None):
        self._root = root                  # a function: the folder can change in Settings
        self._history = history            # outside the memory folder, so OneDrive does not sync hundreds of small files
        self.lock = threading.RLock()
        self._known: dict[Path, str] = {}

    @property
    def root(self) -> Path:
        d = Path(self._root() if callable(self._root) else self._root)
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def history(self) -> Path:
        old, new = self.root / ".history", self._history or self.root / ".history"
        new.mkdir(parents=True, exist_ok=True)
        if old != new and old.is_dir():    # of a version before 0.20
            for f in old.glob("*.json"):
                shutil.move(str(f), new / f.name)
            shutil.rmtree(old, ignore_errors=True)
        return new

    # ------------------------------------------------------------------ files
    def path(self, name: str) -> Path:
        """A Markdown file inside the memory folder, nothing else."""
        p = (self.root / name).resolve()
        if p.suffix != ".md" or self.root.resolve() not in p.parents or any(x.startswith(".") for x in p.relative_to(self.root.resolve()).parts):
            raise ValueError(f"not a memory file: {name}")
        return p

    def read(self, name: str) -> str:
        """Empty when there is no such file; files.Busy when it cannot be read now (never an empty text by mistake)."""
        return files.read_text(self.path(name))

    def listed(self, folder: str) -> list[tuple[Path, str]]:
        """Every file of a folder with its text; one that is locked right now as it was read last."""
        out = []
        for p in sorted((self.root / folder).glob("*.md")):
            try:
                self._known[p] = files.read_text(p)
            except files.Busy as e:
                log.warning("%s", e)
            if p in self._known:
                out.append((p, self._known[p]))
        return out

    def write(self, name: str, text: str, why: str = "") -> dict | None:
        """Atomic write with history; None when nothing changed."""
        with self.lock:
            before = self.read(name)
            if before == text:
                return None
            entry = {"file": Path(name).as_posix(), "before": before, "after": text, "why": why, "existed": self.path(name).exists()}
            files.write_text(self.path(name), text)
            return self._remember(entry)

    def remove(self, name: str) -> dict:
        """Deletes a file; undo() brings it back."""
        with self.lock:
            p = self.path(name)
            if not p.is_file():
                raise KeyError(name)
            entry = {"file": Path(name).as_posix(), "before": self.read(name), "after": "", "why": "deleted", "existed": True, "removed": True}
            p.unlink()
            return self._remember(entry)

    def _remember(self, entry: dict) -> dict:
        entry = {"id": f"{time.time_ns()}{next(_serial):06d}", **entry}
        (self.history / f"{entry['id']}.json").write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
        for old in sorted(self.history.glob("*.json"))[:-KEEP_HISTORY]:
            old.unlink(missing_ok=True)
        return entry

    def undo(self, entry_id: str) -> str:
        if not re.fullmatch(r"\d+", entry_id):
            raise KeyError(entry_id)
        with self.lock:
            f = self.history / f"{entry_id}.json"
            if not f.exists():
                raise KeyError(entry_id)
            e = json.loads(f.read_text(encoding="utf-8"))
            if e.get("removed") and self.path(e["file"]).exists():
                raise ValueError(f"{e['file']} is there again")
            if self.read(e["file"]) != e["after"]:
                raise ValueError(f"{e['file']} changed since then: undo would lose that change")
            if e["existed"]:
                self.write(e["file"], e["before"], "undo")
            else:
                self.path(e["file"]).unlink()
            return e["file"]

    def files(self) -> list[str]:
        return sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*.md")
                      if not any(x.startswith(".") for x in p.relative_to(self.root).parts))

    def edit(self, changes: list[dict], why: str) -> list[dict]:
        """Line edits the user asked for: each changed line is marked (you). Edits that do not fit are skipped with a reason."""
        done = []
        for c in changes[:10]:
            name, old, new = str(c.get("file", "")).strip(), str(c.get("old", "")).strip(), " ".join(str(c.get("new", "")).split())
            new = f"{new} {YOU}" if new and YOU not in new else new
            result = {"id": "", "file": name, "old": old, "new": new, "error": ""}
            try:
                with self.lock:
                    out = edited(self.read(name), old, new)
                    entry = self.write(name, out, why) if out is not None else None
            except ValueError as e:
                done.append({**result, "error": str(e)})
                continue
            if entry:
                done.append({**result, "id": entry["id"]})
        return done

    def line(self, name: str, old: str, new: str) -> dict:
        """One line changed ("" deletes it) by the user: any line, also of the timeline; what is changed is marked (you)."""
        with self.lock:
            rows, new = self.read(name).splitlines(), one(new)
            at = [n for n, ln in enumerate(rows) if bare(ln) == bare(old)]
            if not bare(old) or not at:
                raise ValueError("that line is not in the file any more: open it again")
            bullet = "- " if rows[at[0]].lstrip().startswith("- ") and new and not new.startswith("- ") else ""
            rows[at[0]:at[0] + 1] = [f"{bullet}{new}" + ("" if YOU in new or new.startswith("#") else f" {YOU}")] if new else []
            entry = self.write(name, "\n".join(rows) + "\n", "edited in the window")
            return entry or {"id": "", "file": name}

    def rename_matter(self, mid: str, title: str) -> None:
        title = one(title)[:80]
        if not title:
            raise ValueError("a project needs a name")
        with self.lock:
            meta, body = self.matter(mid)
            body = re.sub(r"^# .*$", lambda _: "# " + title, body, count=1, flags=re.M)
            self.write(f"matters/{mid}.md", render({**meta, "title": title}, body), "renamed")

    def forget(self, item: dict) -> None:
        """Takes a conversation out of its matter (a new exclusion): its line in the timeline and its key."""
        with self.lock:
            meta, body = self.matter(item["matter"])
            mark = f"]({item['link']})" if item.get("link") else f"(source: {item['title']})"
            meta["keys"] = [k for k in meta.get("keys") or [] if k != item["key"]]
            body = with_section(body, "Timeline", [ln for ln in section(body, "Timeline") if mark not in ln])
            files.write_text(self.path(f"matters/{item['matter']}.md"), render(meta, body))      # no copy in the history
            self.purge_history(lambda e: mark in e["before"] or mark in e["after"])

    def purge_history(self, hit) -> None:
        for p in self.history.glob("*.json"):
            try:
                if hit(json.loads(files.read_text(p))):
                    p.unlink(missing_ok=True)
            except (ValueError, KeyError):
                continue

    # ------------------------------------------------------------------ matters
    def matters(self, every: bool = False) -> list[dict]:
        out = []
        for p, text in self.listed("matters"):
            meta, body = parse(text)
            st = meta.get("status") if meta.get("status") in STATUSES else "active"
            if st == "parked" and meta.get("return_on") and str(meta["return_on"]) <= date.today().isoformat():
                st = "active"   # parked until a date that has come
            if every or st in ("active", "waiting"):
                tl = section(body, "Timeline")
                out.append({"id": p.stem, "title": str(meta.get("title") or p.stem), "status": st, "updated": str(meta.get("updated", "")),
                            "return_on": str(meta.get("return_on") or ""), "reason": str(meta.get("reason") or ""),
                            "keys": [str(k) for k in meta.get("keys") or []], "entries": len(tl),
                            "state": " ".join(section(body, "State"))[:400]})
        return out

    def matter(self, mid: str) -> tuple[dict, str]:
        """(frontmatter, body). Any file name in matters/ is an id: files are made by hand and by OneDrive too."""
        if not mid or Path(mid).name != mid or "\\" in mid or not (self.root / "matters" / f"{mid}.md").is_file():
            raise KeyError(mid)
        return parse(self.read(f"matters/{mid}.md"))

    def create_matter(self, title: str, keys: list[str] = ()) -> str:
        title = " ".join(title.split())[:80]
        if not title:
            raise ValueError("a project needs a name")
        with self.lock:
            mid = base = export.slug(title, 50)
            n = 2
            while (self.root / "matters" / f"{mid}.md").exists():
                mid, n = f"{base}-{n}", n + 1
            today = date.today().isoformat()
            body = f"# {title}\n\n" + "".join(f"## {s}\n\n" for s in SECTIONS)
            self.write(f"matters/{mid}.md", render({"title": title, "status": "active", "keys": list(dict.fromkeys(keys)),
                                                    "created": today, "updated": today}, body), "new matter")
        return mid

    def set_status(self, mid: str, status: str, reason: str = "", return_on: str = "") -> None:
        if status not in STATUSES:
            raise ValueError(f"status must be one of {', '.join(STATUSES)}")
        if return_on:
            datetime.strptime(return_on, "%Y-%m-%d")
        with self.lock:
            meta, body = self.matter(mid)
            meta.update(status=status, reason=reason.strip(), return_on=return_on, updated=date.today().isoformat())
            self.write(f"matters/{mid}.md", render(meta, body), f"status: {status}")

    def add_entry(self, mid: str, item: dict) -> None:
        """One line in the timeline with a link to the source; the conversation belongs to the matter from now on."""
        with self.lock:
            meta, body = self.matter(mid)
            day = export.local(export.parse_time(item["last"])).strftime("%Y-%m-%d") if item.get("last") else date.today().isoformat()
            src = {"mail": "Mail", "teams": "Teams", "jira": "Jira", "meeting": "Meeting"}.get(item["source"], item["source"])
            what = item.get("parent") and item.get("action") or item.get("summary") or item["title"]
            link = f" ([source]({item['link']}))" if item.get("link") else f" (source: {item['title']})"
            line = f"- {day} · {src} · {what}{link}"
            tl = section(body, "Timeline")
            if line not in tl:
                body = with_section(body, "Timeline", tl + [line])
            meta["keys"] = list(dict.fromkeys([*(meta.get("keys") or []), item["key"]]))
            meta["updated"] = max(str(meta.get("updated", "")), day)
            self.write(f"matters/{mid}.md", render(meta, body), "update")

    def set_lines(self, mid: str, name: str, lines: list[str], why: str) -> None:
        """Replace a section; the user's own lines stay, on top."""
        with self.lock:
            meta, body = self.matter(mid)
            own = [ln for ln in section(body, name) if YOU in ln]
            self.write(f"matters/{mid}.md", render(meta, with_section(body, name, own + [ln for ln in lines if ln not in own])), why)

    def merge_matters(self, src: str, dst: str) -> dict:
        """`src` goes into `dst`: its timeline, decisions, notes and keys; its file is deleted (the entry's undo brings it back)."""
        if src == dst:
            raise ValueError("pick another project")
        with self.lock:
            smeta, sbody = self.matter(src)
            dmeta, dbody = self.matter(dst)
            for name in ("Decisions", "Timeline", "Notes"):
                have = section(dbody, name)
                dbody = with_section(dbody, name, have + [ln for ln in section(sbody, name) if ln not in have])
            dmeta["keys"] = list(dict.fromkeys([*(dmeta.get("keys") or []), *(smeta.get("keys") or [])]))
            dmeta["updated"] = max(str(dmeta.get("updated", "")), str(smeta.get("updated", "")))
            self.write(f"matters/{dst}.md", render(dmeta, dbody), f"merged with {smeta.get('title', src)}")
            return self.remove(f"matters/{src}.md")

    def forget_key(self, mid: str, key: str) -> None:
        with self.lock:
            meta, body = self.matter(mid)
            meta["keys"] = [k for k in meta.get("keys") or [] if k != key]
            self.write(f"matters/{mid}.md", render(meta, body), "moved to another matter")

    # ------------------------------------------------------------------ search
    def chunks(self, only: tuple[str, ...] = ("",)) -> list[dict]:
        """Every file (whose name starts with one of `only`) in parts of about 1500 characters, cut at headings and lines."""
        out = []
        for name in (n for n in self.files() if n.startswith(only)):
            try:
                meta, body = parse(self.read(name))
            except files.Busy as e:
                log.warning("%s", e)
                continue
            title, cur = str(meta.get("title") or name), ""
            for line in body.splitlines():
                if cur and (line.startswith("## ") or len(cur) + len(line) > 1500):
                    out.append({"file": name, "title": title, "text": cur})
                    cur = ""
                cur += line + "\n"
            if cur.strip():
                out.append({"file": name, "title": title, "text": cur})
        return [c for c in out if c["text"].strip()]


def rank(query: str, chunks: list[dict], top: int = 12) -> list[dict]:
    """BM25 over the chunks, title words counted twice; nothing but the standard library."""
    import math

    words = [w.lower() for w in WORD.findall(query)]
    docs = [[w.lower() for w in WORD.findall(f"{c['title']} {c['title']} {c['text']}")] for c in chunks]
    if not words or not docs:
        return []
    avg = sum(map(len, docs)) / len(docs) or 1
    df = {w: sum(any(x.startswith(w) for x in set(d)) for d in docs) for w in set(words)}
    scored = []
    for c, d in zip(chunks, docs):
        score = 0.0
        for w in set(words):
            tf = sum(x.startswith(w) for x in d)
            if tf:
                idf = math.log(1 + (len(docs) - df[w] + 0.5) / (df[w] + 0.5))
                score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * len(d) / avg))
        if score > 0:
            scored.append((score, c))
    return [c for _, c in sorted(scored, key=lambda x: -x[0])[:top]]
