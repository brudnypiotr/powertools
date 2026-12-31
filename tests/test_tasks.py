"""Tasks the user owns: made by hand, merged and split, starred, the model's "important", the report of changes, the Undo of
a whole Update, merged projects and the model of each tier."""

import json
import re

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


def test_the_first_look_back_sieves_copies_reviews_and_estimates(tmp_path):
    from .test_assistant import addr
    a, g = make(tmp_path, auto_drafts=False)
    boss = addr("Boss", "boss@example.invalid")
    g.threads["cv5"] = [mail("e5", "cv5", "All hands notes", 3, boss, "Notes for the whole team.", (boss,))]
    g.threads["cv6"] = [mail("e6", "cv6", "Old plan", 24 * 50, ANNA, "Please send the plan.")]
    m = a.kit.llm
    m.over["screen"] = {"keep": []}
    e = a.updates.estimate()
    assert [r["days"] for r in e["ranges"]] == [30, 60, 90, 365] and e["ranges"][0]["mail"] >= 4
    a.updates.start({"kind": "days", "days": 90}, scan=True)
    assert a.state.item("mail:cv5")["by"] == "screen" and len(m.asked("screen")) == 1
    v = a.view()
    assert {i["key"] for i in v["review"]["tasks"]} >= {"mail:cv1"}
    assert all(i.get("proposed") for i in v["review"]["tasks"])
    a.updates.accept_review()
    assert a.view()["review"]["tasks"] == []


def test_corrections_become_rules_and_only_the_fitting_ones_reach_the_model(tmp_path):
    a, g = updated(tmp_path)
    for key in ("mail:cv4", "teams:c1"):
        a.state.item(key)["person"] = "Jan"
        a.actions.act(key, "category", "ignore")
    offer = a.view()["rule_offer"]
    assert offer == "Ignore: Jan"
    a.actions.add_rule(offer)
    a.actions.add_rule("Mail from the release team is never urgent")
    assert a.view()["rules"] == ["Ignore: Jan", "Mail from the release team is never urgent"] and a.view()["rule_offer"] == ""
    assert a.kit.ignored_by_rule({"title": "Lunch", "people": "Jan"}) == "Ignore: Jan"
    told = a.kit.corrections({"title": "Review of rule 12", "people": "Anna"})
    assert "never urgent" in told and "Ignore: Jan" not in told


def test_finished_tasks_and_closed_projects_go_to_the_wiki_folder_once(tmp_path):
    from powertools import clock
    a, g = updated(tmp_path, output_dir=str(tmp_path / "out"))
    a.tasks.note("mail:cv1", "Sent it by mail")
    a.actions.act("mail:cv1", "done")
    a.state.item("mail:cv1")["done_at"] = clock.days_ago(2)
    mid = a.memory.create_matter("Rules review")
    a.memory.set_status(mid, "closed")
    from powertools.assistant.history import History
    assert History(a.kit).export() >= 1
    files = list((tmp_path / "out" / "tasks").rglob("*.md"))
    text = next(f for f in files if "projects" not in f.parts).read_text(encoding="utf-8")
    assert "powertools-task" in text and "Sent it by mail" in text and "https://o/e1" in text
    assert (tmp_path / "out" / "tasks" / "projects" / "rules-review.md").is_file()
    assert History(a.kit).export() == 0


def test_a_meeting_is_sorted_from_its_transcript_and_knows_who_i_am(tmp_path):
    from types import SimpleNamespace

    from powertools.assistant import collect
    from powertools.exclusions import Exclusions
    from powertools.meetings import summary
    assert '"Me" is Piotr B' in summary.system_prompt({"title": "Weekly"}, me="Piotr B")
    md = tmp_path / "m.md"
    md.write_text("# Weekly\n\n## Summary\n\nx\n\n## Transcript\n\n- **[00:01:02] Others:** Piotr, can you check rule 12 by Friday?\n", encoding="utf-8")
    s = SimpleNamespace(id="s1", meta={"summary_status": "done", "started": 2e9, "title": "Weekly", "attendees": ["Anna"], "md": str(md),
                                       "summary": {"summary": "Rules.", "key_points": ["Rule 12"]}})
    item = next(collect.meeting_items([s], collect.datetime(2020, 1, 1).astimezone(), Exclusions([])))
    assert "can you check rule 12 by Friday?" in item["text"] and "Summary written by a model" in item["text"]


def test_the_chat_proposes_changes_to_tasks_and_drops_made_up_ids(tmp_path):
    a, g = updated(tmp_path)
    a.kit.llm.over["ask"] = lambda u: {"answer": "Closing it.", "sources": [], "actions": [
        {"do": "done", "task": "T1", "value": ""}, {"do": "merge", "task": "T2", "value": "T1"},
        {"do": "done", "task": "T99", "value": ""}, {"do": "add", "task": "", "value": "Call Ola"}, {"do": "fly", "task": "T1", "value": ""}]}
    turn = a.asking.ask("Close the first one and merge the second into it, and add: call Ola?")
    acts = turn["actions"]
    assert [x["do"] for x in acts] == ["done", "merge", "add"] and acts[1]["value"] == acts[0]["key"]
    assert a.state.item(acts[0]["key"])["status"] == "open"               # only proposed
    a.asking.applied(turn["id"], 0)
    assert a.asking.talk()[-1]["actions"][0]["applied"]


def test_the_live_assistant_notes_finds_questions_to_me_and_suggests_answers(tmp_path):
    from types import SimpleNamespace
    a, g = updated(tmp_path)
    m = a.kit.llm
    m.over["live_notes"] = {"notes": ["Migration moved to 15 January"]}
    m.over["questions_to_me"] = lambda u: {"asked": [{"n": "1", "question": "Can Piotr check rule 12 by Friday?"}]}
    m.over["live_answer"] = {"answers": ["Yes, by Friday.", "I will check and come back by Thursday."]}
    live = [{"speaker": "others", "start": 0, "end": 60, "text": "The migration moves to 15 January."},
            {"speaker": "others", "start": 70, "end": 130, "text": "Piotr, can you check rule 12 by Friday?"},
            {"speaker": "me", "start": 131, "end": 140, "text": "Let me see."}]
    s = SimpleNamespace(id="s1", live=live, meta={"status": "recording", "title": "Weekly", "attendees": []})
    a.live.tick(s)
    v = a.live.view(s)
    assert v["notes"] == ["Migration moved to 15 January"] and v["asked"][0]["question"].startswith("Can Piotr")
    assert a.live.answer(s, 0)[1].startswith("I will check")
    t = a.live.to_task(s, 0)
    assert t["key"] in open_keys(a)
    a.live.tick(s)
    assert len(m.asked("live notes")) == 1                    # nothing new was said


def test_the_recap_starts_over_and_keeps_what_the_user_taught(tmp_path):
    a, g = updated(tmp_path)
    a.actions.act("teams:c1", "category", "ignore")
    a.updates.start_over()
    d = a.state.data
    assert d["items"] == {} and d["cursor"] == "" and not d["updated"] and d["me"]["displayName"] == "Piotr B" and d["corrections"]


def test_an_attached_wiki_gets_live_pages_and_is_read_as_a_source(tmp_path):
    vault = tmp_path / "vault"
    (vault / "wiki" / "projects").mkdir(parents=True)
    (vault / "wiki" / "people").mkdir()
    (vault / "wiki" / "projects" / "Rules Review.md").write_text("---\ntype: project\n---\n# Rules Review\n\nRule 12 belongs to Anna's team.\n", encoding="utf-8")
    (vault / "wiki" / "people" / "Anna.md").write_text("# Anna\n\nAnna prefers mail.\n", encoding="utf-8")
    a, g = updated(tmp_path, wiki_dir=str(vault))
    mid = a.memory.create_matter("Rules review")
    a.actions.act("mail:cv1", "matter", mid)
    a.actions.act("mail:cv1", "star")
    assert a.write_wiki() >= 1                                     # the Update wrote them; the star changed some
    live = vault / "wiki" / "live"
    tasks = (live / "Powertools Open Tasks.md").read_text(encoding="utf-8")
    assert "type: \"live\"" in tasks and "## Top today" in tasks and "★" in tasks and "[[Rules Review]]" in tasks and "[[Anna]]" in tasks
    assert json.loads((live / "open-tasks.json").read_text(encoding="utf-8"))["tasks"]
    assert a.write_wiki() == 0                                     # nothing changed: nothing written
    assert not (vault / "wiki" / "projects" / "Rules Review.md").read_text(encoding="utf-8").count("powertools")
    found = a.wiki.find("Who owns rule 12?")
    assert found and found[0]["title"] == "Wiki: Rules Review" and all("live/" not in c["wiki"] for c in a.wiki.chunks())


def test_without_a_wiki_nothing_is_written(tmp_path):
    a, g = updated(tmp_path)
    assert a.write_wiki() == 0 and a.wiki.find("rule 12") == []


def test_the_count_goes_on_without_teams(tmp_path, monkeypatch):
    from powertools.assistant import collect
    from powertools.graph.client import GraphError
    a, g = make(tmp_path, auto_drafts=False)

    def no_teams(*_a, **_k):
        raise GraphError(403, "Forbidden", "no Chat.Read")
    monkeypatch.setattr(collect.teams, "list_chats", no_teams)
    e = a.updates.estimate()
    assert e["ranges"][0]["mail"] >= 1 and e["ranges"][0]["teams"] == 0
    assert e["problems"] == ["Teams could not be counted: HTTP 403 Forbidden: no Chat.Read"]


def test_live_pages_have_no_empty_sections(tmp_path):
    """The wiki's lint reports a heading without lines; an Update that changed nothing still says so."""
    a, g = make(tmp_path, auto_drafts=False)
    for body in (a.wiki._today({"report": {"at": "2026-12-31T10:00:00"}}), a.wiki._today({}), a.wiki._tasks({"tasks": []}), a.wiki._projects({"matters": [{"id": "m1", "title": "Rules", "status": "active"}], "tasks": []})):
        parts = re.split(r"^#+ .*$", body, flags=re.M)[1:]
        assert all(p.strip() for p in parts), body
