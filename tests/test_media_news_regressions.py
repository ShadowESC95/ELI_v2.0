from __future__ import annotations

import pytest
from contextlib import ExitStack
from unittest.mock import patch

from eli.execution.router_enhanced import route


class _FakeBusResult:
    def __init__(self, action_result):
        self.action_result = action_result
        self.memory_context = "Bus memory context"
        self.aggregated_confidence = 0.98
        self.confidence_label = "very high"
        self.agents_used = ["system", "memory"]
        self.orchestrator_plan = "none"

    def to_context_block(self):
        return "Agent bus evidence block"


class _FakeBus:
    def __init__(self, result):
        self._result = result

    def dispatch(self, *_args, **_kwargs):
        return self._result


def _prepare_engine_for_synthesis_test(stack, action, action_result):
    from eli.cognition import agent_bus
    from eli.kernel import engine as engine_mod
    from eli.kernel.engine import CognitiveEngine

    eng = CognitiveEngine()
    eng._store_user_turn = lambda *_a, **_k: None
    eng._store_assistant_turn = lambda *_a, **_k: None
    eng._learn_from_result = lambda *_a, **_k: None
    eng._execute_post_actions = lambda *_a, **_k: None
    eng._parse_intent = lambda *_a, **_k: {"action": action, "args": {}, "confidence": 0.95, "meta": {}}
    stack.enter_context(patch.object(agent_bus, "get_bus", lambda: _FakeBus(_FakeBusResult(action_result))))

    def fail_if_executor_repeats(*_a, **_k):
        raise AssertionError("executor should not run again after AgentBus action_result")

    stack.enter_context(patch.object(engine_mod, "execute_action", fail_if_executor_repeats))
    return eng


def test_news_topic_is_preserved_for_physics_request():
    result = route("what's the latest news in physics")
    assert result["action"] == "NEWS_FETCH"
    assert result["args"].get("topic") == "physics"


def test_show_me_topic_news_does_not_route_as_file_read():
    result = route("show me physics news")
    assert result["action"] == "NEWS_FETCH"
    assert result["args"].get("topic") == "physics"


def test_news_topic_strips_politeness_tail():
    # "...for you" must not leak into the topic (was topic="you" / "hubble for you").
    r = route("get news about Hubble for me")
    assert r["action"] == "NEWS_FETCH"
    assert r["args"].get("topic") == "hubble"

    r2 = route("fetch me the news for you")
    assert r2["action"] == "NEWS_FETCH"
    assert not (r2["args"].get("topic") or "")   # general briefing, no junk topic


def test_deepen_query_routes_to_topic_news():
    # The follow-through rewrites a news deepen to this canonical form; it must
    # resolve to a topic-scoped NEWS_FETCH, not a general dump.
    r = route("fetch the latest news about Hubble")
    assert r["action"] == "NEWS_FETCH"
    assert r["args"].get("topic") == "hubble"


def test_news_topic_deepen_reroutes_chat_to_news_fetch():
    import time
    from eli.kernel.engine import _try_news_topic_deepen_reroute

    user = "go deeper into the transformer trained in 1.5 hours please"
    action, args, intent = _try_news_topic_deepen_reroute(
        user,
        "CHAT",
        {"message": user},
        {"action": "CHAT", "confidence": 0.6, "meta": {"matched_by": "fallback.chat"}},
        {"action": "NEWS_FETCH", "ts": time.time()},
    )
    assert action == "NEWS_FETCH"
    assert "transformer trained in 1.5 hours" in (args.get("topic") or "")
    assert intent.get("meta", {}).get("matched_by") == "news.topic_deepen"


def test_news_fetch_complaint_redo_recovers_topic():
    from eli.kernel.engine import _try_news_fetch_complaint_redo

    class _Mem:
        def get_recent_conversation(self, limit=12):
            return [
                {"role": "assistant", "content": "briefing…"},
                {"role": "user", "content": "go deeper into Hubble please"},
            ]

    user = "you are guessing, why did you not fetch the actual real news story?"
    action, args, intent = _try_news_fetch_complaint_redo(
        user, "CHAT", {}, {"action": "CHAT"}, _Mem(),
    )
    assert action == "NEWS_FETCH"
    assert args.get("topic") == "Hubble"
    assert intent.get("meta", {}).get("matched_by") == "news.fetch_complaint_redo"


def test_news_fetch_complaint_pattern():
    from eli.cognition.correction_patterns import is_news_fetch_complaint, is_correction_query

    msg = "you are guessing, why did you not fetch the actual real news story?"
    assert is_news_fetch_complaint(msg)
    assert is_correction_query(msg)


def test_recover_recent_deepen_topic():
    from eli.runtime.action_commitment import recover_recent_deepen_topic

    class _Mem:
        def get_recent_conversation(self, limit=12):
            return [
                {"role": "user", "content": "what is the latest news?"},
                {"role": "assistant", "content": "headlines…"},
                {"role": "user", "content": "go deeper into magnetic fields please"},
            ]

    assert recover_recent_deepen_topic(_Mem()) == "magnetic fields"

    # Regression: "what's going on" aimed at ELI/the user must NOT detonate a
    # news fetch mid-conversation. (Live bug: "are you blaming that on me or
    # what's going on" → 55s NEWS_FETCH dump.)
    for t in [
        "are you blaming that on me or what's going on",
        "what's going on with you",
        "what's going on",
        "what's going on eli",
        "what's happening with the project",
    ]:
        assert route(t)["action"] != "NEWS_FETCH", f"false news on {t!r}"


def test_world_scoped_and_explicit_news_still_route():
    for t in [
        "what's happening in the world",
        "what's happening today",
        "what's the news",
        "latest news",
        "any news",
        "give me the headlines",
    ]:
        assert route(t)["action"] == "NEWS_FETCH", f"missed news on {t!r}"


def test_date_and_time_route_to_deterministic_tools():
    assert route("what's the date")["action"] == "DATE"
    assert route("what day is it")["action"] == "DATE"
    assert route("what time is it")["action"] == "TIME"


def test_browser_tab_controls_route_to_keyboard_shortcuts():
    next_tab = route("go to next tab in browser")
    close_tab = route("exit current tab")
    assert next_tab["action"] == "KEYBOARD"
    assert next_tab["args"]["key"] == "ctrl+tab"
    assert close_tab["action"] == "KEYBOARD"
    assert close_tab["args"]["key"] == "cmdorctrl+w"


def test_browser_play_button_routes_to_browser_media_control():
    result = route("click play button in browser")
    assert result["action"] == "MEDIA_CONTROL"
    assert result["args"]["command"] == "play"
    assert result["args"]["target"] == "browser"


def test_play_specific_music_defaults_to_spotify_search_target():
    result = route("play silver lanterns by veridian")
    assert result["action"] == "PLAY_MEDIA"
    assert result["args"]["query"] == "silver lanterns by veridian"
    assert result["args"]["target"] == "spotify"


def test_play_specific_explicit_spotify_target_is_preserved():
    result = route("play silver lanterns by veridian on spotify")
    assert result["action"] == "PLAY_MEDIA"
    assert result["args"]["query"] == "silver lanterns by veridian"
    assert result["args"]["target"] == "spotify"


def test_play_specific_explicit_youtube_target_is_preserved():
    result = route("play silver lanterns by veridian on youtube")
    assert result["action"] == "PLAY_MEDIA"
    assert result["args"]["query"] == "silver lanterns by veridian"
    assert result["args"]["target"] == "youtube"


def test_play_specific_video_provider_targets_are_normalized():
    netflix = route("play Coco, on netflix")
    prime = route("play Coco on prime")

    assert netflix["action"] == "PLAY_MEDIA"
    assert netflix["args"]["query"].lower() == "coco"
    assert netflix["args"]["target"] == "netflix"
    assert prime["action"] == "PLAY_MEDIA"
    assert prime["args"]["query"].lower() == "coco"
    assert prime["args"]["target"] == "primevideo"


def test_play_specific_music_provider_targets_are_normalized():
    """Apple Music/Tidal/Deezer/SoundCloud/Amazon Music were missing from the router's
    "play X on TARGET" contract entirely — an explicit "on apple music" request fell
    through to a generic "X by Y" match and got silently misrouted to Spotify instead
    of the platform the user actually named."""
    apple = route("play silver lanterns by veridian on apple music")
    tidal = route("play silver lanterns by veridian on tidal")
    deezer = route("play silver lanterns by veridian on deezer")
    soundcloud = route("play silver lanterns by veridian on soundcloud")
    amazon_music = route("play silver lanterns by veridian on amazon music")

    assert apple["action"] == "PLAY_MEDIA"
    assert apple["args"]["query"].lower() == "silver lanterns by veridian"
    assert apple["args"]["target"] == "applemusic"

    assert tidal["action"] == "PLAY_MEDIA"
    assert tidal["args"]["target"] == "tidal"

    assert deezer["action"] == "PLAY_MEDIA"
    assert deezer["args"]["target"] == "deezer"

    assert soundcloud["action"] == "PLAY_MEDIA"
    assert soundcloud["args"]["target"] == "soundcloud"

    assert amazon_music["action"] == "PLAY_MEDIA"
    assert amazon_music["args"]["target"] == "amazonmusic"

    # "amazon prime"/"amazon" alone must still mean Prime Video, unaffected by the
    # new "amazon music" alias.
    amazon_prime = route("play Coco on amazon prime")
    assert amazon_prime["args"]["target"] == "primevideo"


def test_play_specific_streaming_target_never_falls_through_to_youtube(monkeypatch):
    """Executor must honour netflix/prime targets — not silently route to YouTube."""
    calls = []

    def _fake_streaming(target, query, *, browser=False):
        calls.append((target, query, browser))
        return f"Opened {target.title()} and searched for '{query}'. Pick it from the results to play."

    monkeypatch.setattr("eli.execution.media_runtime._play_on_streaming", _fake_streaming)

    from eli.execution.executor_enhanced import play_specific

    for target, query in (("netflix", "bluey"), ("primevideo", "severance")):
        result = play_specific(query, target)
        assert "YouTube" not in (result.get("response") or "")
        assert result.get("target") == target
        assert query in (result.get("response") or "")

    assert calls == [
        ("netflix", "bluey", False),
        ("primevideo", "severance", False),
    ]


def test_find_text_on_screen_routes_to_screen_locator():
    result = route("find status label on the screen")
    assert result["action"] == "SCREEN_LOCATE"
    assert result["args"]["query"] == "status label"


def test_click_text_on_screen_routes_to_locator_click():
    result = route("click sign in on the screen")
    assert result["action"] == "SCREEN_LOCATE"
    assert result["args"]["query"] == "sign in"
    assert result["args"]["click"] is True


def test_read_screen_routes_to_screen_analysis_before_file_read():
    result = route("read the screen")
    assert result["action"] == "SCREEN_READ_ANALYZE"


def test_screen_locator_ranks_ocr_boxes_by_query():
    from eli.perception.screen_locator import _find_matches

    boxes = [
        {"text": "Home", "x": 10, "y": 10, "w": 40, "h": 20, "page": 1, "block": 1, "paragraph": 1, "line": 1, "word": 1},
        {"text": "Sign", "x": 100, "y": 20, "w": 38, "h": 20, "page": 1, "block": 1, "paragraph": 1, "line": 2, "word": 1},
        {"text": "In", "x": 142, "y": 20, "w": 18, "h": 20, "page": 1, "block": 1, "paragraph": 1, "line": 2, "word": 2},
        {"text": "Dashboard", "x": 300, "y": 30, "w": 90, "h": 24, "page": 1, "block": 1, "paragraph": 1, "line": 3, "word": 1},
    ]
    matches = _find_matches("sign in", boxes)
    assert matches
    assert matches[0]["text"].lower() == "sign in"
    assert matches[0]["cx"] == 130
    assert matches[0]["cy"] == 30


def test_arbitrary_resume_target_is_preserved_without_service_allowlist():
    result = route("resume classroom stream")
    assert result["action"] == "MEDIA_CONTROL"
    assert result["args"].get("command") == "play"
    assert result["args"].get("target") == "classroom stream"
    assert result["args"].get("type") == "dynamic"


def test_arbitrary_pause_target_is_preserved_without_service_allowlist():
    result = route("pause remote lesson")
    assert result["action"] == "MEDIA_CONTROL"
    assert result["args"].get("command") == "pause"
    assert result["args"].get("target") == "remote lesson"
    assert result["args"].get("type") == "dynamic"


def test_internal_prompt_echo_is_not_routed_as_media_search():
    result = route("play some the situation brief and conversation history")
    assert result["action"] == "CHAT"


def test_stt_internal_prompt_echo_is_ignored_before_dispatch():
    from eli.perception.audio_stt import VoiceGate

    gate = VoiceGate()
    state, command, wake = gate.classify("play some the situation brief and conversation history")
    assert state == "ignore"
    assert command is None
    assert wake is None


def test_stt_background_chat_is_ignored_without_wake_word():
    from eli.perception.audio_stt import VoiceGate

    gate = VoiceGate()
    state, command, wake = gate.classify("is lorikeets mean smaller we get it it's like i'm being punished for clarity")
    assert state == "ignore_unarmed"
    assert command is None
    assert wake is None


def test_stt_wake_word_still_allows_freeform_chat():
    from eli.perception.audio_stt import VoiceGate

    gate = VoiceGate()
    state, command, wake = gate.classify("computer is lorikeets mean smaller")
    assert state == "dispatch"
    assert command == "is lorikeets mean smaller"
    assert wake == "computer"


def test_text_route_streaming_play_on_prime_and_netflix():
    """Text chat path — streaming play must route to PLAY_MEDIA (not voice gate)."""
    prime = route("play severance on prime")
    netflix = route("play the tree body problem on netflix")
    assert prime["action"] == "PLAY_MEDIA"
    assert prime["args"]["query"] == "severance"
    assert prime["args"]["target"] == "primevideo"
    assert netflix["action"] == "PLAY_MEDIA"
    assert netflix["args"]["target"] == "netflix"


def test_stt_streaming_play_with_named_service_is_complete():
    from eli.perception.audio_stt import VoiceGate, _is_potentially_incomplete_media_play

    assert not _is_potentially_incomplete_media_play("play severance on prime")
    assert not _is_potentially_incomplete_media_play("play severance on prime video")
    assert not _is_potentially_incomplete_media_play("play the tree body problem on netflix")
    # Ambiguous play-without-service should still wait for completion.
    assert _is_potentially_incomplete_media_play("play blood runs cold")


def test_stt_wake_streaming_play_dispatches_immediately():
    from eli.perception.audio_stt import VoiceGate

    gate = VoiceGate()
    state, command, wake = gate.classify("computer play severance on prime")
    assert state == "dispatch"
    assert command == "play severance on prime"
    assert wake == "computer"


def test_stt_armed_streaming_play_dispatches_without_rewait():
    from eli.perception.audio_stt import VoiceGate

    gate = VoiceGate()
    gate.classify("computer")
    state, command, wake = gate.classify("play the tree body problem on netflix")
    assert state == "dispatch"
    assert command == "play the tree body problem on netflix"
    assert wake is None


def test_stt_volume_percent_is_safe_direct_when_quiet(monkeypatch):
    from eli.perception.audio_stt import VoiceGate, _is_safe_direct

    monkeypatch.setattr(
        "eli.perception.audio_stt._eli_media_probably_audible", lambda: False
    )
    assert _is_safe_direct("volume 50%")
    gate = VoiceGate()
    state, command, _wake = gate.classify("volume 50%")
    assert state == "dispatch"
    assert command == "volume 50%"


def test_stt_safe_direct_requires_wake_when_media_playing(monkeypatch):
    from eli.perception.audio_stt import VoiceGate

    monkeypatch.setattr(
        "eli.perception.audio_stt._eli_media_probably_audible", lambda: True
    )
    gate = VoiceGate()
    state, command, _wake = gate.classify("pause")
    assert state == "ignore_unarmed"
    assert command is None
    gate.classify("computer")
    state, command, _wake = gate.classify("pause")
    assert state == "dispatch"
    assert command == "pause"


def test_stt_mishear_volume_down_alias():
    from eli.perception.audio_stt import _eli_fast_command_alias

    assert _eli_fast_command_alias("find him down") == "volume down"


def test_stt_preserves_punctuation_for_chat_display():
    from eli.perception.audio_stt import _collapse_repeated_phrase

    raw = "what time is it? really!"
    display = _collapse_repeated_phrase(raw, strip_punctuation=False)
    route = _collapse_repeated_phrase(raw, strip_punctuation=True)
    assert "?" in display and "!" in display
    assert "?" not in route and "!" not in route


def test_news_relevance_filter_does_not_return_unrelated_hackernews(tmp_path):
    from eli.tools.news import news_fetcher

    db = tmp_path / "news.sqlite3"
    with patch.object(news_fetcher, "_get_db", lambda: db):
        fetcher = news_fetcher.NewsFetcher()
        fetcher._store([
            {
                "source": "HackerNews",
                "title": "Ghostty is leaving GitHub",
                "url": "https://example.test/hn",
                "summary": "Developer tooling story",
                "category": "tech",
            },
            {
                "source": "Physics World",
                "title": "Quantum sensor improves dark matter search",
                "url": "https://example.test/physics",
                "summary": "Particle physics researchers report a new detector result.",
                "category": "physics",
            },
        ])

        hits = fetcher.get_relevant("physics", limit=5)
    assert hits
    assert all("HackerNews" not in h["source"] for h in hits)
    assert any("Quantum sensor" in h["title"] for h in hits)


def test_agent_bus_preserves_failed_direct_media_result():
    from eli.cognition import agent_bus
    from eli.execution import executor_enhanced

    def fake_execute(action, args=None):
        return {
            "ok": False,
            "action": action,
            "error": "No media player running",
            "content": "No media player running",
            "response": "No media player running",
        }

    with patch.object(executor_enhanced, "execute", fake_execute), \
            patch.object(agent_bus, "_ALL_AGENTS", [agent_bus.SystemAgent()]):
        bus = agent_bus.AgentBus(max_workers=1)
        try:
            result = bus.dispatch(
                "play",
                {"action": "PLAY_MEDIA", "args": {}, "confidence": 0.88},
                session_id="test",
                user_id="test",
            )
        finally:
            bus.shutdown()

    assert result.action_result is not None
    assert result.action_result["ok"] is False
    assert result.action_result["response"] == "No media player running"


def test_news_fetch_is_verbatim_even_in_nonquick_mode():
    # The executor builds a complete briefing with source tags. Compact synthesis
    # in non-Quick stripped citations and collapsed depth (live dry-run, 2026-08-29).
    briefing = (
        "SiFive unveiled its first server platform [HackerNews — 25 Aug]. "
        "GLM-5.3 is now open-source [HackerNews — 28 Aug]."
    )
    with ExitStack() as stack:
        eng = _prepare_engine_for_synthesis_test(
            stack,
            "NEWS_FETCH",
            {
                "ok": True,
                "action": "NEWS_FETCH",
                "content": briefing,
                "response": briefing,
                "meta": {"response_mode": "news_briefing"},
            },
        )

        def _no_synth(*_a, **_k):
            raise AssertionError("NEWS_FETCH must not be synthesized")

        eng._synthesize_answer = _no_synth
        eng._compact_grounded_synthesis = _no_synth
        eng._run_chat_reasoning_loop = _no_synth

        result = eng.process(
            "what's the latest news in physics",
            reasoning_mode="chain_of_thought",
        )

    assert isinstance(result, dict)
    assert result.get("content") == briefing
    assert "[HackerNews" in result.get("content", "")


def test_control_action_result_uses_full_pipeline_in_nonquick_mode():
    with ExitStack() as stack:
        eng = _prepare_engine_for_synthesis_test(
            stack,
            "RUNTIME_AUDIT",
            {
                "ok": True,
                "action": "RUNTIME_AUDIT",
                "content": "Runtime audit evidence: imports were checked.",
                "response": "Runtime audit evidence: imports were checked.",
            },
        )
        eng._run_chat_reasoning_loop = lambda **_k: {
            "response": "I checked the runtime audit evidence: imports were checked.",
            "score": 0.91,
            "threshold": 0.7,
            "clarified": False,
        }

        result = eng.process("run a full runtime audit", reasoning_mode="chain_of_thought")

    content = result.get("content") if isinstance(result, dict) else result
    assert content == "I checked the runtime audit evidence: imports were checked."


def test_explain_memory_runtime_verbatim_in_quick_synthesised_in_nonquick():
    # 2026-06-08 (user-requested): EXPLAIN_MEMORY_RUNTIME returns the grounded report
    # VERBATIM in quick mode (fast deterministic dump) but SYNTHESISES it into a
    # persona-bound answer in non-quick modes (blueprint intent: gather-then-summarise,
    # never a raw dump — and never the same raw dump for two different questions). The
    # 2026-06-06 phantom-DB/miscount corruption is now guarded by the hardened
    # evidence-only contract in _compact_grounded_synthesis (every number/path/table/DB
    # quoted exactly from evidence), not by a blanket verbatim-in-all-modes rule.
    grounded = (
        "Memory runtime:\n- user_db: .../user.sqlite3\n- agent_db: .../agent.sqlite3\n"
        "SQLite tables observed live: conversation_turns(374), memories(156)..."
    )
    _payload = {
        "ok": True, "action": "EXPLAIN_MEMORY_RUNTIME",
        "content": grounded, "response": grounded,
        "evidence_source": "memory_runtime_sanitized",
    }

    # Quick mode → verbatim dump; synthesis must NOT be invoked.
    with ExitStack() as stack:
        eng = _prepare_engine_for_synthesis_test(stack, "EXPLAIN_MEMORY_RUNTIME", dict(_payload))

        def _no_synth(*_a, **_k):
            raise AssertionError("quick mode must not synthesise EXPLAIN_MEMORY_RUNTIME")

        eng._synthesize_answer = _no_synth
        eng._compact_grounded_synthesis = _no_synth
        result_q = eng.process(
            "tell me exactly how your memory works — files, folders, processes",
            reasoning_mode="quick",
        )
    # Quick returns the deterministic dump directly (str or dict) and never
    # reaches synthesis (the _no_synth mocks would have raised). Grounded, no phantom.
    _content_q = result_q if isinstance(result_q, str) else result_q.get("content", "")
    assert _content_q and "memory.sqlite3" not in _content_q

    # Non-quick mode → the grounded evidence IS synthesised (not dumped raw).
    with ExitStack() as stack:
        eng = _prepare_engine_for_synthesis_test(stack, "EXPLAIN_MEMORY_RUNTIME", dict(_payload))
        _called = {"synth": False}

        def _synth(*_a, **_k):
            _called["synth"] = True
            return "I run on two SQLite stores: user.sqlite3 and agent.sqlite3."

        eng._compact_grounded_synthesis = _synth
        result_n = eng.process(
            "tell me exactly how your memory works — files, folders, processes",
            reasoning_mode="chain_of_thought",
        )
    assert _called["synth"], "non-quick must synthesise the introspection evidence, not dump it verbatim"
    _content_n = result_n if isinstance(result_n, str) else result_n.get("content", "")
    assert "memory.sqlite3" not in _content_n  # no phantom DB


def test_memory_runtime_report_is_live_derived_not_hardcoded_prose():
    # #5/Option 4 (user-requested, 2026-06-06): every claim about ELI's own
    # internals must be re-derived live each call (it can add/remove its own DBs,
    # tables and modules), never hardcoded prose. The formatter must render from
    # the report's live fields (db_files / fts_tables / kg / mechanisms), so a
    # synthetic report with a NEW db + an unusual FTS table + a MISSING module is
    # reflected faithfully — proving it is data-driven, not a fixed description.
    from eli.execution.executor_enhanced import _format_memory_runtime
    report = {
        "ok": True,
        "paths": {"active_db": "/x/user.sqlite3", "user_db": "/x/user.sqlite3",
                  "agent_db": "/x/agent.sqlite3", "memory_db": "/x/user.sqlite3"},
        "status": {"memory_entries": 5, "conversation_turns": 9, "db_path": "/x/user.sqlite3"},
        "schema": {"user_db": {"memories": 5, "memories_fts": 5, "brand_new_table": 1}},
        "db_files": [
            {"name": "user.sqlite3", "path": "/x/user.sqlite3", "size_mb": 1.0,
             "tables": 3, "table_names": ["memories", "memories_fts", "brand_new_table"]},
            {"name": "future_store.sqlite3", "path": "/x/future_store.sqlite3", "size_mb": 0.1,
             "tables": 1, "table_names": ["new_thing", "new_thing_fts"]},
        ],
        "fts_tables": ["memories_fts", "new_thing_fts"],
        "kg": {"entities": 42, "relations": 7, "present": True},
        "mechanisms": {
            "hyde": {"path": "eli/cognition/hyde.py", "present": True},
            "orchestrator": {"path": "eli/cognition/orchestrator.py", "present": True},
            "agent_bus": {"path": "eli/cognition/agent_bus.py", "present": True},
            "vector_store_faiss": {"path": "eli/memory/vector_store.py", "present": True},
            "knowledge_graph": {"path": "eli/memory/knowledge_graph.py", "present": True},
            "plan_graph_dag": {"path": "eli/coding/plan_graph.py", "present": False},
        },
        "vector_status": {"faiss_available": True, "ntotal": 5,
                          "index_path": "/x/index.faiss", "embedding_model": "/x/nomic.gguf"},
        "name_guess": "", "identity_hits": [], "recent_turn_count": 3,
    }
    out = _format_memory_runtime(report)
    # No hardcoded-prose leftovers.
    assert "the four physical databases" not in out
    assert "conversation_turns_fts" not in out  # was a hardcoded hedge; now live-only
    # Live store count + a brand-new DB that no static description could know.
    assert "2 physical SQLite file(s)" in out
    assert "future_store.sqlite3" in out
    assert "brand_new_table" in out
    # Live FTS5 set + live KG counts.
    assert "new_thing_fts" in out
    assert "42 entities, 7 relations" in out
    # A MISSING module is reported as missing, not silently claimed present.
    assert "plan_graph_dag=missing" in out
    assert "hyde=present" in out


def test_examine_code_is_verbatim_even_in_nonquick_mode():
    # The code-examiner tiered report is grounded fact (real syntax/import/lint
    # findings). Like EXPLAIN_MEMORY_RUNTIME it must surface verbatim in every
    # reasoning mode — a weak model re-narrating it would drop/invent findings.
    report = (
        "Examined 1 file(s): eli/foo.py\n\n"
        "Tier 1 — high confidence (syntax / import) — these are real:\n"
        "  - [eli/foo.py (line 3)] SyntaxError: invalid syntax  (conf 0.95)"
    )
    with ExitStack() as stack:
        eng = _prepare_engine_for_synthesis_test(
            stack,
            "EXAMINE_CODE",
            {"ok": True, "action": "EXAMINE_CODE", "content": report,
             "response": report, "evidence_source": "code_examiner"},
        )

        def _no_synth(*_a, **_k):
            raise AssertionError("EXAMINE_CODE must not be synthesized")

        eng._synthesize_answer = _no_synth
        eng._compact_grounded_synthesis = _no_synth
        eng._run_chat_reasoning_loop = _no_synth

        result = eng.process("examine eli/foo.py for errors",
                             reasoning_mode="chain_of_thought")

    assert isinstance(result, dict)
    assert result.get("content") == report


def test_runtime_status_quick_is_direct_nonquick_uses_full_pipeline():
    """Spec: Quick mode may return deterministic live runtime evidence directly.
    Non-Quick modes must run the full cognition pipeline and synthesize via the
    LLM — they must never return executor/evidence packets verbatim. Under test
    mode (no GGUF loaded), non-Quick correctly fails closed rather than leaking
    raw telemetry; the assertion validates the V19 surface contract, not the
    synthesized content (which can only be checked with a live model).
    """
    from eli.kernel.engine import CognitiveEngine

    def surface_text(value):
        if isinstance(value, dict):
            return (
                value.get("content")
                or value.get("response")
                or value.get("text")
                or str(value)
            )
        return str(value)

    quick_engine = CognitiveEngine()
    quick_result = quick_engine.process(
        "Who are you and what are you actually running on right now — model, context size, GPU layers, everything.",
        reasoning_mode="quick",
    )
    quick_text = surface_text(quick_result)
    assert "ELI" in quick_text
    assert (
        "runtime_truth_evidence" in quick_text
        or "Runtime status" in quick_text
        or "Running model:" in quick_text
        or "effective ctx=" in quick_text
    )

    nonquick_engine = CognitiveEngine()
    nonquick_result = nonquick_engine.process(
        "Who are you and what are you actually running on right now — model, context size, GPU layers, everything.",
        reasoning_mode="constitutional_ai",
    )

    # V19 contract: non-Quick is a structured RUNTIME_STATUS dict, never raw evidence.
    assert isinstance(nonquick_result, dict)
    assert nonquick_result.get("action") == "RUNTIME_STATUS"

    source = str(nonquick_result.get("source") or "")
    assert source.startswith("runtime_status_nonquick_full_pipeline"), (
        f"non-Quick must take the V19 full-pipeline path; got source={source!r}"
    )

    # Must not be the legacy V8 raw-evidence surface.
    assert nonquick_result.get("evidence_source") != "runtime_status_grounded_dynamic_evidence_v8"

    report = nonquick_result.get("report") or {}
    assert report.get("quick_direct_allowed") is False
    assert report.get("direct_telemetry_returned") is False

    # Under live GGUF, synthesis_validated should be True and content should mention
    # runtime terms. Under test mode (no model loaded), synthesis fails closed and
    # synthesis_validated is False — both states are spec-compliant.
    if report.get("synthesis_validated") is True:
        synthesized = surface_text(nonquick_result).lower()
        runtime_terms = ("model", "context", "gpu", "provider", "runtime")
        assert sum(1 for t in runtime_terms if t in synthesized) >= 3, (
            f"synthesized non-Quick text missing runtime terms: {synthesized[:200]!r}"
        )

def test_gguf_stream_keeps_global_llm_lock_during_iteration():
    from eli.cognition import gguf_inference

    owns_lock = getattr(gguf_inference._LLM_CALL_LOCK, "_is_owned", None)
    if owns_lock is None:
        pytest.skip("RLock ownership introspection unavailable")

    observed = []

    def fake_llm(*_args, **kwargs):
        assert kwargs["stream"] is True

        def chunks():
            observed.append(bool(owns_lock()))
            yield {"choices": [{"text": "ok"}]}

        return chunks()

    stream = gguf_inference._safe_invoke_llm(
        fake_llm,
        "prompt",
        temperature=0.0,
        max_tokens=16,
        top_p=1.0,
        top_k=40,
        repeat_penalty=1.0,
        stop=[],
        stream=True,
        grammar=None,
    )

    assert observed == []
    assert [chunk["choices"][0]["text"] for chunk in stream] == ["ok"]
    assert observed == [True]
    assert owns_lock() is False


def test_go_deeper_after_a_briefing_is_not_taken_by_the_generic_follow_up_rule():
    """'go deeper on the sea wall vote' after a briefing went to chat through the router's
    'go deeper' rule (0.92 confidence) and the model, without the story, called it invented."""
    import time
    from eli.kernel.engine import _try_news_topic_deepen_reroute

    user = "go deeper on the sea wall vote"
    action, args, intent = _try_news_topic_deepen_reroute(
        user, "CHAT", {"message": user},
        {"action": "CHAT", "confidence": 0.92, "meta": {"matched_by": "eli.followup.identity_depth"}},
        {"action": "NEWS_FETCH", "ts": time.time()},
    )
    assert action == "NEWS_FETCH"
    assert "sea wall" in (args.get("topic") or "")


def test_live_media_question_routes_to_now_playing_even_when_wrapped():
    """A question about the live session reads NOW_PLAYING, not a guess from history — even when
    wrapped in a longer sentence. Observed live (v2.5.27): 'do you know what i am watching now?' and
    'can you check what i am watching, now?' fell to chat.long_question_guard and ELI claimed it was
    blind, while the bare 'what am i watching?' worked. Declarative remarks stay chat."""
    for q in [
        "do you know what i am watching now? and we can get to the project later",
        "you are forgetting the other films. Can you not check what i am watching, now?",
        "what am i watching?",
        "what's playing?",
        "do you know what i'm listening to",
    ]:
        assert route(q)["action"] == "NOW_PLAYING", f"expected NOW_PLAYING for {q!r}"

    # A declarative remark (no request lead) and the calendar must NOT be grabbed as now-playing.
    for q in ["see, you can see what i am watching", "it's okay, you can see what i'm watching"]:
        assert route(q)["action"] != "NOW_PLAYING", f"declarative wrongly routed: {q!r}"
    assert route("what's on my calendar today?")["action"] != "NOW_PLAYING"


def test_a_clarification_question_with_by_does_not_play_music():
    """'then what did you mean by the first message?' is a question to ELI, not '<song> by <artist>'.
    Live (v2.5.28): the leading 'then' slipped past the implied-song opener guard and 'by' matched, so
    ELI played (and crashed) Spotify with a spotify:search of the whole sentence."""
    for q in [
        "then what did you mean by the first message?",
        "so what do you mean by the second one",
        "wait, what did you mean by that",
        "why did you say that by the way",
    ]:
        assert route(q)["action"] != "PLAY_MEDIA", f"clarification wrongly played music: {q!r}"

    # Real "<song> by <artist>" still plays — including titles that contain 'you mean' / 'what you'.
    for q in [
        "bohemian rhapsody by queen",
        "you mean everything to me by neil sedaka",
        "baby what you want me to do by jimmy reed",
    ]:
        assert route(q)["action"] == "PLAY_MEDIA", f"real song wrongly blocked: {q!r}"


@pytest.mark.parametrize("said", ["well, that is what's new with me", "here's what's new", "this is what's new",
                                  "what's new with you?", "guess what's new", "what's new with me"])
def test_whats_new_said_or_aimed_at_a_person_is_not_the_news(said):
    """Live (2.5.29): ELI asked what was new with the user, was shown what was playing, and the reply saying
    that was what's new got three headlines. "What's new" is the news only asked about the world."""
    assert route(said)["action"] != "NEWS_FETCH"


@pytest.mark.parametrize("asked", ["what's new?", "whats new", "what's new in the world?", "what's new today",
                                   "what's the news", "any news?", "latest news", "headlines please"])
def test_asking_for_the_news_still_gets_it(asked):
    assert route(asked)["action"] == "NEWS_FETCH"


@pytest.mark.parametrize("said", ["seems the kettle is working hard today, who is that by the way?",
                                  "who is that by the way", "what did you mean by that"])
def test_a_question_or_by_the_way_is_not_a_song_request(said):
    """A question with "by the way" in it played a track called "...who is that" by "the way"."""
    assert route(said)["action"] != "PLAY_MEDIA", said


@pytest.mark.parametrize("said", ["bohemian rhapsody by queen", "by the way by red hot chili peppers"])
def test_a_title_by_an_artist_still_plays(said):
    assert route(said)["action"] == "PLAY_MEDIA", said
