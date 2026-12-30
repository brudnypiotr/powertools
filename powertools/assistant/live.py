"""The meeting assistant while a call is recorded: short notes every two minutes (the cheap model), the questions put to the
user (found by the code, confirmed by the decision model), and on a click what to answer (the main model).

It reads the live transcript (30 s chunks), so it is about half a minute behind what was said. Nothing is sent.
"""

from __future__ import annotations

import logging
import re
import threading
import time

from ..llm import LLMError
from ..meetings.manager import merge
from . import skills
from .kit import Part
from .tasks import Tasks

log = logging.getLogger("powertools.assistant")
EVERY = 120                  # seconds of new talk before the next notes
CONTEXT = 180                # seconds of transcript an answer sees
YOU = re.compile(r"\b(can|could|would|will) you\b|\byour (view|opinion|take)\b|\bwhat do you think\b", re.I)

NOTES = skills.Skill("live notes", """You take short notes of a work meeting that is going on. You get the notes so far and the newest part of the
transcript from speech recognition ("Me" is {{me}}, "Others" everyone else; expect misheard words). "notes": at most 4 new
points from the newest part only: decisions, numbers, dates, who does what, open questions; one short line each; none when
nothing new was said.""", skills._obj(notes=skills._list(skills.STR, 4)), 300, tier="background")

TO_ME = skills.Skill("questions to me", """In a meeting that is going on, which of the numbered lines are questions or requests put to {{me}} that {{me}}
should answer or act on (not questions to someone else, not rhetorical)? "asked": for each such line its number and the
question in at most 15 words.""", skills._obj(asked=skills._list(skills._obj(n=skills.STR, question=skills.STR), 6)), 400, tier="decision")

ANSWER = skills.Skill("live answer", """{{me}} is in a meeting and was just asked something. You get the newest part of the transcript ("Me" is {{me}}),
the question, and what is known about {{me}}'s tasks. "answers": two or three short answers {{me}} could say now, each at
most 30 words, in the language of the transcript; one may be "I will check and come back by ...". Never invent facts: when
the facts are not given, the answer says what {{me}} would need to check.""", skills._obj(answers=skills._list(skills.STR, 3)), 500, english=False)


class Live(Part):
    def __init__(self, kit):
        super().__init__(kit)
        self.sessions: dict[str, dict] = {}
        self._lock = threading.Lock()

    def _of(self, sid: str) -> dict:
        return self.sessions.setdefault(sid, {"notes": [], "asked": [], "upto": 0.0, "seen": 0.0, "at": 0.0})

    def view(self, session) -> dict:
        if session is None:
            return {"recording": False}
        s = self._of(session.id)
        return {"recording": session.meta.get("status") == "recording", "title": session.meta.get("title", ""), "notes": s["notes"][-30:],
                "asked": s["asked"][-10:], "behind": "about half a minute behind"}

    def tick(self, session, force: bool = False) -> None:
        """Called every minute while a meeting is recorded."""
        meetings = self.kit.meetings
        if session is None or session.meta.get("status") != "recording" or (meetings is not None and meetings.excluded(session)):
            return
        with self._lock:
            s, lines = self._of(session.id), merge(session.live)
            s["at"] = time.time()
            new = [ln for ln in lines if ln["end"] > s["upto"]]
            if not new or (not force and new[-1]["end"] - s["upto"] < EVERY):
                return
            text = self._text(new)
            try:
                got = NOTES.run(self.kit.llm, "Notes so far:\n" + "\n".join(f"- {n}" for n in s["notes"][-10:]) + f"\n\nNewest part:\n{text}",
                                priority=skills.BACKGROUND, me=self.state.me)
                s["notes"] += [" ".join(str(n).split())[:200] for n in got["notes"] if str(n).strip()][:4]
            except LLMError as e:
                log.info("live notes: %s", e)
            self._questions(s, [ln for ln in new if ln["start"] >= s["seen"]])
            s["upto"] = s["seen"] = new[-1]["end"]

    def _questions(self, s: dict, lines: list[dict]) -> None:
        first = (self.state.me or "").split()[0].lower() if self.state.data["me"] else ""
        maybe = [ln for ln in lines if ln["speaker"] == "others" and (YOU.search(ln["text"]) or (first and first in ln["text"].lower()))]
        if not maybe:
            return
        rows = "\n".join(f"[{n}] {ln['text'][:400]}" for n, ln in enumerate(maybe, 1))
        try:
            got = TO_ME.run(self.kit.llm, rows, priority=skills.BACKGROUND, me=self.state.me)
        except LLMError as e:
            log.info("questions to me: %s", e)
            return
        for a in got["asked"]:
            n = str(a.get("n", "")).strip("[] ") if isinstance(a, dict) else ""
            if n.isdigit() and 0 < int(n) <= len(maybe):
                ln = maybe[int(n) - 1]
                s["asked"].append({"at": ln["start"], "said": ln["text"][:400], "question": " ".join(str(a.get("question", "")).split())[:200] or ln["text"][:120]})

    def answer(self, session, n: int) -> list[str]:
        s = self._of(session.id)
        q = s["asked"][n]
        recent = [ln for ln in merge(session.live) if ln["end"] >= q["at"] - CONTEXT]
        user = f"Newest part of the transcript:\n{self._text(recent)}\n\nThe question: {q['question']} (said: {q['said']})\n\n{self.kit.overview()}"
        got = ANSWER.run(self.kit.llm, user, me=self.state.me)
        q["answers"] = [" ".join(str(x).split())[:300] for x in got["answers"] if str(x).strip()][:3]
        return q["answers"]

    def to_task(self, session, n: int) -> dict:
        q = self._of(session.id)["asked"][n]
        q["task"] = True
        return Tasks(self.kit).create(q["question"], "reply", person="", matter="")

    @staticmethod
    def _text(lines: list[dict]) -> str:
        def at(t: float) -> str:
            return f"{int(t) // 60:02d}:{int(t) % 60:02d}"
        return "\n".join(f"[{at(ln['start'])}] {'Me' if ln['speaker'] == 'me' else 'Others'}: {ln['text']}" for ln in lines)[-8000:]

    def watch(self, meetings, stop: threading.Event) -> None:
        while not stop.wait(60):
            try:
                self.tick(meetings.current)
            except Exception as e:      # the call goes on; notes are a help
                log.warning("live assistant: %s", e)
            del_before = time.time() - 6 * 3600
            for sid in [k for k, v in self.sessions.items() if v["at"] and v["at"] < del_before]:
                self.sessions.pop(sid, None)
