"""The load planner (eli/core/load_plan.py): what a model loads with on this machine, measured by
llama.cpp on every GPU it sees.

It replaced a ladder of guessed configurations, a load probe whose checks timed out (30 of 32), a
one-card fit and a fit calculator per window. What those protected is tested here: the user's own
settings load when they fit, a reserve stays free on every card, "every layer" means every layer and
the output head, the cards and shares chosen are the ones used, a mixture-of-experts model keeps
experts in RAM only as far as it must, and a file llama.cpp cannot open is handed over as asked.

The machine is fake; its llama.cpp writes its log in llama.cpp's own format, so the log reading is
exercised as well, and one test reads lines copied from a real load on two RTX 2060 SUPER cards.
"""
from __future__ import annotations

from typing import List, Optional, Sequence

import pytest

from eli.core import gguf_sizes, hardware_profile as hp, load_plan
from eli.core.load_plan import Device, Footprint, Request

MIB = 1024 * 1024
BLOCKS = 8
BLOCK_MB = 100.0           # each block's weights
OUTPUT_MB = 50.0           # the output head
KV_MB_PER_1K = 4.0         # each block's cache per 1024 tokens of context
COMPUTE_MB_PER_512 = 120.0  # each card's compute buffer per 512 of batch


def _weights(experts_mb: float = 0.0) -> gguf_sizes.Weights:
    return gguf_sizes.Weights(blocks=BLOCKS, block_bytes=tuple([int(BLOCK_MB * MIB)] * BLOCKS),
                              expert_bytes=tuple([int(experts_mb * MIB)] * BLOCKS),
                              output_bytes=int(OUTPUT_MB * MIB), input_bytes=int(40 * MIB))


def _llama_log(*, n_ctx: int, n_batch: int, n_gpu_layers: int, tensor_split: Optional[Sequence[float]],
               gpu_names: Sequence[str]) -> List[str]:
    """What llama.cpp logs for a simulated load: each unit's device, the cache by layer and its size,
    each device's compute buffer, the flash-attention decision."""
    units = BLOCKS + 1
    counts = [int(c) for c in (tensor_split or [n_gpu_layers])]
    where = load_plan.layer_devices(units, n_gpu_layers, counts)
    lines = [f"load_tensors: layer {u:3d} assigned to device {gpu_names[where[u]] if u in where else 'CPU'}, is_swa = 0"
             for u in range(units)]
    lines += [f"llama_kv_cache: layer {b:3d}: dev = {gpu_names[where[b]] if b in where else 'CPU'}" for b in range(BLOCKS)]
    lines.append(f"llama_kv_cache: size = {KV_MB_PER_1K * n_ctx / 1024 * BLOCKS:.2f} MiB ( {n_ctx} cells, "
                 f"{BLOCKS} layers,  1/1 seqs), K (q8_0):  1.00 MiB, V (q8_0):  1.00 MiB")
    names = list(gpu_names) or ["CPU"]
    for d in sorted(set(where.values()) or {0}):   # the first card keeps a compute buffer even with no layers
        lines.append(f"sched_reserve:      {names[d]} compute buffer size = "
                     f"{COMPUTE_MB_PER_512 * n_batch / 512:.2f} MiB")
    lines.append("sched_reserve:  CUDA_Host compute buffer size =    20.00 MiB")
    lines.append("llama_context: Flash Attention enabled")
    return [ln + "\n" for ln in lines]          # llama.cpp's log callback hands over text with its newlines


@pytest.fixture
def machine(monkeypatch, tmp_path):
    """Two cards (free MiB settable) and a dense 8-block model; returns a setter for the cards."""
    # "extra": MiB a card takes per unit it holds beyond what the file and the measured costs say
    # (a buffer llama.cpp keeps there that the prediction does not know of)
    state = {"free": [2000.0, 2000.0], "weights": _weights(), "unreadable": False, "sims": [], "extra": {}}

    def _devices():
        return [Device(i, f"CUDA{i}", f"Card {i}", f, 4096.0, False) for i, f in enumerate(state["free"])]

    def _simulate(model_path, *, n_ctx, n_batch, n_gpu_layers, split_mode, main_gpu, tensor_split, type_k, type_v,
                  flash_attn, experts_in_ram, weights, gpu_names, n_ubatch=None):
        state["sims"].append(dict(n_ctx=n_ctx, n_batch=n_batch, n_gpu_layers=n_gpu_layers, split=tensor_split,
                                  experts_in_ram=experts_in_ram, n_ubatch=n_ubatch))
        if state["unreadable"]:
            return Footprint(ok=False, error="llama_model_load: error loading model: unknown model architecture",
                             unreadable=True)
        lines = _llama_log(n_ctx=n_ctx, n_batch=n_batch, n_gpu_layers=n_gpu_layers,
                           tensor_split=tensor_split, gpu_names=gpu_names)
        fp = load_plan.parse_footprint(lines, weights, gpu_names, experts_in_ram=experts_in_ram)
        for name, per_unit in state["extra"].items():
            held = sum(1 for dev in fp.layer_dev.values() if dev == name)
            if held:
                fp.per_device[name] = fp.per_device.get(name, 0.0) + per_unit * held
        return fp

    monkeypatch.setattr(load_plan, "devices", _devices)
    monkeypatch.setattr(load_plan, "simulate", _simulate)
    monkeypatch.setattr(load_plan, "simulation_supported", lambda: True)
    monkeypatch.setattr(gguf_sizes, "weights", lambda path: state["weights"])
    monkeypatch.delenv("ELI_VRAM_RESERVE_MB", raising=False)
    monkeypatch.setattr(hp, "cpu_ram_budget_mb", lambda *a, **k: 64000)
    monkeypatch.setattr(hp, "detect_hardware", lambda *a, **k: hp.HardwareProfile(ram_gb=32.0, available_ram_gb=24.0))
    monkeypatch.setattr(hp, "recommend_cpu_threads", lambda *a, **k: 6)
    monkeypatch.delenv("ELI_MOE_EXPERT_OFFLOAD", raising=False)
    # nothing recorded on this machine: the run's own turn record holds turns earlier tests timed, and a
    # batch grown from them put every expert in RAM at batch 2048 (_fewer_expert_copies)
    monkeypatch.setattr(load_plan, "_turn_seconds", lambda: None)
    return state


def _req(**kw) -> Request:
    base = dict(model_path="m.gguf", n_ctx=8192, n_gpu_layers=None, n_batch=512, fit_priority="balanced")
    base.update(kw)
    return Request(**base)


def _within_reserve(p, state):
    """Each card keeps its headroom free: here, nothing measured yet, llama.cpp's compute figure."""
    for d, used in p.use_mb.items():
        assert used <= state["free"][d] - COMPUTE_MB_PER_512 * p.n_batch / 512 + 1e-6, (d, used)


# ── the user's settings, as asked, when they fit ────────────────────────────

def test_settings_that_fit_load_as_asked_on_both_cards(machine):
    p = load_plan.plan(_req())
    assert (p.n_ctx, p.n_batch, p.n_gpu_layers) == (8192, 512, BLOCKS + 1)
    assert p.measured and "your settings fit as asked" in p.notes
    assert all(c > 0 for c in p.tensor_split)          # both cards carry layers
    _within_reserve(p, machine)


def test_every_block_asked_for_means_the_output_head_too(machine):
    """llama.cpp counts the output head as one more layer: 8 asked of an 8-block model left block 0
    on the processor while ELI reported 8/8."""
    assert load_plan.plan(_req(n_gpu_layers=BLOCKS)).n_gpu_layers == BLOCKS + 1


def test_a_partial_layer_count_is_kept(machine):
    assert load_plan.plan(_req(n_gpu_layers=5)).n_gpu_layers == 5


# ── when the cards cannot hold it all ───────────────────────────────────────

def test_less_memory_gives_fewer_layers_and_says_so(machine):
    machine["free"] = [700.0, 700.0]          # the whole model with its cache and buffers needs ~1.6 GB
    p = load_plan.plan(_req())
    assert 0 < p.n_gpu_layers < BLOCKS + 1
    assert any("the most that fits now" in n for n in p.notes)
    _within_reserve(p, machine)


def test_no_room_on_any_card_runs_on_the_processor(machine, monkeypatch):
    machine["free"] = [20.0, 20.0]            # not even a compute buffer at the smallest batch fits
    monkeypatch.setattr(hp, "cpu_ram_fit_config", lambda *a, **k: (8192, 256))
    p = load_plan.plan(_req())
    assert p.n_gpu_layers == 0 and any("no GPU placement fits" in n for n in p.notes)


def test_a_model_the_ram_free_cannot_hold_on_the_processor_is_refused_not_loaded(machine, monkeypatch):
    """No GPU placement fit, so the plan fell back to the processor, which needs even more RAM: a 26 GB
    model with 10.9 GB free was loaded there twice and ran out of memory each time, seven minutes in
    all. The plan now says it cannot fit and what it needs, and the loader refuses it at once."""
    machine["free"] = [20.0, 20.0]
    monkeypatch.setattr(hp, "cpu_ram_budget_mb", lambda *a, **k: 300)
    monkeypatch.setattr(hp, "detect_hardware", lambda *a, **k: hp.HardwareProfile(ram_gb=4.0, available_ram_gb=0.5))
    p = load_plan.plan(_req(n_ctx=4096))
    assert p.cannot_fit and p.n_gpu_layers == 0
    assert "does not fit in the memory free now" in p.notes[-1] and "0.5 GB is free" in p.notes[-1]
    assert "on the cards" in p.notes[-1]
    # with the RAM to hold it, the same request runs on the processor as before
    monkeypatch.setattr(hp, "detect_hardware", lambda *a, **k: hp.HardwareProfile(ram_gb=32.0, available_ram_gb=24.0))
    assert not load_plan.plan(_req(n_ctx=4096)).cannot_fit


# ── which cards, and how much on each ───────────────────────────────────────

def test_one_card_chosen_is_the_only_card_used(machine):
    p = load_plan.plan(_req(gpu_devices="1"))
    assert p.tensor_split[0] == 0 and p.tensor_split[1] == p.n_gpu_layers


def test_manual_shares_are_honoured(machine):
    machine["free"] = [4000.0, 4000.0]
    p = load_plan.plan(_req(tensor_split="1,3"))
    small, big = p.tensor_split
    assert small + big == p.n_gpu_layers and big > small


def test_a_card_with_less_room_carries_fewer_layers(machine):
    machine["free"] = [700.0, 2000.0]
    p = load_plan.plan(_req())
    assert p.tensor_split[0] < p.tensor_split[1]
    _within_reserve(p, machine)


def test_processor_only_never_touches_a_card(machine):
    p = load_plan.plan(_req(cpu_only=True))
    assert p.n_gpu_layers == 0 and all(sim["n_gpu_layers"] == 0 for sim in machine["sims"])
    kwargs = p.llama_kwargs()
    assert kwargs["n_gpu_layers"] == 0 and kwargs["main_gpu"] == -1


def test_the_processor_plan_is_measured_by_llamacpp(machine, monkeypatch):
    """Weights 850 MB, cache 32 MB per 1024 tokens, buffers 140 MB: 1100 MB holds 3520 tokens. The
    estimate it replaced added a fixed "CUDA overhead" to a load with no GPU."""
    monkeypatch.setattr(hp, "cpu_ram_budget_mb", lambda *a, **k: 1100)
    p = load_plan.plan(_req(cpu_only=True))
    assert p.measured and p.n_ctx == 3520 and p.n_batch == 512


# ── mixture-of-experts ──────────────────────────────────────────────────────

def test_experts_go_to_ram_only_as_far_as_they_must(machine):
    """Every layer on the cards, with the experts of the fewest leading layers kept in RAM."""
    machine["weights"] = _weights(experts_mb=300.0)
    machine["free"] = [1700.0, 1700.0]          # the whole model needs ~3.7 GB; the cards hold 2.8
    p = load_plan.plan(_req())
    assert p.n_gpu_layers == BLOCKS + 1
    assert p.experts_in_ram is not None and 0 < p.experts_in_ram < BLOCKS
    _within_reserve(p, machine)


def test_a_batch_nobody_set_is_the_one_that_makes_the_shortest_turn_here(machine, monkeypatch):
    """With experts kept in RAM, llama.cpp copies them to the cards once for every micro-batch of a prompt:
    a 10,000-token prompt took 45 s at micro-batch 512 and 22 s as one batch of 2048 on two 8 GB cards. A
    larger batch makes fewer copies but can keep more experts in RAM, which every token of a reply is run
    through on the processor: each is weighed by the turn it makes with the seconds this machine recorded.
    Nothing recorded yet, or a batch the user set, and the batch stays as asked."""
    machine["weights"] = _weights(experts_mb=300.0)
    machine["free"] = [1700.0, 1700.0]
    asked = load_plan.plan(_req(n_batch=256))
    assert asked.n_batch == 256 and asked.n_ubatch is None and asked.experts_in_ram, "nothing measured yet"

    monkeypatch.setattr(load_plan, "_turn_seconds", lambda: (58.0, 10.0))       # prompts are the turn
    assert load_plan.plan(_req(n_batch=256, batch_typed=True)).n_batch == 256, "the user's batch"
    grown = load_plan.plan(_req(n_batch=256))
    assert grown.n_batch > 256 and grown.n_ubatch == grown.n_batch == grown.llama_kwargs()["n_ubatch"]
    assert any("copied to the cards once for each batch" in n for n in grown.notes)
    assert any(s["n_ubatch"] == grown.n_batch for s in machine["sims"]), "planned as one micro-batch"
    _within_reserve(grown, machine)

    real_search = load_plan._Search

    class _ShortOfRam(real_search):                  # RAM free holds no more than the batch asked left there
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.free_ram_mb = asked.experts_in_ram * 300.0
    monkeypatch.setattr(load_plan, "_Search", _ShortOfRam)
    short = load_plan.plan(_req(n_batch=256))
    assert short.experts_in_ram == asked.experts_in_ram, "a batch that leaves more in RAM than RAM holds"
    monkeypatch.setattr(load_plan, "_Search", real_search)

    monkeypatch.setattr(load_plan, "_turn_seconds", lambda: (1.0, 60.0))        # replies are the turn
    kept = load_plan.plan(_req(n_batch=256))
    assert kept.n_batch == 256 and kept.experts_in_ram == asked.experts_in_ram, \
        "more experts in RAM would slow every reply for a prompt that is quick already"


def test_a_model_with_no_experts_in_ram_keeps_its_batch(machine):
    p = load_plan.plan(_req(n_batch=256))
    assert p.n_batch == 256 and p.n_ubatch is None and not p.experts_in_ram


def test_all_experts_in_ram_only_when_chosen_by_that_name(machine, monkeypatch):
    """The start-up window's "On — experts in RAM, all layers on the GPU" kept every layer's experts
    in RAM whatever the cards had free. Every layer's experts go to RAM only under "all", and the
    plan says so; a saved "on" is Auto."""
    from eli.core import moe_offload
    machine["weights"] = _weights(experts_mb=300.0)
    machine["free"] = [2400.0, 2400.0]                 # the whole model fits
    monkeypatch.setenv("ELI_MOE_EXPERT_OFFLOAD", "on")
    assert moe_offload.mode() == "auto"
    assert load_plan.plan(_req()).experts_in_ram is None
    monkeypatch.setenv("ELI_MOE_EXPERT_OFFLOAD", "all")
    p = load_plan.plan(_req())
    assert p.experts_in_ram == BLOCKS and any("as chosen" in n for n in p.notes)


def test_a_model_left_in_more_ram_than_is_free_says_replies_will_read_the_disk(machine, monkeypatch):
    """A model loaded with 22.7 GB of experts in RAM and 9.5 GB free: its first reply was not out after
    four minutes, and nothing had said it would be so."""
    machine["weights"] = _weights(experts_mb=300.0)
    machine["free"] = [1700.0, 1700.0]
    monkeypatch.setattr(hp, "detect_hardware", lambda *a, **k: hp.HardwareProfile(ram_gb=4.0, available_ram_gb=0.5))
    p = load_plan.plan(_req(n_ctx=4096))
    assert p.experts_in_ram and p.reads_from_disk
    said = [n for n in p.notes if "read from the disk" in n]
    assert said and "0.5 GB of RAM is free" in said[0] and "smaller quantisation" in said[0]
    assert "shorter context" in said[0], "the context was typed: a shorter one is a way out too"
    monkeypatch.setattr(hp, "detect_hardware", lambda *a, **k: hp.HardwareProfile(ram_gb=32.0, available_ram_gb=24.0))
    q = load_plan.plan(_req(n_ctx=4096))
    assert not q.reads_from_disk and not any("read from the disk" in n for n in q.notes)


def test_the_start_up_window_plans_as_the_cards_will_be_once_the_loaded_model_is_closed(machine, monkeypatch):
    """A switch closes the model loaded now before it plans the next; the window's plan, made while
    it is still loaded, counts what it holds as free."""
    from eli.cognition import gguf_inference as gi
    machine["free"] = [700.0, 700.0]
    monkeypatch.setattr(gi, "_llm", object())
    monkeypatch.setattr(gi, "_ELI_EFFECTIVE_RUNTIME_REPORT", {"load_plan": {"devices": [
        {"index": 0, "planned_mb": 1300.0}, {"index": 1, "planned_mb": 1300.0}]}})
    now = load_plan.plan(_req())
    after = load_plan.plan(_req(as_if_unloaded=True))
    assert now.n_gpu_layers < after.n_gpu_layers == BLOCKS + 1
    assert "of 2000 MB free" in after.describe()


# ── a file llama.cpp cannot open ────────────────────────────────────────────

def test_an_unopenable_file_is_handed_over_as_asked_after_one_try(machine):
    machine["unreadable"] = True
    p = load_plan.plan(_req(n_gpu_layers=20))
    assert len(machine["sims"]) == 1                       # no search on a file no setting opens
    assert p.n_gpu_layers == 20 and any("cannot open this model" in n for n in p.notes)


def test_an_unreadable_tensor_table_gives_no_plan(machine, monkeypatch):
    monkeypatch.setattr(gguf_sizes, "weights", lambda path: None)
    assert load_plan.plan(_req()) is None


# ── reading llama.cpp's log ─────────────────────────────────────────────────

REAL_GEMMA4_LINES = [   # gemma-4-E4B, 42 blocks, split over two RTX 2060 SUPER (bench g_split.log)
    "load_tensors: layer   0 assigned to device CUDA0, is_swa = 1",
    "load_tensors: layer   5 assigned to device CUDA0, is_swa = 0",
    "load_tensors: layer  13 assigned to device CUDA1, is_swa = 1",
    "load_tensors: layer  42 assigned to device CUDA1, is_swa = 0",
    "llama_kv_cache: layer   0: filtered",
    "llama_kv_cache: layer   5: dev = CUDA0",
    "llama_kv_cache: layer  23: dev = CUDA1",
    "llama_kv_cache: layer  24: does not have KV cache",
    "llama_kv_cache: size =  628.00 MiB ( 40192 cells,   2 layers,  1/1 seqs), K (f16):  314.00 MiB, V (f16):  314.00 MiB",
    "llama_kv_cache: layer   0: dev = CUDA0",
    "llama_kv_cache: layer   5: filtered",
    "llama_kv_cache: size = 1570.00 MiB ( 40192 cells,  1 layers,  1/1 seqs), K (f16):  785.00 MiB, V (f16):  785.00 MiB",
    "sched_reserve:      CUDA0 compute buffer size =   519.07 MiB",
    "sched_reserve:      CUDA1 compute buffer size =   914.08 MiB",
    "sched_reserve:  CUDA_Host compute buffer size =   345.09 MiB",
    "llama_context: Flash Attention enabled",
]


def test_a_real_two_card_log_is_read_per_card():
    fp = load_plan.parse_footprint([ln + "\n" for ln in REAL_GEMMA4_LINES], None, ["CUDA0", "CUDA1"])
    assert fp.layer_dev == {0: "CUDA0", 5: "CUDA0", 13: "CUDA1", 42: "CUDA1"}
    assert fp.layer_kv_mb == {5: pytest.approx(314.0), 23: pytest.approx(314.0), 0: pytest.approx(1570.0)}
    assert fp.per_device["CUDA0"] == pytest.approx(314.0 + 1570.0 + 519.07)
    assert fp.per_device["CUDA1"] == pytest.approx(314.0 + 914.08)
    assert fp.host_compute_mb == pytest.approx(345.09) and fp.flash_attn is True


# ── headroom: measured on the machine, remembered ───────────────────────────

def _cards():
    return [Device(0, "CUDA0", "Card 0", 2000.0, 4096.0, False), Device(1, "CUDA1", "Card 1", 2000.0, 4096.0, False)]


def test_a_card_never_measured_keeps_llamacpps_compute_figure_free(machine):
    assert load_plan.headroom_mb(_cards()[0], "m.gguf", 512, compute_mb=120.0) == 120.0


def test_what_a_load_took_stands_for_loads_no_larger(machine, monkeypatch):
    """The larger of llama.cpp's own figure and what a comparable load was measured taking. A reading
    with one layer on a card had stood for a load of thirty: the plan left 109 MB free and the
    context could not be made."""
    plan = load_plan.plan(_req())
    on_card = int(plan.tensor_split[0])
    load_plan.watch_headroom(plan)
    machine["free"] = [f - 300.0 for f in machine["free"]]         # llama.cpp's buffers on the first prompt
    load_plan.note_headroom()

    def room_left(**kw):
        return load_plan.headroom_mb(_cards()[0], "m.gguf", kw.pop("batch", 512), 120.0,
                                     n_ctx=kw.pop("ctx", 8192), layers=kw.pop("layers", on_card))
    assert room_left() == pytest.approx(300.0)
    assert room_left(layers=1, batch=256, ctx=4096) == pytest.approx(300.0), "a smaller load: the reading holds"
    assert room_left(layers=on_card + 1) == 120.0, "more layers than measured: llama.cpp's own figure"
    assert room_left(batch=1024) == 120.0 and room_left(ctx=16384) == 120.0
    assert load_plan.headroom_mb(_cards()[0], "other.gguf", 512, 120.0, n_ctx=8192, layers=1) == 120.0, \
        "another model's reading never stands for this one"
    machine["free"] = [f + 300.0 - 40.0 for f in machine["free"]]  # a smaller reading never lowers the floor
    load_plan.watch_headroom(plan)
    machine["free"] = [f - 40.0 for f in machine["free"]]
    load_plan.note_headroom()
    assert room_left() == 120.0, "the latest load's reading replaces the one before, under llama.cpp's figure"


def test_what_a_card_takes_while_a_model_loads_is_left_free_after(machine, monkeypatch):
    """A 27B planned with 481 MB spare on its first card took 403 MB more than planned there while it
    loaded and gave it back after the first batch: with a little less free, it ran out of VRAM after
    seven minutes, and the reading taken after a load never saw it. What a card takes beyond the plan
    while a model loads is now kept for the card, and every later plan leaves it free."""
    import time
    monkeypatch.setattr(load_plan, "_cards_loaded", set(), raising=False)
    monkeypatch.setattr(load_plan, "_LOAD_SAMPLE_S", 0.001, raising=False)
    plan = load_plan.plan(_req())
    start = list(machine["free"])
    with load_plan.watching_the_load(plan):
        machine["free"] = [f - plan.use_mb.get(i, 0.0) - (250.0 if i == 0 else 0.0) for i, f in enumerate(start)]
        time.sleep(0.05)                       # the runtime's own memory, on the first card, while it loads
        machine["free"] = [f - plan.use_mb.get(i, 0.0) for i, f in enumerate(start)]
    first, second = _cards()
    assert load_plan.headroom_mb(first, "never-loaded.gguf", 512, compute_mb=120.0) == pytest.approx(250.0)
    assert load_plan.headroom_mb(second, "never-loaded.gguf", 512, compute_mb=120.0) == 120.0
    machine["free"] = start
    again = load_plan.plan(_req())
    assert again.use_mb[0] <= start[0] - 250.0 + 1e-6, "the next plan leaves it free on that card"


def test_a_load_that_failed_or_found_the_runtime_set_up_is_not_read(machine, monkeypatch):
    import time
    monkeypatch.setattr(load_plan, "_cards_loaded", set(), raising=False)
    monkeypatch.setattr(load_plan, "_LOAD_SAMPLE_S", 0.001, raising=False)
    plan = load_plan.plan(_req())
    start = list(machine["free"])
    with pytest.raises(MemoryError):
        with load_plan.watching_the_load(plan):
            machine["free"] = [f - 1500.0 for f in start]
            time.sleep(0.05)
            raise MemoryError("cudaMalloc failed: out of memory")
    machine["free"] = start
    assert load_plan.taken_while_loading(_cards()[0]) == 0.0, "a failed load's memory is the failure, not the runtime's"
    with load_plan.watching_the_load(plan):
        machine["free"] = [f - plan.use_mb.get(i, 0.0) for i, f in enumerate(start)]
        time.sleep(0.02)
    assert load_plan.taken_while_loading(_cards()[0]) == 0.0
    machine["free"] = start
    with load_plan.watching_the_load(plan):
        machine["free"] = [f - plan.use_mb.get(i, 0.0) - 600.0 for i, f in enumerate(start)]
        time.sleep(0.02)
    assert load_plan.taken_while_loading(_cards()[0]) == 0.0, "a second load in a process finds the runtime there"


def test_a_reading_with_few_layers_does_not_leave_a_large_load_short(machine):
    """A 95 MB reading taken with one layer on the card, kept as the model's one figure, was the
    reserve for a load of thirty layers. Such a reading (no configuration kept with it) and one kept
    for one layer both leave llama.cpp's own figure free for a load of more."""
    import json
    cards = _cards()
    machine["free"] = [700.0, 700.0]
    load_plan._headroom_file().parent.mkdir(parents=True, exist_ok=True)
    load_plan._headroom_file().write_text(json.dumps({
        load_plan._card(cards[0]): {"m.gguf": {"mb": 5.0, "batch": 512}},
        load_plan._card(cards[1]): {"m.gguf": {"1/512/8192": {"mb": 5.0, "layers": 1, "batch": 512,
                                                              "ctx": 8192}}}}), encoding="utf-8")
    p = load_plan.plan(_req())
    assert all(c > 1 for c in p.tensor_split)
    _within_reserve(p, machine)


def test_memory_another_program_takes_later_is_not_put_down_to_eli(machine):
    plan = load_plan.plan(_req())
    load_plan.watch_headroom(plan)
    machine["free"] = [f - 200.0 for f in machine["free"]]
    for _ in range(10):
        load_plan.note_headroom()
    machine["free"] = [f - 2000.0 for f in machine["free"]]           # a game starts an hour later
    load_plan.note_headroom()
    assert load_plan.headroom_mb(_cards()[0], "m.gguf", 512, compute_mb=120.0, n_ctx=8192,
                                 layers=int(plan.tensor_split[0])) == pytest.approx(200.0)


def test_a_card_taking_more_than_predicted_is_shared_out_again_before_anything_is_given_up(machine):
    """Phi-4-mini asked batch 256 and got 64 while one card had 2.6 GB free: the simulation put more
    on the other card than the prediction did. What it took beyond is counted against it and the
    layers are shared out again; the batch stays as asked."""
    machine["free"] = [1400.0, 1000.0]
    machine["extra"] = {"CUDA1": 120.0}
    p = load_plan.plan(_req())
    assert (p.n_batch, p.n_gpu_layers) == (512, BLOCKS + 1)
    assert p.tensor_split[1] < p.tensor_split[0]
    for d, used in p.use_mb.items():
        assert used <= machine["free"][d] - COMPUTE_MB_PER_512 + 1e-6


def test_the_operators_own_figure_wins(machine, monkeypatch):
    monkeypatch.setenv("ELI_VRAM_RESERVE_MB", "900")
    assert load_plan.headroom_mb(_cards()[0], "m.gguf", 512, compute_mb=120.0) == 900.0


def test_minus_one_is_every_layer_as_in_llamacpp(machine):
    """llama.cpp's own value for every layer; "99" stood for it and fell short on models of more blocks."""
    assert load_plan.plan(_req(n_gpu_layers=-1)).n_gpu_layers == BLOCKS + 1


def test_a_machine_with_no_gpu_gets_processor_settings_without_asking_for_them(machine, monkeypatch):
    """compute_mode=auto on a machine with no GPU planned on the processor and still handed llama.cpp
    main_gpu=0 for zero devices; builds that check refuse that load ("invalid value for main_gpu")."""
    monkeypatch.setattr(load_plan, "devices", lambda: [])
    p = load_plan.on_processor(_req(cpu_only=False))
    assert not p.cpu_only and not p.devices
    kwargs = p.llama_kwargs()
    assert kwargs["main_gpu"] == -1 and kwargs["n_gpu_layers"] == 0 and kwargs["op_offload"] is False


def test_a_load_is_simulated_only_on_a_version_that_carries_it_out(monkeypatch):
    """0.3.20 has the no_alloc field, and its llama.cpp aborts the whole process on it."""
    import types, sys
    lc = types.SimpleNamespace(llama_model_params=types.SimpleNamespace(_fields_=[("no_alloc", bool)]))
    for version, expected in (("0.3.20", False), ("0.3.35", True), ("0.3.36.1", True)):
        monkeypatch.setitem(sys.modules, "llama_cpp", types.SimpleNamespace(__version__=version, llama_cpp=lc))
        monkeypatch.setitem(sys.modules, "llama_cpp.llama_cpp", lc)
        monkeypatch.setattr(load_plan, "_runtime_ready", lambda: True)
        assert load_plan.simulation_supported() is expected, version


# ── no further than the model was trained ───────────────────────────────────

def test_a_context_past_the_models_training_loads_at_its_training(machine, monkeypatch):
    """A model trained on 32768 was loaded at 39168 as asked: every prompt was sized at 32768 while
    the cache held room for the rest, which the model is never given."""
    import eli.core.startup_hardware_optimizer as sho
    monkeypatch.setattr(sho, "trained_ctx", lambda path: 4096)
    p = load_plan.plan(_req(n_ctx=8192))
    assert p.n_ctx == 4096
    assert any("trained on" in n and "8192" in n for n in p.notes)
    cpu = load_plan.on_processor(_req(n_ctx=8192))
    assert cpu.n_ctx <= 4096 and cpu.asked["n_ctx"] == 4096


def test_a_trained_context_nobody_could_read_leaves_the_ask_alone(machine, monkeypatch):
    import eli.core.startup_hardware_optimizer as sho
    monkeypatch.setattr(sho, "trained_ctx", lambda path: 0)
    assert load_plan.plan(_req(n_ctx=8192)).n_ctx == 8192
