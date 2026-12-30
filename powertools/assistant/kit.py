"""What the parts of the assistant share. A part gets the kit, not the other parts, unless it really uses one."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from ..exclusions import Exclusions
from .collect import names
from .memory import Memory, bare, parse
from .state import State, age_days

MISSED = "missed.md"
RULES = "rules.md"
IGNORE = re.compile(r"^ignore:\s*(.+?)\s*(\(you\))?$", re.I)
log = logging.getLogger("powertools.assistant")


@dataclass
class Kit:
    settings: Any
    graph: Any                   # GraphService: client, tokens, jobs
    llm: Any                     # Brain
    memory: Memory
    state: State
    jira: Any = None
    meetings: Any = None
    wiki: Any = None             # the attached wiki (Wiki), when there is one
    view: Any = None             # what the window shows (for the wiki's live pages)

    def exclusions(self) -> Exclusions:
        return Exclusions(self.settings["exclude"])

    def excluded(self, i: dict) -> bool:
        return self.exclusions().hit(i["title"], i["people"], *names(i))

    def jira_ready(self) -> bool:
        if self.jira is None:
            return False
        try:
            c = self.jira.creds()
            return bool(c.base_url and c.token)
        except Exception as e:
            log.info("jira skipped: %s", e)
            return False

    def profile(self) -> str:
        text = parse(self.memory.read("profile.md"))[1].strip()
        return "About " + self.state.me + " (own words):\n" + text[:1500] if text else ""

    def rules(self) -> list[str]:
        """The user's rules (rules.md): one per line, "Ignore: <word or person>" is applied by the code."""
        return [bare(ln).replace("(you)", "").strip() for ln in self.memory.read(RULES).splitlines() if ln.startswith("- ")]

    def ignored_by_rule(self, conv: dict) -> str:
        hay = f"{conv.get('title', '')} {conv.get('people', '')}".lower()
        for r in self.rules():
            m = IGNORE.match(r)
            if m and m.group(1).strip().lower() in hay:
                return r
        return ""

    def corrections(self, conv: dict | None = None) -> str:
        """What the user corrected and the rules: for one conversation only those about its people or words, else the newest."""
        d, words = self.state.data, _words(f"{conv.get('title', '')} {conv.get('people', '')}") if conv else set()

        def about(text: str) -> bool:
            return bool(words & _words(text))
        fixes = d["corrections"]
        chosen = [c for c in fixes if about(f'{c["title"]} {c["people"]}')][-8:] if conv else []
        chosen = chosen + [c for c in fixes[-3:] if c not in chosen]
        rows = [f'- "{c["title"][:80]}" ({c["people"][:60]}): not "{c["was"]}" but "{c["now"]}"' for c in chosen[-10:]]
        rows += [f"- missed earlier, in the user's words: {bare(ln)[:200]}" for ln in self.memory.read(MISSED).splitlines() if ln.startswith("- ")][-5:]
        rules = [r for r in self.rules() if not IGNORE.match(r)]
        rules = rules if len(rules) <= 15 or not conv else [r for r in rules if about(r)][:15]
        out = ("The user corrected earlier answers; learn from it:\n" + "\n".join(rows)) if rows else ""
        return out + ("\nThe user's rules (always follow):\n" + "\n".join(f"- {r}" for r in rules) if rules else "")

    def overview(self) -> str:
        opened = self.state.open()
        lines = [f"(Today is {date.today():%A %Y-%m-%d}.)", "Open matters: " + (", ".join(m["title"] for m in self.memory.matters()) or "none")]
        for label, cats in ((f"{self.state.me} has to do", ("todo", "reply")), (f"Others owe {self.state.me}", ("waiting",))):
            rows = [f"- {i['title'][:80]}: {i['action'] or i['summary']}" + (f" [{i['person']}]" if i["person"] else "") + f" ({age_days(i)} d)"
                    for i in opened if i["category"] in cats][:15]
            lines.append(f"{label}:\n" + ("\n".join(rows) or "- nothing"))
        return "\n".join(lines)


def _words(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"\w{4,}", text or "")}


class Part:
    def __init__(self, kit: Kit):
        self.kit, self.state = kit, kit.state
