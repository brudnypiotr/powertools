"""Tasks the user owns: made by hand, merged and split, starred, the model's "important", the report of changes, the Undo of
a whole Update, merged projects and the model of each tier."""

import json

from powertools.brain import Brain

from .test_assistant import ANNA, NOTHING, Model, mail, make

WIDE = {"kind": "days", "days": 10}


def updated(tmp_path, model=None, **settings):
    a, g = make(tmp_path, model, auto_drafts=False, **settings)
    a.updates.start(WIDE)
    return a, g


def open_keys(a):
    return {i["key"] for i in a.view()["tasks"]}


def test_a_task_made_by_hand_is_open_editable_and_survives_an_update(tmp_path):
    a, g = updated(tmp_path)
    t = a.tasks.create("Book the room for the offsite", "todo", "Friday")
    assert t["key"] in open_keys(a)
    a.actions.act(t["key"], "edit", json.dumps({"name": "Book the big room", "action": "Book the big room", "due": "Thursday"}))
    a.updates.start()
    i = a.state.item(t["key"])
    assert i["status"] == "open" and i["name"] == "Book the big room" and i["due"] == "Thursday"
    assert [h["by"] for h in i["history"]] == ["you", "you"]


def test_merged_tasks_are_one_and_the_merged_conversation_feeds_it(tmp_path):
    a, g = updated(tmp_path)
    m = a.kit.llm
    assert {"mail:cv1", "mail:cv4"} <= open_keys(a)
    a.tasks.merge(["mail:cv4"], "mail:cv1")
    assert "mail:cv4" not in open_keys(a) and a.state.item("mail:cv1")["sources"] == ["mail:cv1", "mail:cv4"]
    assert a.view()["merged"]["mail:cv1"][0]["key"] == "mail:cv4"
    # a new message in the merged thread: the task it was merged into gets it, no new task appears
    g.threads["cv4"].append(mail("e8", "cv4", "RE: Salary talk", 0.5, ANNA, "Any news on rule 12?"))
    m.over["triage"] = lambda u: {**NOTHING, "category": "todo", "summary": "Anna asks about rule 12.", "action": "Review rule 12 for Anna",
                                  "person": "Anna", "quote": "Any news on rule 12?"} if "Any news" in u else Model().triage(u)
    a.updates.start()
    assert "mail:cv4" not in open_keys(a) and a.state.item("mail:cv4")["status"] == "merged"
    assert a.state.item("mail:cv1")["action"] == "Review rule 12 for Anna"
    a.tasks.split("mail:cv1", "mail:cv4")
    assert "mail:cv4" in open_keys(a) and a.state.item("mail:cv1")["sources"] == ["mail:cv1"]


def test_a_task_with_two_conversations_is_not_closed_by_one_of_them(tmp_path):
    a, g = updated(tmp_path)
    a.tasks.merge(["mail:cv4"], "mail:cv1")
    g.threads["cv1"].append(mail("e9", "cv1", "RE: Review of rule 12", 0.5, ANNA, "Never mind, Ola did it."))
    a.kit.llm.over["triage"] = lambda u: {**NOTHING, "category": "fyi", "summary": "Done by Ola."} if "Never mind" in u else Model().triage(u)
    a.updates.start()
    i = a.state.item("mail:cv1")
    assert i["status"] == "open" and "nothing open any more" in i["history"][-1]["what"]


def test_what_i_wrote_in_a_task_stays_when_the_conversation_goes_on(tmp_path):
    a, g = updated(tmp_path)
    a.actions.act("mail:cv1", "edit", json.dumps({"action": "Review rule 12 with Ola", "due": "Monday", "person": "Anna"}))
    g.threads["cv1"].append(mail("e9", "cv1", "RE: Review of rule 12", 0.5, ANNA, "Can you review rule 12 by Friday? Ticket ABC-12. Please!"))
    a.updates.start()
    i = a.state.item("mail:cv1")
    assert (i["action"], i["due"]) == ("Review rule 12 with Ola", "Monday")


def test_my_star_and_the_models_important_make_the_top(tmp_path):
    m = Model()
    m.over["triage"] = lambda u: {"summary": "Anna wants rule 12.", "category": "fyi", "commitments": [], "asks": [
        {"same": "", "kind": "todo", "action": "Review rule 12", "due": "Friday", "person": "Anna", "quote": "Can you review rule 12 by Friday?",
         "decision": False, "important": True, "why": "due Friday"}]} if "rule 12" in u else Model().triage(u)
    a, g = updated(tmp_path, m)
    v = a.view()
    assert [i["key"] for i in v["proposed"]] == ["mail:cv1"] and v["proposed"][0]["prio"] == "due Friday"
    a.actions.act("teams:c1", "star")
    a.actions.act("mail:cv1", "prio_off")
    v = a.view()
    assert [i["key"] for i in v["stars"]] == ["teams:c1"] and v["proposed"] == []
    assert a.state.data["corrections"][-1]["now"] == "not important today"
    a.actions.act("teams:c1", "done")
    assert a.view()["stars"] == []


def test_the_report_says_what_is_new_and_a_whole_update_can_be_undone(tmp_path):
    a, g = updated(tmp_path)
    r = a.view()["report"]
    assert {i["key"] for i in r["new"]} >= {"mail:cv1", "teams:c1"} and r["closed"] == []
    a.actions.act("mail:cv1", "done")
    g.threads["cv4"].append(mail("e8", "cv4", "RE: Salary talk", 0.5, ANNA, "Please answer about rule 12 too."))
    a.updates.start()
    assert a.view()["can_undo_update"]
    a.updates.undo()
    assert a.state.item("mail:cv1")["status"] == "done" and len(a.state.item("mail:cv4").get("history") or []) <= 1
    assert not a.view()["can_undo_update"]


def test_alike_tasks_are_asked_about_never_merged_by_themselves(tmp_path):
    a, g = updated(tmp_path)
    t = a.tasks.create("Answer Jan", "reply", person="Jan")
    a.updates.digest.report({})
    pairs = lambda: {frozenset((x["task"]["key"], x["same"]["key"])) for x in a.view()["report"]["unsure"]}
    assert frozenset((t["key"], "teams:c1")) in pairs()
    a.actions.act(t["key"], "not_same", "teams:c1")
    a.updates.digest.report({})
    assert frozenset((t["key"], "teams:c1")) not in pairs() and a.state.item("teams:c1")["status"] == "open"


def test_projects_merge_with_their_tasks(tmp_path):
    a, g = updated(tmp_path)
    one, two = a.memory.create_matter("Rules review"), a.memory.create_matter("Rule 12")
    a.actions.act("mail:cv1", "matter", two)
    a.tasks.merge_projects(two, one)
    assert a.state.item("mail:cv1")["matter"] == one and [m["id"] for m in a.memory.matters(every=True)] == [one]
    assert "rule 12" in a.memory.read(f"matters/{one}.md")


def test_each_tier_has_its_model(tmp_path):
    from powertools.config import Settings
    s = Settings(tmp_path / "s.json")
    s.update({"ai_provider": "copilot", "copilot_model": "luna", "copilot_model_background": "flash"})
    b = Brain(s)
    assert (b.model_for("background"), b.model_for("decision"), b.model_for("text")) == ("flash", "luna", "luna")
    from powertools.assistant import skills
    assert (skills.TRIAGE.tier, skills.MATCH.tier, skills.STATE.tier, skills.DRAFT.tier) == ("decision", "background", "background", "text")
