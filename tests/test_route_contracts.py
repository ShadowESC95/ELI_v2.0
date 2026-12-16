from __future__ import annotations

import pytest


def test_hybrid_memory_question_classifies_as_personal_deep_explain():
    from eli.execution.route_contracts import classify_precedence_route

    r = classify_precedence_route(
        "Explain exactly how your memory system works internally — which files, "
        "which DB tables, which functions and what you actually remember about me. "
        "We are not in quick mode."
    )

    assert r is not None
    assert r["action"] == "PERSONAL_MEMORY_DEEP_EXPLAIN"
    assert r["meta"]["task_family"] == "personal_memory"


def test_pure_memory_internals_not_stolen_by_personal_deep_contract():
    from eli.execution.route_contracts import classify_precedence_route

    r = classify_precedence_route(
        "Explain exactly how your memory system works internally — which files, which DB tables, which functions."
    )

    assert r is None


def test_pure_personal_memory_not_stolen_by_hybrid_contract():
    from eli.execution.route_contracts import classify_precedence_route

    r = classify_precedence_route(
        "What do you know about me from memory? Give me everything."
    )

    assert r is None


def test_user_model_provenance_static_vs_dynamic():
    from eli.execution.route_contracts import (
        classify_precedence_route,
        wants_user_model_provenance,
    )

    text = (
        "Is the about me section hardcoded or does your understanding of me evolve?"
    )
    assert wants_user_model_provenance(text)
    r = classify_precedence_route(text)
    assert r is not None
    assert r["action"] == "PERSONAL_MEMORY_DEEP_EXPLAIN"


# ── what kind of thing an action is ──────────────────────────────────────────

def test_the_name_of_an_action_says_whether_it_changes_anything():
    from eli.execution.route_contracts import changes_something

    for name in ("OPEN_APP", "CLOSE_APP", "PLAY_MEDIA", "STOP_MEDIA", "MEDIA_CONTROL", "VOLUME", "SHELL_EXEC",
                 "OPEN_POWER_SETTINGS", "MAXIMISE_WINDOW", "CREATE_FILE", "SET_ALARM", "MEMORY_FORGET"):
        assert changes_something(name), name
    for name in ("NOW_PLAYING", "GET_WEATHER", "LIST_DIR", "READ_FILE", "MEMORY_RECALL", "WEB_SEARCH", "NEWS_FETCH",
                 "SELF_REPORT", "RUNTIME_STATUS", "EXPLAIN_LAST_RESPONSE", "ANALYZE_PDF_FOLDER", "CHAT", "NOOP", "", None):
        assert not changes_something(name), name


def test_the_engine_s_own_lists_agree_with_it():
    """Five sets in the engine each held part of this and had drifted (one lacked STOP_MEDIA)."""
    from eli.execution.route_contracts import changes_something
    from eli.kernel import engine

    assert all(changes_something(a) for a in engine._AUTHORITY_FAILCLOSED_ACTIONS)


def test_a_sentence_fits_its_action_when_it_tells_eli_to_do_it():
    from eli.execution.route_contracts import fits

    stop = {"action": "STOP_MEDIA", "args": {}, "meta": {"entities": {"target": "spotify"}}}
    assert fits("stop spotify", stop) and fits("could you stop spotify please", stop)
    assert not fits("you need to stop lying to me about spotify and giving false task updates and reports", stop)
    assert not fits("you did not stop spotify", stop)
    assert not fits("Spotify received that stop signal, paused the track, but left the app window open "
                    "because it was not told to quit", stop)
    assert fits("pause the music for a second while i take this call", {"action": "PAUSE_MEDIA", "args": {}})
    assert fits("purge stale context", {"action": "PERSONA_REFRESH", "args": {}}), "a rule's own phrasing need not name its action"
    # some sentence of the message has to be the instruction
    assert not fits("well done. you did not need to stop spotify though", stop)
    assert fits("well done. stop spotify", stop)
    # a rule may pass the whole message along for the executor to read the details from
    later = "delete background task for 02:00 on Sunday, August 2nd"
    assert fits(later, {"action": "CANCEL_TASK", "args": {"job_id": None, "text": later}})
    play = {"action": "PLAY_MEDIA", "args": {"query": "the long and winding road to nowhere in particular at all"}}
    assert fits("play the long and winding road to nowhere in particular at all", play), "its argument is its own words"
    assert fits("anything at all, however long, about whatever it may be and then some more words",
                {"action": "RUNTIME_STATUS", "args": {}}), "a reading action changes nothing"


# ── what an action can take ───────────────────────────────────────────────────────────────────────

_ONLINE = {"OPEN_BROWSER", "WEB_SEARCH", "WEB_FETCH", "NEWS_FETCH"}


@pytest.mark.parametrize("said", [
    "search {here}", "search {here} for the word licence", "search my files for the tax return",
    "search ~/projcts/kite for the word licence",
])
def test_a_place_on_this_machine_is_never_looked_up_on_the_web(said, tmp_path):
    from eli.execution.router_enhanced import route
    assert route(said.format(here=tmp_path))["action"] not in _ONLINE


def test_the_web_is_searched_when_it_is_the_web_that_is_meant(tmp_path):
    from eli.execution.router_enhanced import route
    for said in ("search for my laptop charger", "search for tide times", f"search the web for {tmp_path}"):
        assert route(said)["action"] in _ONLINE, said


def test_a_folder_and_a_command_are_not_apps(tmp_path):
    from eli.execution.route_contracts import cannot_take
    from eli.execution.router_enhanced import route
    assert route(f"close {tmp_path}")["action"] != "CLOSE_APP"
    for said in ("run the commands yourself", "run the command please", "run the command for me", "run it"):
        assert route(said)["action"] not in ("OPEN_APP", "SHELL_EXEC"), said
    for said in ("run the command ls -la", "run the command: ls -la", "execute the shell command: ls -la"):
        assert route(said)["args"]["cmd"] == "ls -la", said
    assert not cannot_take("open command prompt", {"action": "OPEN_APP", "args": {"name": "command prompt"}})
    assert not cannot_take("open firefox", {"action": "OPEN_APP", "args": {"name": "firefox"}})


def test_the_models_own_choice_is_held_to_the_same(tmp_path):
    from eli.execution.route_contracts import has_what_it_needs
    assert not has_what_it_needs(f"have a look through {tmp_path}", {"action": "WEB_SEARCH", "args": {"query": str(tmp_path)}})
