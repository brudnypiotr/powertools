"""What the user does with an item, a promise and in the first-start questions."""

from __future__ import annotations

import json
import re
from datetime import date, datetime

from .. import clock
from . import skills
from .filing import Filing
from .kit import MISSED, RULES, Kit, Part
from .state import cat, conversation
from .tasks import record
from .text import one_line

EDITABLE = {"name": 200, "action": 200, "due": 60, "person": 80}
UNDO_FIELDS = ("status", "until", "done_at", "done_by", "user_category", "reviewed", "deleted", "edited", "star", "prio_off", "same_no", "history", *EDITABLE)


class Actions(Part):
    """act() runs the method _<action>; the ones in UNDOABLE can be taken back once."""

    UNDOABLE = ("done", "not_mine", "mute", "snooze", "category", "edit", "delete", "star", "prio_off", "not_same")
    OTHERS = ("undo", "reopen", "right", "matter", "new_matter", "no_matter")

    def __init__(self, kit: Kit, filing: Filing):
        super().__init__(kit)
        self.filing = filing
        self._last: dict = {}        # the last change of an item, for the Undo in the window

    def act(self, key: str, action: str, value: str = "") -> None:
        if action not in self.UNDOABLE + self.OTHERS:
            raise ValueError(f"unknown action: {action}")
        with self.state.lock:
            i, d = self.state.item(key), self.state.data
            before = {"key": key, "item": {k: i[k] for k in UNDO_FIELDS if k in i}, "muted": list(d["muted"]), "corrections": list(d["corrections"])}
            getattr(self, f"_{action}")(i, value)
            if action not in ("undo", "right"):
                record(i, "you", action.replace("_", " ") + (f": {value}" if value and action not in ("edit",) else ""))
            if action in self.UNDOABLE:
                self._last = before
            self.state.save()
        if i.get("matter"):
            self.filing.write_open(i["matter"])

    # ------------------------------------------------------------------ can be taken back
    def _done(self, i: dict, _value: str) -> None:
        i.update(status="done", done_at=clock.now())
        i.pop("star", None)

    def _star(self, i: dict, _value: str) -> None:
        """My star: on top of Today until I take it off or the task is done."""
        if i.get("star"):
            i.pop("star")
        else:
            i.update(star=True, prio_off=True)

    def _prio_off(self, i: dict, _value: str) -> None:
        """The model thought it important; it is not. A correction the next prompts see."""
        i["prio_off"] = True
        row = {"at": clock.now(), "title": i["title"], "people": i["people"], "was": "important", "now": "not important today"}
        self.state.data["corrections"] = [*self.state.data["corrections"], row][-200:]

    def _not_same(self, i: dict, other: str) -> None:
        """Not the same as that task: never asked about this pair again."""
        i["same_no"] = list(dict.fromkeys([*(i.get("same_no") or []), other]))

    def _not_mine(self, i: dict, _value: str) -> None:
        self._learn(i, "ignore")
        i.update(status="dropped", done_at=clock.now())

    def _mute(self, i: dict, _value: str) -> None:
        self._learn(i, "ignore")
        conv = conversation(i)
        for x in [i, *self.state.children(conv), *([self.state.item(conv)] if conv in self.state.data["items"] else [])]:
            x["user_category"] = "ignore"
        self.state.data["muted"] = list(dict.fromkeys([*self.state.data["muted"], conv]))[-500:]

    def _snooze(self, i: dict, value: str) -> None:
        datetime.strptime(value, "%Y-%m-%d")
        i.update(status="snoozed", until=value)

    def _category(self, i: dict, value: str) -> None:
        if value not in skills.CATEGORIES:
            raise ValueError(f"category must be one of {', '.join(skills.CATEGORIES)}")
        if value != i.get("category"):
            self._learn(i, value)
        i.update(user_category=value, reviewed=True, status="open")
        if value != "ignore" and conversation(i) in self.state.data["muted"]:
            self.state.data["muted"].remove(conversation(i))

    def _edit(self, i: dict, value: str) -> None:
        """The user's own words for what to do, until when and for whom; kept until the conversation goes on."""
        new = json.loads(value)
        new = {k: str(new.get(k, i.get(k, ""))).strip()[:limit] for k, limit in EDITABLE.items()}
        if not (new["action"] or new["name"]):
            raise ValueError("say what there is to do")
        i.update(new, edited=True)

    def _delete(self, i: dict, _value: str) -> None:
        """Out of every list; a new message brings the conversation back."""
        i.update(status="dropped", deleted=True, done_at=clock.now())

    # ------------------------------------------------------------------ the others
    def _undo(self, i: dict, _value: str) -> None:
        last, self._last = self._last, {}
        if last.get("key") != i["key"]:
            self._last = last
            raise ValueError("there is nothing to undo any more")
        for k in UNDO_FIELDS:
            i.pop(k, None)
        i.update(last["item"])
        self.state.data.update(muted=last["muted"], corrections=last["corrections"])

    def _reopen(self, i: dict, _value: str) -> None:
        if i.get("done_by") == "answer":
            i["user_category"] = i["was"]        # not settled after all: back to where it was
        i["status"] = "open"
        for k in ("until", "done_at", "done_by"):
            i.pop(k, None)

    def _right(self, i: dict, _value: str) -> None:
        i["reviewed"] = True

    def _matter(self, i: dict, mid: str) -> None:
        old = i.get("matter")
        if mid:
            self.kit.memory.matter(mid)          # KeyError when it is not there
        if old and old != mid:
            try:
                self.kit.memory.forget_key(old, i["key"])
            except KeyError:
                pass
        i.update(matter=mid, matter_by="you")
        self._no_matter(i, "")
        if mid:
            self.kit.memory.add_entry(mid, i)
        if old and old != mid:
            self.filing.write_open(old)

    def _new_matter(self, i: dict, name: str) -> None:
        suggested = i.get("suggest")
        mid = self.kit.memory.create_matter(name or suggested or "")
        for x in [i, *(x for x in self.state.all() if suggested and x is not i and x.get("suggest") == suggested)]:
            self._matter(x, mid)

    def _no_matter(self, i: dict, _value: str) -> None:
        i.pop("suggest", None)
        i.pop("maybe", None)

    def _learn(self, i: dict, now: str) -> None:
        """A correction the next prompts show to the model; the second alike one offers a rule."""
        was = cat(i)
        if was != now:
            row = {"at": clock.now(), "title": i["title"], "people": i["people"], "person": i.get("person", ""), "was": was, "now": now}
            self.state.data["corrections"] = [*self.state.data["corrections"], row][-200:]
            self._offer_rule(i, now)

    def _offer_rule(self, i: dict, now: str) -> None:
        who = (i.get("person") or (i.get("who") or [""])[0] or "").strip()
        if not who:
            return
        alike = [c for c in self.state.data["corrections"] if c["now"] == now and who.lower() in f'{c.get("person", "")} {c["people"]}'.lower()]
        text = f"Ignore: {who}" if now == "ignore" else f"Conversations with {who} are usually: {now}"
        if len(alike) >= 2 and text not in self.kit.rules() and text not in self.state.data.get("rules_no", []):
            self.state.data["rule_offer"] = text

    def add_rule(self, text: str) -> None:
        text = one_line(text, 300)
        if not text:
            raise ValueError("the rule is empty")
        with self.state.lock:
            have = self.kit.memory.read(RULES) or "# My rules\n\nOne per line. \"Ignore: <a person or a word>\" is applied without asking the model.\n\n"
            if text not in self.kit.rules():
                self.kit.memory.write(RULES, have.rstrip("\n") + f"\n- {text} (you)\n", "rule")
            if self.state.data.get("rule_offer") == text:
                self.state.data.pop("rule_offer")
            self.state.save()

    def no_rule(self, text: str) -> None:
        with self.state.lock:
            self.state.data["rules_no"] = [*self.state.data.get("rules_no", []), text][-100:]
            self.state.data.pop("rule_offer", None)
            self.state.save()

    def seen(self, keys: list[str]) -> None:
        """The user looked at these (none named: at everything)."""
        with self.state.lock:
            for i in [self.state.item(k) for k in keys if k in self.state.data["items"]] if keys else self.state.all():
                i.pop("unread", None)
            self.state.save()

    def corrections(self) -> list[dict]:
        return list(reversed(self.state.data["corrections"]))

    def forget_correction(self, at: str) -> None:
        with self.state.lock:
            self.state.data["corrections"] = [c for c in self.state.data["corrections"] if c["at"] != at]
            self.state.save()

    # ------------------------------------------------------------------ the daily question, the first start
    def feedback(self, text: str) -> None:
        """"What did the Recap miss today?": a line in missed.md, which goes into the next sorting."""
        with self.state.lock:
            new = [*self.state.data["missed"], *([one_line(text, 500)] if text.strip() else [])]
            if new:
                have = self.kit.memory.read(MISSED) or "# What the Recap missed\n"
                self.kit.memory.write(MISSED, have.rstrip("\n") + "\n" + "".join(f"- {x} (you)\n" for x in new), "missed")
            self.state.data.update(missed=[], asked=date.today().isoformat())
            self.state.save()

    def setup(self, answers: dict) -> None:
        """The first-start interview: profile.md, the first matters, exclusions, the model."""
        def answer(key: str) -> str:
            return str(answers.get(key, "")).strip()
        if answer("provider") not in ("local", "copilot"):
            raise ValueError("choose where the model runs")
        exclude = [x.strip() for x in re.split(r"[,\n]", answer("never")) if x.strip()]
        self.kit.settings.update({"ai_provider": answer("provider"), "setup_done": True,
                                  "exclude": list(dict.fromkeys(self.kit.settings["exclude"] + exclude))})
        rows = (("My role", "role"), ("People I must not miss", "people"), ("What I found out too late", "late"))
        about = "".join(f"## {title}\n\n{answer(k)}\n\n" for title, k in rows if answer(k))
        if about:
            self.kit.memory.write("profile.md", "# About me\n\n" + about, "interview")
        known = {m["title"].lower() for m in self.kit.memory.matters(every=True)}
        for name in (line.strip(" -*\t") for line in answer("running").splitlines()):
            if name and name.lower() not in known:
                self.kit.memory.create_matter(name)
                known.add(name.lower())
