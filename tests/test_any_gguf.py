"""Any GGUF a person downloads: nothing here depends on what family or file name it has."""
from __future__ import annotations

import struct
import threading
import types

import pytest

from eli.cognition import chat_template as ct, model_output_tokens as mot
from eli.core import gguf_sizes as gs


def _string(s):
    b = s.encode()
    return struct.pack("<Q", len(b)) + b


def _gguf(path, meta, tensors=()):
    out = b"GGUF" + struct.pack("<I", 3) + struct.pack("<Q", len(tensors)) + struct.pack("<Q", len(meta))
    for k, v in meta.items():
        out += _string(k)
        out += struct.pack("<I", 4) + struct.pack("<I", v) if isinstance(v, int) else struct.pack("<I", 8) + _string(v)
    offset = 0
    for name, size in tensors:
        out += _string(name) + struct.pack("<I", 1) + struct.pack("<Q", size) + struct.pack("<I", 0) + struct.pack("<Q", offset)
        offset += size
    out += b"\0" * (-len(out) % 32) + b"\0" * offset
    path.write_bytes(out)
    return path


@pytest.mark.parametrize("source, folded, parts", [
    # ignores a system turn without a word, as several public models do
    ("{% for m in messages %}{% if m['role'] == 'user' %}<u>{{ m['content'] }}</u>{% endif %}{% endfor %}<a>", True, False),
    # refuses one
    ("{% for m in messages %}{% if m['role'] == 'system' %}{{ raise_exception('no system') }}{% endif %}"
     "<u>{{ m['content'] }}</u>{% endfor %}<a>", True, False),
    # keeps one
    ("{% for m in messages %}<{{ m['role'] }}>{{ m['content'] }}{% endfor %}<a>", False, False),
    # reads content as parts
    ("{% for m in messages %}<{{ m['role'] }}>{{ m['content'][0].get('text') }}{% endfor %}<a>", False, True),
    # tests for tools
    ("{% if tools is none %}{% else %}{% for t in tools %}{{ t }}{% endfor %}{% endif %}"
     "{% for m in messages %}<{{ m['role'] }}>{{ m['content'] }}{% endfor %}<a>", False, False),
])
def test_whatever_form_a_template_takes_both_voices_reach_the_model(source, folded, parts):
    tpl = ct._discover(source, "", "")
    assert (tpl.folds_system, tpl.content_parts) == (folded, parts)
    prompt = ct.render_prompt(tpl, "SYSTEM WORDS", "USER WORDS", think=None)
    assert "SYSTEM WORDS" in prompt and "USER WORDS" in prompt


@pytest.mark.parametrize("source", ["vicuna", "ChatGLM4", "{% if false %}{{ messages }}{% endif %}"])
def test_a_name_in_the_template_field_is_no_template(source):
    assert ct._discover(source, "", "") is None


def test_the_models_own_control_tokens_never_reach_the_reply():
    class Model:
        def token_get_attr(self, token):
            return (1 << 3) if token in (1, 2) else 0

        def token_get_text(self, token):
            return {1: b"<|new_family_end|>", 2: b"<s>", 3: b"hello"}.get(token, b"")

    class Llm:
        _model = Model()

        def n_vocab(self):
            return 4

    mot.learn_control_tokens(Llm())
    try:
        assert mot.strip_special_tokens("hello<|new_family_end|>") == "hello"
    finally:
        mot._LOADED_MODEL_TOKENS = ()


def test_a_split_model_is_one_model_of_all_its_parts(tmp_path):
    first = _gguf(tmp_path / "m-00001-of-00002.gguf", {"general.architecture": "newarch", "newarch.block_count": 2},
                  [("blk.0.attn.weight", 64), ("token_embd.weight", 32)])
    later = _gguf(tmp_path / "m-00002-of-00002.gguf", {}, [("blk.1.ffn_up_exps.weight", 640), ("output.weight", 32)])
    assert gs.model_parts(later) == [first, later] and gs.first_part(later) == first
    assert gs.is_later_part(later) and not gs.is_later_part(first)
    assert gs.model_bytes(first) == first.stat().st_size + later.stat().st_size
    w = gs.weights(first)
    assert w.experts_total and w.blocks == 2


def test_a_missing_part_is_named(tmp_path):
    first = _gguf(tmp_path / "m-00001-of-00002.gguf", {"general.architecture": "x"})
    assert gs.missing_parts(first) == ["m-00002-of-00002.gguf"]
    assert gs.missing_parts(tmp_path / "plain.gguf") == ["plain.gguf"]


def test_the_chooser_lists_a_split_model_once_at_its_whole_size(tmp_path):
    from eli.core.hardware_profile import discover_models
    meta = {"general.architecture": "newarch", "tokenizer.ggml.model": "gpt2"}
    first = _gguf(tmp_path / "m-00001-of-00002.gguf", meta)
    later = _gguf(tmp_path / "m-00002-of-00002.gguf", {})
    found = discover_models(models_dir=tmp_path)
    assert [f["name"] for f in found] == [first.name]
    assert found[0]["size_bytes"] == first.stat().st_size + later.stat().st_size


def test_a_big_endian_file_is_not_read_as_garbage(tmp_path):
    path = tmp_path / "be.gguf"
    path.write_bytes(b"GGUF" + struct.pack(">I", 3) + b"\0" * 64)
    assert gs._read_header(str(path)) is None


def test_only_a_language_model_is_a_chat_model(tmp_path):
    from eli.cognition.model_load_diagnostics import not_a_chat_model
    image = _gguf(tmp_path / "picture.gguf", {"general.architecture": "flux"})
    assert "no tokenizer" in not_a_chat_model(image)
    chat = _gguf(tmp_path / "anything.gguf", {"general.architecture": "brandnew", "tokenizer.ggml.model": "gpt2"})
    assert not_a_chat_model(chat) == ""


def test_a_model_in_the_format_before_gguf_is_named_so_not_called_broken(tmp_path):
    """A GGML file (llama.cpp's format before GGUF) was "not a valid GGUF — the download is truncated or corrupt":
    it is whole, only old. The check before loading and the reading of a failed load name it and say how to get a
    GGUF of it."""
    from eli.cognition import model_load_diagnostics as mld
    old = tmp_path / "old-model.bin"
    old.write_bytes(struct.pack("<I", 0x67676A74) + b"\0" * 64)        # ggjt, as llama.cpp wrote it
    said = mld.preflight_gguf_model(old)
    assert said and "GGML" in said and "corrupt" not in said and "convert" in said
    assert mld.explain_load_failure(ValueError("x"), ["invalid magic number"], old) == said
    assert mld.old_ggml_message(_gguf(tmp_path / "chat.gguf", {"general.architecture": "llama",
                                                               "tokenizer.ggml.model": "gpt2"})) == ""


def test_a_file_that_is_not_a_language_model_is_named_by_its_own_metadata_before_llama_cpp_sees_it(tmp_path):
    """v2.5.43 took a video model (ltxv) and a speech model (haru) to llama.cpp, answered "a newer llama.cpp may
    run it", and the start-up window's preview failed on "'NoneType' object has no attribute 'describe'". What the
    file is comes from the file itself, whatever it is called, and is said before anything is loaded."""
    from eli.cognition import model_load_diagnostics as mld
    video = _gguf(tmp_path / "v.gguf", {"general.architecture": "newvid",
                                        "config": '{"transformer": {"_class_name": "SomeTransformer3DModel"}}'})
    speech = _gguf(tmp_path / "s.gguf", {"general.architecture": "newtalk", "newtalk.codec.latent_dim": 8,
                                         "newtalk.sample_rate": 24000})
    classifier = _gguf(tmp_path / "c.gguf", {"general.architecture": "newbert", "tokenizer.ggml.model": "gpt2",
                                             "newbert.classifier.pooling_type": 1})
    assert mld.not_a_chat_model(video).startswith("a video model")
    assert mld.not_a_chat_model(speech).startswith("a speech or audio model")
    assert "pools its output" in mld.not_a_chat_model(classifier)
    for f in (video, speech, classifier):
        said = mld.preflight_gguf_model(f)
        assert said and f.name in said and "newer llama.cpp" not in said
    from eli.gui.panels import startup
    shown = []
    preview = startup._PlanPreviewThread(1, str(video), {})
    preview.finished_result.connect(lambda _g, text: shown.append(text))
    preview.run()                       # on this thread: the signal reaches the list directly
    assert shown and shown[0].startswith(video.name) and "NoneType" not in shown[0]


def test_a_projector_is_told_by_its_metadata_and_paired_whatever_it_is_called(tmp_path, monkeypatch):
    from eli.perception import vision
    proj = _gguf(tmp_path / "vision-weights.gguf", {"general.architecture": "clip", "clip.has_vision_encoder": 1})
    base = _gguf(tmp_path / "some-model.gguf", {"general.architecture": "newvl", "tokenizer.ggml.model": "gpt2"})
    assert vision._is_projector(proj) and not vision._is_projector(base)
    assert [(b, p) for b, p, _ in vision._discover_vl_pairs(tmp_path)] == [(base, proj)]


def test_vision_uses_the_handler_that_reads_the_models_own_template():
    from eli.perception import vision
    pytest.importorskip("llama_cpp.llama_chat_format")
    assert vision._resolve_handler_class("/x/brand-new-model.gguf")[1] == "MTMDChatHandler"
    assert vision._resolve_handler_class("/x/m.gguf", "Llava15ChatHandler")[1] == "Llava15ChatHandler"


def test_a_split_model_with_a_part_missing_says_which(tmp_path):
    from eli.cognition.model_load_diagnostics import explain_load_failure
    first = _gguf(tmp_path / "m-00001-of-00002.gguf", {"general.architecture": "x"})
    assert "m-00002-of-00002.gguf" in explain_load_failure(RuntimeError("failed"), [], first)


def test_a_model_that_picks_badly_does_not_choose_actions(tmp_path, monkeypatch):
    from eli.cognition import action_trust as at
    monkeypatch.setattr(at, "_record_path", lambda: tmp_path / "trust.json")
    monkeypatch.setattr(at, "_model_key", lambda: "some-model|1")
    bad = at.measure(lambda text: {"action": "GET_WEATHER"})
    assert bad["trusted"] is False


def test_a_model_that_picks_well_does(tmp_path, monkeypatch):
    from eli.cognition import action_trust as at
    monkeypatch.setattr(at, "_record_path", lambda: tmp_path / "trust.json")
    monkeypatch.setattr(at, "_model_key", lambda: "some-model|1")
    answers = dict((t, a[0]) for t, a in at._COMMANDS)
    assert at.measure(lambda text: {"action": answers.get(text, "CHAT")})["trusted"] is True
    assert at._records()["some-model|1"]["trusted"] is True


def test_one_wrong_action_on_plain_talk_is_enough(tmp_path, monkeypatch):
    from eli.cognition import action_trust as at
    monkeypatch.setattr(at, "_record_path", lambda: tmp_path / "trust.json")
    monkeypatch.setattr(at, "_model_key", lambda: "some-model|1")
    answers = dict((t, a[0]) for t, a in at._COMMANDS)
    answers[at._TALK[0]] = "CLOSE_APP"
    assert at.measure(lambda text: {"action": answers.get(text, "CHAT")})["trusted"] is False


def test_nothing_is_asked_of_a_model_that_has_been_asked(tmp_path, monkeypatch):
    from eli.cognition import action_trust as at, gguf_inference
    monkeypatch.setattr(at, "_record_path", lambda: tmp_path / "trust.json")
    monkeypatch.setattr(at, "_model_key", lambda: "some-model|1")
    monkeypatch.setattr(gguf_inference, "is_loaded", lambda: True)
    monkeypatch.delenv("ELI_MODEL_CHOOSES_ACTIONS", raising=False)
    (tmp_path / "trust.json").write_text('{"some-model|1": {"trusted": false}}')
    assert at.may_choose_actions() is False
    (tmp_path / "trust.json").write_text('{"some-model|1": {"trusted": true}}')
    assert at.may_choose_actions() is True
    monkeypatch.setenv("ELI_MODEL_CHOOSES_ACTIONS", "0")
    assert at.may_choose_actions() is False


def test_a_model_that_could_not_answer_is_not_marked_down(tmp_path, monkeypatch):
    """A failed call reads as CHAT. Counted, a good model would be kept as one that cannot choose."""
    from eli.cognition import action_trust as at, gguf_inference, llm_intent
    monkeypatch.setattr(at, "_record_path", lambda: tmp_path / "trust.json")
    monkeypatch.setattr(at, "_model_key", lambda: "some-model|1")
    monkeypatch.setattr(gguf_inference, "is_loaded", lambda: True)
    monkeypatch.setattr(gguf_inference, "is_shutting_down", lambda: False)
    monkeypatch.setattr(gguf_inference, "chat_completion", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no")))
    monkeypatch.setattr(llm_intent, "_action_grammar", lambda *a: None, raising=False)
    with pytest.raises(at._NotAnswered):
        at.measure()
    assert not (tmp_path / "trust.json").exists()


def test_a_model_changed_during_the_questions_is_not_given_the_verdict(tmp_path, monkeypatch):
    from eli.cognition import action_trust as at, gguf_inference, llm_intent
    monkeypatch.setattr(at, "_record_path", lambda: tmp_path / "trust.json")
    keys = iter(["first|1"] + ["second|1"] * 50)
    monkeypatch.setattr(at, "_model_key", lambda: next(keys))
    monkeypatch.setattr(gguf_inference, "is_loaded", lambda: True)
    monkeypatch.setattr(gguf_inference, "is_shutting_down", lambda: False)
    monkeypatch.setattr(llm_intent, "parse_with_llm", lambda text: {"action": "CHAT", "meta": {}})
    with pytest.raises(at._NotAnswered):
        at.measure()
    assert not (tmp_path / "trust.json").exists()


class _Closes:
    closed = 0

    def __init__(self):
        self._ctx = types.SimpleNamespace(ctx=object())

    def close(self):
        self.closed += 1
        self._ctx.ctx = None


def test_a_load_that_finishes_behind_an_unload_closes_what_it_made(monkeypatch):
    from eli.cognition import gguf_inference as g
    made = _Closes()

    def load_while_it_is_unloaded(_request=None):
        g.unload_model()
        return made

    monkeypatch.setattr(g, "_llm", None)
    monkeypatch.setattr(g, "_load_model_now", load_while_it_is_unloaded)
    with pytest.raises(RuntimeError, match="unloaded while it was loading"):
        g.load_model(force_reload=True)
    assert made.closed == 1 and g._llm is None


def test_a_load_with_no_unload_hands_over_the_model(monkeypatch):
    from eli.cognition import gguf_inference as g
    made = _Closes()
    monkeypatch.setattr(g, "_llm", None)
    monkeypatch.setattr(g, "_load_model_now", lambda _request=None: made)
    assert g.load_model(force_reload=True) is made and g._llm is made and made.closed == 0
    monkeypatch.setattr(g, "_llm", None)


def test_an_unload_does_not_wait_for_a_load(monkeypatch):
    from eli.cognition import gguf_inference as g
    started, finish = threading.Event(), threading.Event()
    made = _Closes()

    def slow(_request=None):
        started.set()
        finish.wait(30)
        return made

    monkeypatch.setattr(g, "_llm", None)
    monkeypatch.setattr(g, "_load_model_now", slow)
    errors = []

    def loading():
        try:
            g.load_model(force_reload=True)
        except RuntimeError as err:
            errors.append(str(err))

    worker = threading.Thread(target=loading)
    worker.start()
    assert started.wait(30)
    done = threading.Event()
    threading.Thread(target=lambda: (g.unload_model(), done.set())).start()
    assert done.wait(10), "the unload waited for the load"
    finish.set()
    worker.join(30)
    assert errors and made.closed == 1


def test_no_load_starts_during_shutdown(monkeypatch):
    from eli.cognition import gguf_inference as g
    monkeypatch.setattr(g, "_llm", None)
    monkeypatch.setattr(g, "_load_model_now", lambda _request=None: pytest.fail("loaded during shutdown"))
    g.signal_shutdown()
    try:
        with pytest.raises(RuntimeError, match="shutting down"):
            g.load_model(force_reload=True)
    finally:
        g.clear_shutdown()


# ── who loads a model, and what a switch does first ─────────────────────────
# Background callers loaded the saved model on their own: one launch tried a file this llama.cpp
# cannot read five times with a traceback each, another loaded the saved model before the user had
# chosen. A switch planned the next model while the old one still filled the cards.

def test_only_the_users_own_action_loads_a_model(monkeypatch):
    from eli.cognition import gguf_inference as g
    from eli.core import load_plan
    from eli.kernel import request_context as rc
    made, loads = _Closes(), []
    monkeypatch.setattr(g, "_llm", None)
    monkeypatch.setattr(g, "_load_model_now", lambda _request=None: loads.append(1) or made)
    monkeypatch.setattr(g, "get_model_path", lambda: None)
    assert g.load_model() is None and loads == [], "outside a turn: a daemon, intent parsing at launch"
    assert "only the user's own action" in g.get_last_error()
    token = rc.turn_facts_var.set({})
    try:
        g.set_background_inference(True)
        try:
            assert g.load_model() is None and loads == [], "background work inside a turn's context"
        finally:
            g.set_background_inference(False)
        load_plan.set_choice_pending(True)
        try:
            assert g.load_model() is None and loads == [], "the user is choosing in the start-up window"
        finally:
            load_plan.set_choice_pending(False)
        assert g.load_model() is made and loads == [1], "the user's own message"
    finally:
        rc.turn_facts_var.reset(token)
    monkeypatch.setattr(g, "_llm", None)
    assert g.load_model(force_reload=True) is made and loads == [1, 1], "a Load, a settings change"
    monkeypatch.setattr(g, "_llm", None)
    with g.loads_allowed():
        assert g.load_model() is made and loads == [1, 1, 1], "the operator starting a server or terminal"
    monkeypatch.setattr(g, "_llm", None)


def test_a_model_that_failed_is_not_tried_again_until_it_is_picked_again(monkeypatch, tmp_path):
    import os
    from eli.cognition import gguf_inference as g
    from eli.cognition.model_load_diagnostics import ModelLoadError
    from eli.core.load_plan import Request
    from eli.kernel import request_context as rc
    model = tmp_path / "new-arch.gguf"
    model.write_bytes(b"GGUF")
    tries = []

    def _fails(_request=None):
        tries.append(1)
        raise ModelLoadError("new-arch.gguf cannot run on this ELI")
    monkeypatch.setattr(g, "_llm", None)
    monkeypatch.setattr(g, "_FAILED_LOADS", {}, raising=False)
    monkeypatch.setattr(g, "_load_model_now", _fails)
    monkeypatch.setattr(g, "get_model_path", lambda: model)
    token = rc.turn_facts_var.set({})
    try:
        with pytest.raises(ModelLoadError):
            g.load_model()
        assert g.load_model() is None and g.load_model() is None and len(tries) == 1
        assert "cannot run on this ELI" in g.get_last_error()
        with pytest.raises(ModelLoadError):
            g.load_model(request=Request(model_path=str(model)))         # the user picked it again
        assert len(tries) == 2 and g.load_model() is None and len(tries) == 2
        st = model.stat()
        os.utime(model, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))   # a new copy of the file
        with pytest.raises(ModelLoadError):
            g.load_model()
        assert len(tries) == 3
    finally:
        rc.turn_facts_var.reset(token)


def _a_call_on(g, model, *, background: bool):
    """A long generation on `model`, one token at a time, each asking whether to stop."""
    import time
    inside, stopped = threading.Event(), threading.Event()

    def _run():
        g.set_background_inference(background)
        try:
            with g._LLM_CALL_LOCK:
                inside.set()
                for _ in range(3000):
                    if g._should_abort_generation(background):
                        stopped.set()
                        return
                    time.sleep(0.01)
        finally:
            g.set_background_inference(False)
    worker = threading.Thread(target=_run, daemon=True)
    worker.start()
    assert inside.wait(10)
    return worker, stopped


@pytest.mark.parametrize("background", [True, False])
def test_letting_go_of_a_model_stops_its_calls_instead_of_waiting(monkeypatch, background):
    import time
    from eli.cognition import gguf_inference as g
    old = _Closes()
    monkeypatch.setattr(g, "_llm", old)
    monkeypatch.setitem(g._SAVED_STATES, ("prefix",), {"state": b""})
    worker, stopped = _a_call_on(g, old, background=background)
    unloads, t0 = g._unloads, time.monotonic()
    g._let_go_of_model(count_as_unload=False)
    assert time.monotonic() - t0 < 10 and stopped.is_set(), "the call stopped; it was not waited for"
    worker.join(10)
    assert old.closed == 1 and g._llm is None and not g._SAVED_STATES
    assert g._unloads == unloads, "a switch's own release does not count as an unload"
    assert not g._should_abort_generation(background), "the next model's calls are not stopped"


def test_a_switch_closes_the_old_model_before_it_plans_the_next(monkeypatch, tmp_path):
    """A switch dropped the old model's handle and planned the next at once: a call still running
    on the old one kept it on the cards, and the next model was planned with them full."""
    import eli.cognition.model_load_diagnostics as mld
    import eli.core.llama_cpu_compat as lcc
    from eli.cognition import gguf_inference as g
    from eli.core import load_plan
    from eli.core.load_plan import Request
    model = tmp_path / "next.gguf"
    model.write_bytes(b"GGUF")
    old = _Closes()
    monkeypatch.setattr(g, "_llm", old)
    monkeypatch.setattr(g, "_load_runtime_settings", lambda *a, **k: {})
    monkeypatch.setattr(mld, "preflight_gguf_model", lambda p: None)
    monkeypatch.setattr(lcc, "preflight_runtime", lambda: None)
    import eli.memory.vector_store as vs
    monkeypatch.setattr(vs, "get_vector_store", lambda *a, **k: None)
    seen = {}

    def _plan(req):
        seen.update(old_closed=old.closed, loaded=g._llm)
        raise RuntimeError("planned")
    monkeypatch.setattr(load_plan, "plan", _plan)
    with pytest.raises(RuntimeError, match="planned"):
        g._load_model_now(Request(model_path=str(model)))
    assert seen == {"old_closed": 1, "loaded": None}


def test_a_call_on_a_model_closed_since_is_refused_before_any_native_call():
    from eli.cognition import gguf_inference as g

    class _Model(_Closes):
        def __call__(self, *a, **k):
            pytest.fail("called native code on a closed model")

    model = _Model()
    model.close()
    with pytest.raises(RuntimeError, match="unloaded before this call"):
        g._safe_invoke_llm(model, "hello", temperature=0.1, max_tokens=8, top_p=1, top_k=1, repeat_penalty=1,
                           stop=[], stream=False, grammar=None)


def test_a_reply_that_reads_its_instructions_back_is_not_served():
    from eli.cognition import self_claims as sc
    from eli.kernel import request_context as rc
    token = rc.turn_facts_var.set({"user_input": "hello"})
    try:
        out = "".join(sc.gate_stream(["The field is soft. You always know the weekday and the date, never claim otherwise."],
                                     instructions="RULES: you always know the weekday and the date, never claim otherwise. Be kind."))
    finally:
        rc.turn_facts_var.reset(token)
    assert "weekday" not in out and "The field is soft" in out


def test_a_reply_stitched_from_its_prompt_or_telling_of_the_conversation_is_not_served():
    """Seen with v2.5.43 on small models: a reply made of the profile's fragments joined up ("User manages the
    model settings; User is named Sam; …"), one that narrated its prompt ("It appears you are asking for a
    response to the user's greeting. Keep in mind that ELI is designed to respond naturally"), and one that
    copied the conversation's record ("[20:19] You: …"). None was a line of the prompt word for word."""
    from eli.cognition import self_claims as sc
    prompt = ("User profile:\nUser manages the model settings and switches between models often.\n"
              "User prefers direct answers over long explanations.\nUser is named Sam.\n"
              "Respond naturally and with continuity, in your own voice.\n"
              "[20:19] You: tell me more about the garden plan\n")
    stitched = ("Sam: User manages the model settings and switches between models often; "
                "User prefers direct answers over long explanations.")
    narrated = "It appears you are asking for a response to the user's greeting."
    third = "Keep in mind that ELI is designed to respond naturally."
    record = '[20:19] You: "tell me more about the garden plan"'
    for reply in (stitched, narrated, third, record):
        check = sc._Check("", prompt)
        assert check.why(reply), reply
    # a reply in its own voice is untouched, and so is one the message asks for in those terms
    for reply, asked in (("Head's fine. The model is loaded and answering.", "how's the head?"),
                         ("The user guide is in the docs folder.", "where is the user guide?"),
                         ("At 20:19 you asked about the garden plan.", "what did I ask earlier?")):
        check = sc._Check("", prompt)
        check._asked = asked
        assert not check.why(reply), reply


def test_a_record_line_that_says_what_was_done_is_a_report_not_a_copied_transcript():
    from eli.cognition import self_claims as sc
    check = sc._Check("", "")
    assert not check.why("- [today 18:34] “what has been going on?” -> CHAT (quick, 1 s): ok")
    assert check.why("[today 20:21]") and check.why("[today 20:498657")


def test_a_template_that_refuses_to_think_less_still_answers():
    source = ("{% if enable_thinking is defined and not enable_thinking %}{{ raise_exception('no') }}{% endif %}"
              "{% for m in messages %}<{{ m['role'] }}>{{ m['content'] }}{% endfor %}<a>")
    tpl = ct._discover(source, "", "")
    assert "USER WORDS" in ct.render_prompt(tpl, "SYSTEM WORDS", "USER WORDS", think=False)


@pytest.mark.parametrize("text", [
    "I am here to help you. " * 80,
    " ".join(["date month year week start state data current online status sunday"] * 40),
    "\n".join(f"{i}. Item number {i} says the same thing again." for i in range(60)),
])
def test_a_reply_that_is_going_nowhere_is_told_from_a_long_one(text):
    from eli.cognition.gguf_inference import reads_as_runaway
    assert reads_as_runaway(text)


@pytest.mark.parametrize("text", [
    "\n".join(f"{i},{'fox owl seal hare wolf crab newt'.split()[i % 7]},{'oak elm ash fir yew'.split()[i % 5]},"
              f"{20 + i % 37},{(i * 37) % 100}.{i % 10}" for i in range(120)),
    "\n".join(f"    def test_add_{i}(self):\n        self.assertEqual(add({i}, {i * 7}), {i * 8})" for i in range(40)),
    "\n".join(f"def f{i}(x):\n    return x * {i} + {i * i}" for i in range(60)),
    "\n".join(f"| {i} | row {i} | {i * 3} |" for i in range(90)),
    "The ocean holds most of the water on Earth, and its currents move heat around. Winds push the surface. " * 2,
    "short",
])
def test_long_lists_code_and_prose_are_not_cut_off(text):
    from eli.cognition.gguf_inference import reads_as_runaway
    assert not reads_as_runaway(text[:3000])


def test_the_stop_reads_only_every_so_often_and_ends_a_runaway():
    from eli.cognition import gguf_inference as g

    class Llm:
        reads = 0

        def detokenize(self, ids):
            Llm.reads += 1
            return ("again and again " * 200).encode()

    stop = g._runaway_stop(Llm())
    results = [stop(list(range(600)), None) for _ in range(g._RUNAWAY_TOKENS)]
    assert results[-1] is True and not any(results[:-1]) and Llm.reads == 1


def test_the_folder_eli_models_dir_names_is_searched(tmp_path, monkeypatch):
    """Discovery looked only in the program's own models/: with the models in ELI_MODELS_DIR, a first
    start said no GGUF model was found."""
    from eli.core.hardware_profile import discover_models
    kept = tmp_path / "my-models"
    kept.mkdir()
    model = _gguf(kept / "chat.gguf", {"general.architecture": "newarch", "tokenizer.ggml.model": "gpt2"})
    monkeypatch.setenv("ELI_MODELS_DIR", str(kept))
    assert str(model.resolve()) in [f["path"] for f in discover_models()]


# A Qwen-style template: with thinking on, the prompt itself ends with the opener, and the reply starts inside it.
_OPENS_IN_PROMPT = (
    "{%- for m in messages -%}"
    "{%- if m.role == 'assistant' -%}<|im_start|>assistant\n"
    "{% if m.reasoning_content %}<think>\n{{ m.reasoning_content }}\n</think>\n\n{% endif %}{{ m.content }}<|im_end|>\n"
    "{%- else -%}<|im_start|>{{ m.role }}\n{{ m.content }}<|im_end|>\n{%- endif -%}"
    "{%- endfor -%}"
    "{%- if add_generation_prompt -%}<|im_start|>assistant\n"
    "{%- if enable_thinking is defined and not enable_thinking %}<think>\n\n</think>\n\n{% else %}<think>\n{% endif -%}"
    "{%- endif -%}")


def test_a_template_whose_prompt_opens_the_reasoning_has_its_markers_found_and_used():
    """With thinking on, Qwen4, MiniCPM5 and qwen35 fine-tunes end the prompt with "<think>": the markers were
    not found (the opener lies in the prompt, not before the reasoning), the closer is a control token left out
    of the text, and the reasoning reached the reply ("The user asks: ... 42.42")."""
    from eli.cognition import gguf_inference as gi
    tpl = ct._discover(_OPENS_IN_PROMPT, "", "")
    assert tpl.reasoning == ("<think>", "</think>")
    saved = ct._active
    ct._active = tpl
    try:
        thinking = ct.render_prompt(tpl, "SYS", "What is 17 plus 25?", think=True)
        assert gi._opened_by_prompt(thinking) == "<think>"
        assert gi._opened_by_prompt(ct.render_prompt(tpl, "SYS", "What is 17 plus 25?", think=False)) == ""
        reply = 'The user asks for a sum.\n\n42.</think>\n\n42'
        assert gi._clean_eli_output(gi._opened_by_prompt(thinking) + reply) == "42"
        pieces = [{"response": "<think>"}] + [{"response": p} for p in ("The user asks", " for a sum.", "</think>", "\n\n42")]
        assert "".join(c["response"] for c in gi._strip_think_stream(iter(pieces))).strip() == "42"
        # a reply that spent its whole budget reasoning shows nothing of it
        cut = [{"response": "<think>"}, {"response": "still working it out"}]
        assert "".join(c["response"] for c in gi._strip_think_stream(iter(cut))) == ""
    finally:
        ct._active = saved


def _calls(monkeypatch, pieces=("A", "B", "C"), usage=None):
    """_generate_legacy with the model call stood in for: a stream of these pieces, or one reply."""
    from eli.cognition import gguf_inference as g
    monkeypatch.setattr(g, "load_model", lambda *a, **k: object())
    monkeypatch.setattr(g, "_ctx_max_tokens", lambda *a, **k: 4096)
    monkeypatch.setattr(g, "_estimate_prompt_tokens", lambda *a, **k: 1200)
    monkeypatch.setattr(g, "_note_headroom", lambda: None)

    def invoke(llm, prompt, *, stream, **kw):
        if stream:
            return iter([{"choices": [{"text": p}]} for p in pieces])
        return {"choices": [{"text": "".join(pieces)}], "usage": usage or {"completion_tokens": len(pieces)}}
    monkeypatch.setattr(g, "_safe_invoke_llm", invoke)
    return g


def test_each_call_of_a_turn_notes_what_it_read_and_wrote(monkeypatch):
    """Asked why a reply took two minutes, ELI said retrieval took them (it took 248 ms): nothing on the
    turn said where the time went. Each call now notes its prompt and reply, timed."""
    from eli.kernel import request_context as rc
    g = _calls(monkeypatch)
    facts = {}
    token = rc.turn_facts_var.set(facts)
    try:
        assert "".join(c["response"] for c in g._generate_legacy("hi", system="s", max_tokens=64, stream=True)) == "ABC"
        list(g._generate_legacy("hi", system="s", max_tokens=64))
    finally:
        rc.turn_facts_var.reset(token)
    streamed, whole = facts["model_timing"]
    assert streamed["prompt_tokens"] == 1200 and streamed["generated"] == 3 and streamed["timed_by"] == "measured"
    assert streamed["prompt_s"] >= 0 and streamed["generation_s"] >= 0 and streamed["waited_s"] == 0
    assert whole["generated"] == 3 and "total_s" in whole        # one reply: reading and writing not told apart


def test_llama_cpps_own_counts_are_used_where_it_keeps_them(monkeypatch):
    from eli.cognition import gguf_inference as g
    counts = iter([(1000.0, 500.0, 300, 40), (117400.0, 58700.0, 11950, 451)])
    monkeypatch.setattr(g._CallTiming, "_counters", lambda self: next(counts))
    timing = g._CallTiming(object(), 11650, stream=True)
    timing.taken()
    timing.given_back()
    timing.started = timing.released - 180.0          # the call held the model for three minutes
    out = timing.finish()
    assert out["timed_by"] == "llama.cpp"
    assert (out["prompt_read"], out["prompt_s"]) == (11650, 116.4)
    assert (out["generated"], out["generation_s"]) == (412, 58.2)      # the first token comes from the prompt's pass


def test_counts_that_exceed_the_calls_own_time_are_not_its_own(monkeypatch):
    """The first call after a load on two cards: llama.cpp counted 118 s of reading in a call of 50 s,
    and that figure went to the turn's record, to ELI's account of its speed and to the batch planner."""
    from eli.cognition import gguf_inference as g
    counts = iter([(1000.0, 500.0, 300, 40), (119140.0, 3500.0, 12396, 125)])
    monkeypatch.setattr(g._CallTiming, "_counters", lambda self: next(counts))
    timing = g._CallTiming(object(), 11097, stream=True)
    timing.taken()
    timing.first = timing.started + 47.5
    timing.pieces = 85
    timing.given_back()
    timing.started, timing.first, timing.released = timing.released - 50.5, timing.released - 3.0, timing.released
    out = timing.finish()
    assert out["timed_by"] == "measured" and out["prompt_read"] == 11097
    assert out["prompt_s"] + out["generation_s"] <= 51


def test_only_the_calls_own_work_is_counted(monkeypatch):
    """The counts were read before the call asked for the model, and a background job that took it
    in between was counted as the call's own: a 12.6 s reply was recorded as 97 s of reading, and the
    batch planner sizes from these records. They are read while the call holds the model."""
    from eli.cognition import gguf_inference as g
    perf = {"now": (1000.0, 500.0, 300, 40)}
    held = []

    def counters(self):
        # held by this call: another thread cannot take the model lock (an RLock, with no locked())
        taken = []

        def probe():
            got = g._LLM_CALL_LOCK.acquire(blocking=False)
            taken.append(got)
            if got:
                g._LLM_CALL_LOCK.release()
        th = threading.Thread(target=probe)
        th.start()
        th.join()
        held.append(not taken[0])
        return perf["now"]
    monkeypatch.setattr(g._CallTiming, "_counters", counters)
    monkeypatch.setattr(g, "_fit_generation_budget", lambda llm, p, m: (p, m))
    monkeypatch.setattr(g, "is_background_inference", lambda: False)
    monkeypatch.setattr(g, "_make_stopping_criteria", lambda bg: None)
    monkeypatch.setattr(g, "_effective_ctx_limit", lambda llm: 4096)
    monkeypatch.setattr(g, "_estimate_prompt_tokens", lambda llm, p: 500)
    monkeypatch.setattr(g, "_resume_from_saved_state", lambda llm, p, create: "")

    def add(ms_read, ms_written, read, written):
        a, b, c, d = perf["now"]
        perf["now"] = (a + ms_read, b + ms_written, c + read, d + written)

    class _Llm:
        _ctx = types.SimpleNamespace(ctx=object())
        n_batch = 256

        def n_ctx(self):
            return 4096

        def __call__(self, prompt, **kw):
            add(2000.0, 3000.0, 500, 60)                # this call: 500 tokens read in 2 s, 61 written in 3 s
            return {"choices": [{"text": "ok"}], "usage": {"completion_tokens": 61}}

    timing = g._CallTiming(_Llm(), 500, stream=False)
    assert held == [], "nothing is read before the call has the model"
    add(95000.0, 4000.0, 11000, 80)                    # a background job has the model first
    g._safe_invoke_llm(_Llm(), "p", temperature=0.7, max_tokens=64, top_p=0.9, top_k=40,
                       repeat_penalty=1.1, stop=[], stream=False, grammar=None, timing=timing)
    timing.started = timing.released - 6.0             # the stand-in's 5 s of work took 6 s of the call
    out = timing.finish()
    assert held == [True, True], "read when the call has the model and before it gives it back"
    assert (out["timed_by"], out["prompt_read"], out["prompt_s"]) == ("llama.cpp", 500, 2.0)
    assert (out["generated"], out["generation_s"]) == (61, 3.0)


def test_background_calls_are_not_put_on_the_turn(monkeypatch):
    from eli.kernel import request_context as rc
    g = _calls(monkeypatch)
    facts = {}
    token = rc.turn_facts_var.set(facts)
    g.set_background_inference(True)
    try:
        list(g._generate_legacy("hi", system="s", max_tokens=64))
    finally:
        g.set_background_inference(False)
        rc.turn_facts_var.reset(token)
    assert "model_timing" not in facts


@pytest.mark.parametrize("stream", [False, True])
def test_the_abort_callback_is_off_while_a_reply_is_written(monkeypatch, stream):
    """llama.cpp calls the decode's abort callback at every step it computes on the processor, 112 per
    reply token with a model's experts in RAM, and each call waits for Python's interpreter lock: while
    another of ELI's threads was busy, 65 tokens took 41.5 s with it on and 6.4 s with it off. The callback
    is on while the prompt is read, which nothing else can stop, and off from the first token, when the
    stopping checks run at every token; the model is given back with it on. Stop still stops a reply."""
    from eli.cognition import gguf_inference as g
    switched, stopped = [], []
    monkeypatch.setattr(g, "_native_abort", lambda llm, on: switched.append(on))
    monkeypatch.setattr(g, "_fit_generation_budget", lambda llm, p, m: (p, m))
    monkeypatch.setattr(g, "is_background_inference", lambda: False)
    monkeypatch.setattr(g, "_effective_ctx_limit", lambda llm: 4096)
    monkeypatch.setattr(g, "_estimate_prompt_tokens", lambda llm, p: 500)
    monkeypatch.setattr(g, "_resume_from_saved_state", lambda llm, p, create: "")

    class _Llm:
        _ctx = types.SimpleNamespace(ctx=object())
        n_batch = 256

        def n_ctx(self):
            return 4096

        def detokenize(self, tokens):
            return b""

        def _tokens(self, check):
            assert switched == [True], "on while the prompt is read"
            for i in range(3):
                if i == 2:
                    g._USER_CANCEL.set()
                try:
                    stopped.append(check([], []))
                finally:
                    g._USER_CANCEL.clear()
                assert switched == [True, False], "off once the first token is out"
                yield {"choices": [{"text": "a"}]}

        def __call__(self, prompt, *, stopping_criteria=None, stream=False, **kw):
            pieces = self._tokens(stopping_criteria)
            if stream:
                return pieces
            return {"choices": [{"text": "".join(p["choices"][0]["text"] for p in pieces)}],
                    "usage": {"completion_tokens": 3}}

    out = g._safe_invoke_llm(_Llm(), "p", temperature=0.7, max_tokens=64, top_p=0.9, top_k=40,
                             repeat_penalty=1.1, stop=[], stream=stream, grammar=None)
    if stream:
        list(out)
    assert switched == [True, False, True], "given back with it on"
    assert stopped == [False, False, True], "Stop still stops the reply at the next token"
