"""What a weak model wrote is shown only when it is a reply (eli/cognition/reply_check.py).

v2.5.43 with LFM2.5-8B-A1B showed "END OF THINKING" as a whole reply, a Llama 3.1 fine-tune answered "how's the
head?" with "It appears you are asking for a response to the user's greeting", and a reply read out the profile
("User manages the model settings; User is named …"). A streamed reply's start is held until it is plainly a
reply; one that is not stops the model, and it is asked again without streaming."""

from __future__ import annotations

import pytest

from eli.cognition import reply_check as rc


@pytest.mark.parametrize("text,asked,kind", [
    ("Okay, let's break down what the user is asking for. They're providing a specific format",
     "hey pal, what's up", rc.REASONING),
    ("The user wants a greeting in ELI's voice.", "hello", rc.REASONING),
    ("It appears you are asking for a response to the user's greeting.", "how's the head?", rc.REASONING),
    ("Sam: User manages the model settings; User prefers short answers.", "you ok?", rc.REASONING),
    ("ELI is designed to respond naturally and with continuity.", "I believe you're fine?", rc.REASONING),
    ("END OF THINKING", "how's the head?", rc.EMPTY),
    ("</thought>", "you alive?", rc.EMPTY),
    ("-", "what?", rc.EMPTY),
    ("Hello,", "hello??", rc.CUT_SHORT),
    ("Hey! Not much. What are you working on?", "hey pal, what's up", None),
    ("Let's break it down: the rent is due Friday.", "when is rent due?", None),
    ("The user's request under Article 15 is a right of access.", "what is the user's request in GDPR?", None),
    ("ELI is the assistant on this machine, and that's me.", "what is eli?", None),
    ("Each user prefers a different voice, so it is a setting.", "do users get their own voice?", None),
    ("End of the line for that idea.", "should I keep going?", None),
])
def test_what_is_not_a_reply_is_named(text, asked, kind):
    assert rc.problem(text, asked) == kind


def test_a_reply_is_judged_by_its_first_sentence_or_its_first_lines():
    assert not rc.ready("Hello,") and not rc.ready("Hey! Not much")
    assert rc.ready("Okay, let's break down what the user is asking for. They")
    assert rc.ready("x" * rc.HEAD_CHARS)
    assert "held it back" in rc.held_back(rc.REASONING) and "nothing to say" in rc.held_back(rc.EMPTY)


def _engine(monkeypatch, streamed, retried=""):
    """An engine whose model streams `streamed` and whose full non-streamed reply is `retried`."""
    from eli.kernel import engine as engine_mod

    eng = engine_mod.CognitiveEngine(auto_init_gguf=False)
    eng._gguf_available = True

    def _generate(*a, **k):
        return iter([{"response": piece} for piece in streamed]) if k.get("stream") else ""

    monkeypatch.setattr(engine_mod.gguf_inference, "generate", _generate, raising=False)
    monkeypatch.setattr(engine_mod.gguf_inference, "is_cancel_requested", lambda: False)
    monkeypatch.setattr(eng, "_get_chat_response", lambda *a, **k: retried)
    return eng


@pytest.mark.parametrize("asked", ["how's the head?", "tell me about tides"])
@pytest.mark.parametrize("streamed,retried,shown", [
    (["END OF ", "THINKING"], "Head's fine, the model is answering.", "Head's fine, the model is answering."),
    (["It appears you are asking for a response to ", "the user's greeting. ", "Keep in mind"], "Fine, you?",
     "Fine, you?"),
    (["-"], "", rc.held_back(rc.EMPTY)),
    (["Hello,"], "Hello! What's up?", "Hello! What's up?"),
    # asking again is no better: the first reply if it was only cut short, else the plain words
    (["Hello,"], "The user wants a greeting.", "Hello,"),
    (["Okay, let's break down what the user is asking for. "], "", rc.held_back(rc.REASONING)),
    # a reply streams as before, and one shorter than a sentence is shown whole
    (["Hey! ", "Not much. ", "What are you ", "working on?"], "", "Hey! Not much. What are you working on?"),
    (["Hi"], "", "Hi"),
])
def test_the_stream_shows_only_a_reply(monkeypatch, asked, streamed, retried, shown):
    eng = _engine(monkeypatch, streamed, retried=retried)
    assert "".join(eng._stream_model_response(asked, "")) == shown


def test_a_bad_start_stops_the_model_instead_of_reading_it_to_the_end(monkeypatch):
    from eli.kernel import engine as engine_mod

    read = []

    def _generate(*a, **k):
        def pieces():
            for piece in ["Okay, let's break down ", "what the user is asking for. "] + ["more "] * 50:
                read.append(piece)
                yield {"response": piece}
        return pieces() if k.get("stream") else ""

    eng = engine_mod.CognitiveEngine(auto_init_gguf=False)
    eng._gguf_available = True
    monkeypatch.setattr(engine_mod.gguf_inference, "generate", _generate, raising=False)
    monkeypatch.setattr(engine_mod.gguf_inference, "is_cancel_requested", lambda: False)
    monkeypatch.setattr(eng, "_get_chat_response", lambda *a, **k: "Fine, you?")
    assert "".join(eng._stream_model_response("tell me about tides", "")) == "Fine, you?"
    assert len(read) < 5


def test_the_start_is_judged_against_the_persons_message_not_the_prompt_built_around_it(monkeypatch):
    """With earlier turns in the session, the prompt is rebuilt with them before the model is asked. The
    reply's start was judged against that prompt, and a word in it ("user") stood the check down: in the
    release's test run the narrated start below was shown."""
    import time
    from eli.kernel import engine as engine_mod

    now = time.time()
    turns = [{"role": "user", "content": "my user settings are fine", "timestamp": now - 60},
             {"role": "assistant", "content": "Good to hear.", "timestamp": now - 50}]

    class _Memory:
        def get_recent_conversation(self, *a, **k):
            return list(turns)

        def __getattr__(self, name):
            return lambda *a, **k: None

    eng = _engine(monkeypatch, ["It appears you are asking for a response to ", "the user's greeting. ", "Keep"],
                  retried="Tides follow the moon.")
    eng.memory = _Memory()
    asked_with = []
    real = engine_mod.gguf_inference.generate

    def _recording(prompt, *a, **k):
        asked_with.append(str(prompt))
        return real(prompt, *a, **k)

    monkeypatch.setattr(engine_mod.gguf_inference, "generate", _recording, raising=False)
    # a loaded model's context, so the rebuilt prompt is not cut back to the message to fit none
    monkeypatch.setattr(engine_mod.gguf_inference, "current_context_limit", lambda: 32768, raising=False)
    shown = "".join(eng._stream_model_response("tell me about tides", ""))
    assert any("my user settings are fine" in p for p in asked_with), "the prompt was not rebuilt with the session"
    assert shown == "Tides follow the moon."
