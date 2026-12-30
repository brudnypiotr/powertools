"""Tasks as the user owns them: made by hand, merged, split, starred, with a history of who changed what.

A task is an item of the state. A conversation feeds a task through its `sources` (keys of conversations); a task made by
hand has none. Merging moves the sources of the other tasks to one and marks them "merged" (Undo splits them again), so the
next Update finds the conversation under the task it was merged into.
"""

from __future__ import annotations

import secrets

from .. import clock
from .kit import Part
from .state import OPEN, cat, conversation

KEEP_HISTORY = 40
KINDS = OPEN                 # todo, reply, waiting


def sources_of(i: dict) -> list[str]:
    """The conversations that feed a task (an item of 0.20 has only its own)."""
    if "sources" in i:
        return list(i["sources"])
    return [] if i.get("source") == "manual" else [conversation(i)]


def record(i: dict, by: str, what: str) -> None:
    """One line of the task's history: who (you, model, update) did what."""
    i["history"] = [*(i.get("history") or []), {"at": clock.now(), "by": by, "what": what[:200]}][-KEEP_HISTORY:]


class Tasks(Part):
    def create(self, name: str, kind: str = "todo", due: str = "", person: str = "", matter: str = "") -> dict:
        name = " ".join(name.split())[:200]
        if not name:
            raise ValueError("say what there is to do")
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {', '.join(KINDS)}")
        key, now = "task:" + secrets.token_hex(6), clock.now()
        i = {"key": key, "source": "manual", "sources": [], "title": name, "name": name, "action": name, "summary": "", "text": "",
             "people": person.strip()[:80], "who": [person.strip()] if person.strip() else [], "person": person.strip()[:80],
             "due": due.strip()[:60], "quote": "", "decision": False, "category": kind, "user_category": kind, "status": "open",
             "first_seen": now, "seen": now, "last": now, "link": "", "msg_id": "", "count": 0, "last_from_me": True,
             "automated": False, "keys": [], "commitments": [], "by": "you", "edited": True, "matter": matter}
        record(i, "you", "made by hand")
        with self.state.lock:
            self.state.data["items"][key] = i
            self.state.save()
        if matter:
            self.kit.memory.add_entry(matter, i)
        return i

    def merge(self, keys: list[str], into: str) -> dict:
        """The other tasks go into `into`: their sources, notes and history. Returns {into, merged} for Undo."""
        keys = [k for k in dict.fromkeys(keys) if k != into]
        if not keys:
            raise ValueError("pick at least two tasks")
        with self.state.lock:
            target, others = self.state.item(into), [self.state.item(k) for k in keys]
            if target["status"] == "merged" or any(x["status"] == "merged" for x in others):
                raise ValueError("a task that was merged already cannot be merged again")
            target["sources"] = list(dict.fromkeys(sources_of(target) + [s for x in others for s in sources_of(x)]))
            notes = [n for x in others for n in x.get("notes") or []]
            if notes:
                target["notes"] = [*(target.get("notes") or []), *notes]
            if not target.get("due"):
                target["due"] = next((x["due"] for x in others if x.get("due")), "")
            target["star"] = target.get("star") or any(x.get("star") for x in others)
            for x in others:
                x.update(status="merged", merged_into=into, done_at=clock.now(), merged_cat=cat(x))
                record(x, "you", f"merged into: {self._name(target)}")
                record(target, "you", f"merged with: {self._name(x)}")
            self.state.save()
        return {"into": into, "merged": keys}

    def split(self, into: str, key: str) -> None:
        """A merged task back on its own, with its sources (the Undo of a merge)."""
        with self.state.lock:
            target, x = self.state.item(into), self.state.item(key)
            if x.get("merged_into") != into:
                raise ValueError("that task was not merged into this one")
            own = sources_of(x)
            target["sources"] = [s for s in sources_of(target) if s not in own or s == conversation(target)]
            x.update(status="open")
            if cat(x) not in OPEN and x.get("merged_cat") in OPEN:
                x.pop("user_category", None)
                x["category"] = x["merged_cat"]
            for k in ("merged_into", "done_at", "merged_cat"):
                x.pop(k, None)
            record(x, "you", f"split from: {self._name(target)}")
            record(target, "you", f"split: {self._name(x)}")
            self.state.save()

    def merged(self, into: str) -> list[dict]:
        return [i for i in self.state.all() if i.get("merged_into") == into]

    def merge_projects(self, src: str, dst: str) -> dict:
        """Every task of `src` moves to `dst`, and so does its file's content."""
        entry = self.kit.memory.merge_matters(src, dst)
        with self.state.lock:
            for i in self.state.all():
                if i.get("matter") == src:
                    i.update(matter=dst, matter_by="you")
                    record(i, "you", "project merged")
            self.state.save()
        return entry

    def note(self, key: str, text: str) -> None:
        text = " ".join(text.split())[:500]
        if not text:
            raise ValueError("the note is empty")
        with self.state.lock:
            i = self.state.item(key)
            i["notes"] = [*(i.get("notes") or []), {"at": clock.now(), "text": text}]
            record(i, "you", "note")
            self.state.save()

    def same_as(self, i: dict) -> dict | None:
        """An open task that looks like the same thing (same person, alike words): asked about, never merged by itself."""
        from .text import alike
        if not i.get("action"):
            return None
        mine = set(sources_of(i))
        for x in self.state.open():
            if x["key"] in (i.get("same_no") or []) or i["key"] in (x.get("same_no") or []):
                continue
            if x["key"] == i["key"] or set(sources_of(x)) & mine or x.get("parent") == i["key"] or i.get("parent") == x["key"]:
                continue
            person = (x.get("person") or "").lower()
            if person and person == (i.get("person") or "").lower() and alike(x.get("action", ""), i["action"]) and cat(x) == cat(i):
                return x
        return None

    @staticmethod
    def _name(i: dict) -> str:
        return i.get("name") or i.get("action") or i.get("summary") or i.get("title", "")
