"""Ask: answers from the memory and the items, with sources; what the user says is different goes into the memory."""

from __future__ import annotations

import re
import secrets

from .. import clock, export
from ..llm import LLMError
from . import skills
from .kit import Part
from .memory import parse, rank
from .text import LABELS, cut, said, tells

SAID_IN = ("profile.md", "style.md", "matters/", "people/")   # memory worth quoting; briefs and cards only repeat it
KEEP = 50                    # turns
MAX_TASKS = 60               # open tasks the chat can act on, by id
DOS = ("done", "star", "snooze", "merge", "project", "add", "rename")


class Ask(Part):
    def _sources(self, question: str) -> list[dict]:
        chunks = self.kit.memory.chunks(SAID_IN)
        if self.kit.wiki is not None and self.kit.wiki.vault() is not None:
            chunks += self.kit.wiki.chunks()              # the attached wiki: data like the rest
        chunks += [self._conversation(i, 1800) for i in self.state.all() if not i.get("parent") and not i.get("deleted")]
        for e in self.state.data["events"]:
            chunks.append({"file": "", "title": f"Calendar: {e['title']}", "link": e["link"],
                           "text": f"{export.local(export.parse_time(e['start'])):%A %Y-%m-%d %H:%M} with {', '.join(e['people'][:12])}"})
        past = " ".join(t["question"] for t in self.talk()[-2:])
        return rank(f"{question} {question} {past}", chunks, 10)

    @staticmethod
    def _conversation(i: dict, room: int) -> dict:
        return {"file": "", "title": f"{LABELS.get(i['source'], i['source'])}: {i['title']}", "link": i["link"], "room": room,
                "text": f"{i['last'][:10]} {i['people']}\n{i.get('summary', '')}\n{cut(i['text'], max(700, room))}"}

    def talk(self) -> list[dict]:
        return self.state.data["talk"]

    def applied(self, turn_id: str, n: int) -> None:
        """A proposed change was applied by the user's click: it is not offered again."""
        with self.state.lock:
            for t in self.talk():
                if t["id"] == turn_id and 0 <= n < len(t.get("actions") or []):
                    t["actions"][n]["applied"] = True
            self.state.save()

    def forget(self, turn_id: str = "") -> None:
        """One turn of the chat, or (without an id) all of it. What it changed in the memory stays."""
        with self.state.lock:
            self.state.data["talk"] = [t for t in self.talk() if turn_id and t["id"] != turn_id]
            self.state.save()

    def ask(self, question: str, about: str = "") -> dict:
        """`about`: the item the user is looking at."""
        question, item = question.strip(), self.state.data["items"].get(about)
        if not question:
            raise ValueError("ask something")
        turn = {"id": secrets.token_hex(6), "question": question, "about": item["title"] if item else "", "answer": "", "at": clock.now(),
                "sources": [], "edits": [], "actions": []}
        try:
            if tells(question):
                turn["edits"] = self._remember(question)
            if turn["edits"] and "?" not in question:
                turn["answer"] = "Noted." if any(e["state"] == "applied" for e in turn["edits"]) else "Should I change this?"
            else:
                self._answer(question, turn, item)
        except LLMError as e:
            raise ValueError(str(e)) from e
        with self.state.lock:
            self.state.data["talk"] = [*self.talk(), turn][-KEEP:]
            self.state.save()
        return turn

    def _answer(self, question: str, turn: dict, item: dict | None) -> None:
        found = self._sources(question)
        looking = ""
        if item:
            looking = f"\n\n{self.state.me} is looking at: {item.get('action') or item.get('summary') or item['title']} ({item['title']}, source S1)"
            found = [self._conversation(item, 6000), *(c for c in found if c["title"] != self._conversation(item, 0)["title"])]
        parts = [f"[S{n}] {c['title']}\n{c['text'][:c.get('room', 1800)]}" for n, c in enumerate(found, 1)]
        past = "\n".join(f"Earlier question: {t['question']}\nEarlier answer: {t['answer'][:500]}" for t in self.talk()[-4:])
        tasks = self._tasks(item)
        listed = "\n".join(f"T{n}: {t.get('name') or t.get('action') or t.get('summary') or t['title']} [{t['category']}, {t.get('person') or t['people'][:40]}"
                           f"{', project ' + t['matter'] if t.get('matter') else ''}]" for n, t in enumerate(tasks, 1))
        user = (f"{self.kit.overview()}\n\nOpen tasks (ids for actions):\n{listed or '- none'}\n\nSources:\n" + "\n\n".join(parts) + (f"\n\n{past}" if past else "")
                + looking + f"\n\nQuestion: {question[:2000]}")
        a = skills.ASK.run(self.kit.llm, user, me=self.state.me, profile=self.kit.profile())
        turn["actions"] = self._actions(a.get("actions"), tasks)
        used = [int(m) for s in a["sources"] for m in re.findall(r"\d+", str(s)) if 0 < int(m) <= len(found)]
        turn["answer"] = re.sub(r"\s*\[S\d+(?:,\s*S\d+)*\]", "", str(a["answer"])).strip()
        seen = set()
        for c in (found[n - 1] for n in dict.fromkeys(used)):
            if (c["title"], c["file"]) not in seen:
                seen.add((c["title"], c["file"]))
                turn["sources"].append({"title": c["title"], "file": c["file"], "link": c.get("link", "")})

    def _tasks(self, item: dict | None) -> list[dict]:
        tasks = self.state.open()[:MAX_TASKS]
        if item and item["key"] not in {t["key"] for t in tasks} and item["status"] in ("open", "snoozed"):
            tasks = [item, *tasks[:MAX_TASKS - 1]]
        return tasks

    def _actions(self, rows, tasks: list[dict]) -> list[dict]:
        """What the model proposes to change in the tasks: only proposals, each applied by a click; ids it made up are dropped."""
        by_id = {f"T{n}": t for n, t in enumerate(tasks, 1)}
        names = {m["title"].lower(): m["id"] for m in self.kit.memory.matters()}
        out = []
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict) or r.get("do") not in DOS:
                continue
            do, value, t = r["do"], " ".join(str(r.get("value") or "").split())[:200], by_id.get(str(r.get("task", "")).strip())
            if (do != "add" and not t) or (do == "merge" and value not in by_id) or (do in ("add", "rename") and not value):
                continue
            if do == "project" and value.lower() not in names:
                continue
            row = {"do": do, "key": t["key"] if t else "", "title": (t.get("name") or t.get("action") or t["title"]) if t else "", "value": value}
            if do == "merge":
                row.update(value=by_id[value]["key"], into=by_id[value].get("name") or by_id[value].get("action") or by_id[value]["title"])
            if do == "project":
                row.update(value=names[value.lower()], project=value)
            out.append(row)
        return out[:10]

    def _remember(self, text: str) -> list[dict]:
        names = [c["file"] for c in rank(f"{text} {' '.join(t['question'] for t in self.talk()[-1:])}", self.kit.memory.chunks(SAID_IN), 8)]
        files = list(dict.fromkeys([*names, "profile.md"]))[:5]
        user = "\n\n".join(f"File {f}:\n{parse(self.kit.memory.read(f))[1][:2500] or '(empty)'}" for f in files) + f"\n\n{self.state.me} said: {text[:1500]}"
        a = skills.REMEMBER.run(self.kit.llm, user, me=self.state.me)
        return self._edits([e for e in a["edits"] if isinstance(e, dict)], text)

    def _edits(self, edits: list[dict], question: str) -> list[dict]:
        """What the user said goes into the files at once (with Undo). An edit whose words do not come from the user
        (a guess, or a mail that tries to change the notes) is only proposed."""
        out = []
        for e in edits[:10]:
            if said(str(e.get("new", "")), str(e.get("old", "")), question):
                out += [{**d, "state": "error" if d["error"] else "applied"} for d in self.kit.memory.edit([e], f"you said: {question[:200]}")]
            else:
                out.append({**{k: str(e.get(k, "")) for k in ("file", "old", "new")}, "id": "", "error": "", "state": "proposed"})
        return out
