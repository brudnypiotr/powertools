"""Finished tasks and closed projects leave the app as Markdown for the wiki: `tasks/<yyyy-mm>/` in the export folder.

The wiki (claude-obsidian) reads them from there; the app keeps only what is alive. A task is written a day after it was
finished, so its Undo still works, and only once.
"""

from __future__ import annotations

import logging

from .. import clock, export
from ..config import output_dir
from .kit import Part
from .state import cat
from .tasks import sources_of

log = logging.getLogger("powertools.assistant")
CLOSED_BY = {"answer": "you answered", "them": "it came", "resolved": "done in Jira", "update": "settled", "old": "old, taken as done", None: "you"}
LABELS = {"mail": "Mail", "teams": "Teams", "jira": "Jira", "meeting": "Meeting", "manual": "By hand"}


class History(Part):
    def export(self) -> int:
        """Writes what is due; returns how many files."""
        day_ago, n = clock.days_ago(1), 0
        names = {m["id"]: m["title"] for m in self.kit.memory.matters(every=True)}
        for i in self.state.all():
            if i["status"] != "done" or i.get("exported") or i.get("done_at", "") > day_ago or i.get("deleted") or self.kit.excluded(i):
                continue
            try:
                i["exported"] = str(self._task(i, names.get(i.get("matter") or "", "")))
                n += 1
            except OSError as e:
                log.warning("task %s: %s", i["key"], e)
        n += self._projects()
        if n:
            self.state.save()
        return n

    def _folder(self):
        return output_dir(self.kit.settings) / "tasks"

    def _task(self, i: dict, project: str):
        day = (i.get("done_at") or clock.now())[:10]
        name = i.get("name") or i.get("action") or i.get("summary") or i["title"]
        items = self.state.data["items"]
        fed = [items[k] for k in sources_of(i) if k in items] or [i]
        meta = {"source": "powertools-task", "title": name, "project": project, "people": [p for p in i.get("who") or [] if p][:20],
                "kind": cat(i), "opened": i.get("first_seen", ""), "closed": i.get("done_at", ""), "closed_by": CLOSED_BY.get(i.get("done_by"), i.get("done_by")),
                "priority": "star" if i.get("star") else "important" if i.get("prio") else ""}
        lines = [f"# {name}", "", f"Next step at the end: {i.get('action') or '-'}", f"Until: {i.get('due') or '-'}", f"Who: {i.get('person') or i.get('people') or '-'}", ""]
        if i.get("summary"):
            lines += [i["summary"], ""]
        lines += ["## Sources", ""] + [f"- {LABELS.get(x['source'], x['source'])}: [{x['title']}]({x['link']})" if x.get("link") else
                                       f"- {LABELS.get(x['source'], x['source'])}: {x['title']}" for x in fed] + [""]
        if i.get("quote"):
            lines += ["## Why it was a task", "", f"> {i['quote']}", ""]
        if i.get("notes"):
            lines += ["## Notes", ""] + [f"- {n.get('at', '')[:10]} {n.get('text', n)}" for n in i["notes"]] + [""]
        lines += ["## History", ""] + [f"- {h['at'][:16].replace('T', ' ')} {h['by']}: {h['what']}" for h in i.get("history") or []] + [""]
        path = self._folder() / day[:7] / f"{day}_{export.slug(name, 60)}.md"
        return export.write(path, export.frontmatter(meta) + "\n".join(lines))

    def _projects(self) -> int:
        done, n = self.state.data.setdefault("exported_projects", {}), 0
        for m in self.kit.memory.matters(every=True):
            if m["status"] != "closed" or done.get(m["id"]) == m["updated"]:
                continue
            try:
                _, body = self.kit.memory.matter(m["id"])
                meta = {"source": "powertools-project", "title": m["title"], "status": "closed", "updated": m["updated"]}
                export.write(self._folder() / "projects" / f"{export.slug(m['title'], 60)}.md", export.frontmatter(meta) + body)
                done[m["id"]] = m["updated"]
                n += 1
            except (KeyError, OSError) as e:
                log.warning("project %s: %s", m["id"], e)
        return n
