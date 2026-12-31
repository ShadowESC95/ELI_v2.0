"""Whether a graphics card answers as the processor does (eli/core/card_check.py), asked in a process of its own. On Intel
Macs llama.cpp reached an AMD card that wrote garbage, and some drivers end the program; both read as a working card."""
import json

import pytest

from eli.core import card_check, gguf_file, load_plan

# a card test whose cards do what the test says: "right", "wrong" or "ends" the process, "ends once"
_CHILD = """
import json, os, pathlib
did, mark = {did!r}, pathlib.Path({mark!r})
def say(**line): print("card-check " + json.dumps(line), flush=True)
say(cards=[f"Card {{{{i}}}}" for i in range(len(did) // 2)])
for n, does in enumerate(did):
    step = f"{{{{n // 2}}}} {{{{('plain', 'flash')[n % 2]}}}}"
    if step in {{done}}: continue
    say(step=step)
    if does == "ends" or does == "ends once" and not mark.exists():
        mark.write_text("")
        os._exit(134)
    say(step=step, got="right" if does == "ends once" else does)
"""


@pytest.mark.parametrize("did,found", [
    (["right", "wrong"], {"Card 0": ("right", "wrong")}),
    (["ends", "right", "right", "right"], {"Card 0": (card_check.ENDED, "right"), "Card 1": ("right", "right")}),
    (["ends once", "right"], {"Card 0": ("right", "right")}),
    ([], {}),
])
def test_every_card_is_asked_though_one_ends_the_test(tmp_path, did, found):
    got, _tail = card_check.ask(child=_CHILD.format(did=did, mark=str(tmp_path / "ended")))
    assert got == {name: dict(zip((card_check.PLAIN, card_check.FLASH), ways)) for name, ways in found.items()}


def test_an_engine_that_does_not_start_is_not_one_without_cards():
    got, tail = card_check.ask(child="raise SystemExit('no libggml here')")
    assert got is None and "no libggml here" in tail


@pytest.fixture()
def cards(tmp_path, monkeypatch):
    """An engine seen for the first time, with two cards."""
    monkeypatch.setattr(card_check, "_file", lambda: tmp_path / "card_check.json")
    engine = tmp_path / "llama_cpp"
    engine.mkdir()
    (engine / "__init__.py").write_text('__version__ = "1"\n')
    monkeypatch.setattr(card_check, "_engine", lambda: engine)
    seen = [load_plan.Device(i, f"Vulkan{i}", f"Card {i}", 8000, 8000, False) for i in range(2)]
    monkeypatch.setattr(load_plan, "listed", lambda: seen)
    card_check._remembered.cache_clear()
    yield seen, engine
    card_check._remembered.cache_clear()


def test_a_card_that_answers_wrongly_is_left_out_and_the_others_kept(cards):
    seen, engine = cards
    said = {"Vulkan0 Card 0": {"plain": "wrong", "flash": "wrong"}, "Vulkan1 Card 1": {"plain": "right", "flash": "wrong"}}
    card_check._remember(engine, said)
    assert [d.right for d in load_plan.devices()] == [False, True]
    assert card_check.fails(seen[1], card_check.FLASH) and "Card 0 is not used" in card_check.why_on_the_processor()
    card_check._remember(engine, dict.fromkeys(said, {"plain": "wrong", "flash": "wrong"}))
    assert load_plan.devices() == []


def test_what_was_found_is_for_this_engine_only(cards):
    seen, engine = cards
    card_check._remember(engine, {"Vulkan0 Card 0": {"plain": "wrong", "flash": "wrong"}})
    assert card_check.fails(seen[0])
    saved = json.loads(card_check._file().read_text())
    card_check._file().write_text(json.dumps({**saved, "key": "another engine or driver"}))
    card_check._remembered.cache_clear()
    assert card_check.found(seen[0]) == {} and not card_check.fails(seen[0])


@pytest.mark.parametrize("held,said", [([], "finds no graphics card it can use"), (None, "did not fit")])
def test_a_model_on_the_processor_is_told_why(cards, monkeypatch, held, said):
    if held is not None:
        monkeypatch.setattr(load_plan, "listed", lambda: held)
    assert said in card_check.why_on_the_processor()


def test_the_test_model_answers_the_same_twice_on_the_processor(tmp_path):
    np = pytest.importorskip("numpy")
    pytest.importorskip("llama_cpp")
    model = gguf_file.tiny_llama(tmp_path / "plain.gguf", width=256, layers=2, heads=8, kv_heads=4, spread=0.08)
    first = card_check._answers(model)
    assert card_check.alike(first, card_check._answers(model)) > 0.9999
    assert card_check.alike(first, np.random.default_rng(1).normal(size=first.shape)) < 0.5
    assert card_check.alike(first, np.full_like(first, np.nan)) == -1.0
