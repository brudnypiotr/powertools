"""Window API of the Recap: update, items, matters, drafts, ask, briefs, meetings ahead, people, memory files, ideas."""

from __future__ import annotations

from pathlib import Path

from ..graph.client import TokenExpired
from ..llm import LLMError
from .api_graph import guarded
from .server import route

COMPARE: dict = {"state": "", "result": {}, "error": ""}


def answer(fn):
    """A model that cannot answer now is a message for the user, not a server error."""
    def wrapper(h, *args):
        try:
            return fn(h, *args)
        except LLMError as e:
            raise ValueError(str(e)) from e
    return wrapper


def text(h, *names) -> list[str]:
    b = h.json_body()
    return [str(b.get(n, "") or "") for n in names]


# ------------------------------------------------------------------ recap
@route("GET", "/api/assistant")
def view(h):
    a = h.app.assistant
    h.send(200, {**a.view(), "llm": h.app.llm.available(), "graph": h.app.graph.status(), "draft_list": a.drafts.list(),
                 "people": a.people.all()})


@route("POST", "/api/assistant/update")
@guarded
def update(h):
    b = h.json_body()
    # without a token the job is made all the same: it pauses at once and goes on when the token is there
    h.app.assistant.updates.start(b.get("range"), b.get("sources"), bool(b.get("brief")), bool(b.get("scan")))
    h.send(200, h.app.assistant.view())


@route("POST", "/api/assistant/check")
@guarded
def check(h):
    """Did I answer in the meantime? Needs a token now (the window then waits for one and calls again)."""
    if not h.app.graph.tokens.get():
        raise TokenExpired("no valid token")
    h.app.assistant.answers.check()
    h.send(200, h.app.assistant.view())


@route("POST", "/api/assistant/stop")
def stop(h):
    h.app.assistant.stop()
    h.send(200, h.app.assistant.view())


@route("POST", "/api/assistant/act")
def act(h):
    h.app.assistant.actions.act(*text(h, "key", "action", "value"))
    h.send(200, h.app.assistant.view())


@route("POST", "/api/assistant/seen")
def seen(h):
    h.app.assistant.actions.seen([str(k) for k in h.json_body().get("keys") or []])
    h.send(200, {"seen": True})


@route("POST", "/api/assistant/promise")
def promise(h):
    pid, state, what, due = text(h, "id", "state", "what", "due")
    h.app.assistant.state.close_promise(pid, state, what, due)
    h.send(200, h.app.assistant.view())


@route("POST", "/api/assistant/setup")
def setup(h):
    h.app.assistant.actions.setup(h.json_body())
    h.send(200, h.app.assistant.view())


@route("POST", "/api/assistant/brief")
@answer
def brief(h):
    b = h.json_body()
    h.send(200, h.app.assistant.briefs.brief(str(b.get("kind", "day")), int(b.get("days") or 0)))


@route("POST", "/api/assistant/ask")
@answer
def ask(h):
    h.send(200, h.app.assistant.asking.ask(*text(h, "question", "about")))


@route("GET", "/api/assistant/talk")
def talk(h):
    h.send(200, h.app.assistant.asking.talk())


@route("DELETE", r"/api/assistant/talk/([0-9a-f]+)")
def talk_delete(h, turn_id):
    h.app.assistant.asking.forget(turn_id)
    h.send(200, h.app.assistant.asking.talk())


@route("POST", r"/api/assistant/talk/([0-9a-f]+)/applied")
def talk_applied(h, turn_id):
    h.app.assistant.asking.applied(turn_id, int(h.json_body().get("n", -1)))
    h.send(200, h.app.assistant.asking.talk())


@route("DELETE", "/api/assistant/talk")
def talk_clear(h):
    h.app.assistant.asking.forget()
    h.send(200, [])


@route("GET", "/api/assistant/corrections")
def corrections(h):
    h.send(200, h.app.assistant.actions.corrections())


@route("DELETE", "/api/assistant/corrections")
def correction_forget(h):
    h.app.assistant.actions.forget_correction(h.query("at"))
    h.send(200, h.app.assistant.actions.corrections())


@route("POST", "/api/assistant/feedback")
def feedback(h):
    h.app.assistant.actions.feedback(*text(h, "text"))
    h.send(200, {"saved": True})


# ------------------------------------------------------------------ tasks
@route("POST", "/api/tasks")
def task_new(h):
    name, kind, due, person, matter = text(h, "name", "kind", "due", "person", "matter")
    h.send(200, h.app.assistant.tasks.create(name, kind or "todo", due, person, matter))


@route("POST", "/api/tasks/merge")
def task_merge(h):
    b = h.json_body()
    h.send(200, h.app.assistant.tasks.merge([str(k) for k in b.get("keys") or []], str(b.get("into", ""))))


@route("POST", "/api/tasks/split")
def task_split(h):
    h.app.assistant.tasks.split(*text(h, "into", "key"))
    h.send(200, h.app.assistant.view())


@route("POST", "/api/tasks/note")
def task_note(h):
    h.app.assistant.tasks.note(*text(h, "key", "text"))
    h.send(200, h.app.assistant.view())


@route("POST", "/api/tasks/bulk")
def task_bulk(h):
    """One action on several tasks; returns their keys for the Undo of each."""
    b = h.json_body()
    keys, action, value = [str(k) for k in b.get("keys") or []], str(b.get("action", "")), str(b.get("value", ""))
    if action not in ("done", "snooze", "matter", "star", "delete"):
        raise ValueError("that cannot be done to several tasks at once")
    for k in keys:
        h.app.assistant.actions.act(k, action, value)
    h.send(200, {"keys": keys})


@route("POST", "/api/projects/merge")
def project_merge(h):
    src, dst = text(h, "from", "into")
    h.send(200, h.app.assistant.tasks.merge_projects(src, dst))


@route("GET", "/api/assistant/estimate")
@guarded
def estimate(h):
    if not h.app.graph.tokens.get():
        raise TokenExpired("no valid token")
    h.send(200, h.app.assistant.updates.estimate())


@route("POST", "/api/assistant/accept-review")
def accept_review(h):
    h.app.assistant.updates.accept_review()
    h.send(200, h.app.assistant.view())


@route("POST", "/api/rules")
def rule_add(h):
    h.app.assistant.actions.add_rule(*text(h, "text"))
    h.send(200, h.app.assistant.view())


@route("POST", "/api/rules/no")
def rule_no(h):
    h.app.assistant.actions.no_rule(*text(h, "text"))
    h.send(200, h.app.assistant.view())


@route("POST", "/api/assistant/start-over")
def start_over(h):
    """A backup of the state and the memory first (About > Back to the version before can use it), then from zero."""
    from .. import __version__, backup
    from ..config import data_dir, memory_dir
    saved = backup.make(data_dir(), memory_dir(h.app.settings), __version__)
    h.app.assistant.updates.start_over()
    h.send(200, {**h.app.assistant.view(), "backup": str(saved)})


@route("POST", "/api/assistant/undo-update")
def undo_update(h):
    h.app.assistant.updates.undo()
    h.send(200, h.app.assistant.view())


# ------------------------------------------------------------------ matters and memory files
@route("POST", "/api/matters")
def matter_new(h):
    h.send(200, {"id": h.app.assistant.memory.create_matter(*text(h, "title"))})


@route("POST", r"/api/matters/([^/]+)/status")
def matter_status(h, mid):
    h.app.assistant.memory.set_status(mid, *text(h, "status", "reason", "return_on"))
    h.send(200, h.app.assistant.memory.matters(every=True))


@route("POST", r"/api/matters/([^/]+)/rename")
def matter_rename(h, mid):
    h.app.assistant.memory.rename_matter(mid, *text(h, "title"))
    h.send(200, {"id": mid})


@route("DELETE", "/api/memory/file")
def memory_delete(h):
    e = h.app.assistant.memory.remove(h.query("name"))
    h.send(200, {"id": e["id"], "file": e["file"]})


@route("POST", "/api/memory/line")
def memory_line(h):
    e = h.app.assistant.memory.line(*text(h, "file", "line", "new"))
    h.send(200, {"id": e["id"], "file": e["file"]})


@route("GET", "/api/memory")
def memory_files(h):
    m = h.app.assistant.memory
    h.send(200, {"root": str(m.root), "files": m.files()})


@route("GET", "/api/memory/file")
def memory_file(h):
    name = h.query("name")
    h.app.assistant.memory.path(name)
    h.send(200, {"name": name, "text": h.app.assistant.memory.read(name)})


@route("POST", "/api/memory/file")
def memory_save(h):
    """Saving from the window; refused when the file changed on disk since it was opened."""
    name, new, opened = text(h, "name", "text", "opened")
    m = h.app.assistant.memory
    with m.lock:
        if m.read(name) != opened.replace("\r\n", "\n"):
            raise ValueError("the file changed since you opened it: open it again")
        m.write(name, new.replace("\r\n", "\n"), "edited in the window")
    h.send(200, {"name": name})


@route("POST", "/api/memory/edit")
def memory_edit(h):
    """A change the model proposed and the user accepted."""
    file, old, new = text(h, "file", "old", "new")
    h.send(200, h.app.assistant.memory.edit([{"file": file, "old": old, "new": new}], "accepted by you"))


@route("POST", "/api/memory/undo")
def memory_undo(h):
    h.send(200, {"file": h.app.assistant.memory.undo(*text(h, "id"))})


@route("POST", "/api/memory/open")
def memory_open(h):
    from .api_graph import _reveal

    root = h.app.assistant.memory.root
    _reveal(root, False)
    h.send(200, {"path": str(root)})


# ------------------------------------------------------------------ drafts
@route("GET", "/api/drafts")
def drafts(h):
    scopes = h.app.graph.tokens.scopes()
    h.send(200, {"drafts": h.app.assistant.drafts.list(), "outlook": "Mail.ReadWrite" in scopes})


@route("POST", "/api/drafts")
@answer
def draft_new(h):
    key, kind, note, title, body = text(h, "key", "kind", "note", "title", "body")
    d = h.app.assistant.drafts
    h.send(200, d.create(key, kind, note) if key else d.new(title, body))


@route("POST", r"/api/drafts/([0-9a-z-]+)")
def draft_save(h, did):
    h.send(200, h.app.assistant.drafts.save(did, *text(h, "body", "title")))


@route("POST", r"/api/drafts/([0-9a-z-]+)/restore")
def draft_restore(h, did):
    h.send(200, h.app.assistant.drafts.restore(did))


@route("POST", r"/api/drafts/([0-9a-z-]+)/revise")
@answer
def draft_revise(h, did):
    h.send(200, h.app.assistant.drafts.revise(did, *text(h, "remark", "body")))


@route("POST", r"/api/drafts/([0-9a-z-]+)/close")
def draft_close(h, did):
    h.app.assistant.drafts.close(did, *text(h, "status"))
    h.send(200, {"closed": did})


@route("POST", r"/api/drafts/([0-9a-z-]+)/outlook")
@guarded
def draft_outlook(h, did):
    from ..graph.client import GraphError

    try:
        h.send(200, h.app.assistant.drafts.to_outlook(did))
    except GraphError as e:
        raise ValueError("Graph refused to write the draft: in Graph Explorer consent to Mail.ReadWrite (Modify "
                         f"permissions), then get a new token ({e.code})" if e.status == 403 else str(e)) from e


@route("POST", "/api/style")
def style_rule(h):
    h.app.assistant.drafts.add_rule(*text(h, "rule"))
    h.send(200, {"saved": True})


# ------------------------------------------------------------------ meetings ahead, people
@route("POST", "/api/assistant/prep")
@answer
def prep(h):
    b = h.json_body()
    h.send(200, h.app.assistant.briefs.prep(str(b.get("id", "")), bool(b.get("again")), str(b.get("person", ""))))


@route("DELETE", "/api/assistant/prep")
def prep_drop(h):
    e = h.app.assistant.briefs.drop(h.query("id"))
    h.send(200, {"id": e["id"] if e else ""})


@route("GET", "/api/people")
def people(h):
    h.send(200, h.app.assistant.people.all())


@route("GET", "/api/people/card")
def person(h):
    h.send(200, h.app.assistant.people.person(h.query("name")))


@route("POST", "/api/people")
def person_add(h):
    h.app.assistant.people.add(*text(h, "name", "title", "mail"))
    h.send(200, h.app.assistant.people.all())


@route("POST", "/api/people/remove")
def person_remove(h):
    h.app.assistant.people.remove(*text(h, "name"))
    h.send(200, h.app.assistant.people.all())


@route("POST", "/api/people/note")
def person_note(h):
    name, note = text(h, "name", "note")
    h.app.assistant.people.note(name, note)
    h.send(200, h.app.assistant.people.person(name))


# ------------------------------------------------------------------ ideas, comparing models
@route("GET", "/api/feedback")
def feedback_info(h):
    from .. import diagnostics, feedback

    h.send(200, {"issues": feedback.issues(), "contact": feedback.contact(), "report": diagnostics.as_text(diagnostics.report(h.app))})


@route("POST", "/api/feedback/package")
def feedback_package(h):
    from .. import feedback

    b = h.json_body()
    p = feedback.package(h.app, str(b.get("text", "")), bool(b.get("diagnostics")), [str(x) for x in b.get("pictures") or []])
    h.send(200, {"path": str(p), "name": p.name, "contact": feedback.contact()})


@route("POST", "/api/feedback/show")
def feedback_show(h):
    from .. import feedback
    from .api_graph import _reveal

    p = feedback.desktop() / Path(*text(h, "name")).name
    if not (p.name.startswith("powertools-feedback-") and p.is_file()):
        raise KeyError(p.name)
    _reveal(p, True)
    h.send(200, {"path": str(p)})


@route("POST", "/api/idea")
def idea(h):
    from ..feedback import issue_url

    b = h.json_body()
    h.send(200, {"url": issue_url(h.app, str(b.get("text", "")), bool(b.get("diagnostics")))})


@route("GET", "/api/ai/compare")
def compare_state(h):
    h.send(200, COMPARE)


@route("POST", "/api/ai/compare")
def compare(h):
    b = h.json_body()
    provider = str(b.get("provider", ""))
    if provider not in ("local", "copilot"):
        raise ValueError("provider must be local or copilot")
    if COMPARE["state"] == "running":
        raise ValueError("a comparison is already running")
    limit = int(b.get("limit") or 30)
    COMPARE.update(state="running", result={}, error="")

    def run(job) -> None:
        try:
            COMPARE.update(result=h.app.assistant.compare(provider, limit), state="done")
        except Exception as e:
            COMPARE.update(state="error", error=str(e)[:300])
    h.app.graph.jobs.submit("Compare models", run, "ai")
    h.send(200, COMPARE)
