"""Shutdown aborts in-flight inference so teardown never blocks on a long native call.

Regression for the 20-30 min shutdown hang: a background self-improvement/codegen call
sat in a single multi-minute native llm() call holding the shared lock, so unload_model()
blocked. signal_shutdown() installs a cooperative abort on EVERY generation (foreground
and background) and the broker short-circuits new calls.
"""
import eli.cognition.gguf_inference as gi


def test_shutdown_signal_roundtrip():
    gi.clear_shutdown()
    assert gi.is_shutting_down() is False
    gi.signal_shutdown()
    assert gi.is_shutting_down() is True
    gi.clear_shutdown()
    assert gi.is_shutting_down() is False


def test_shutdown_aborts_every_call():
    gi.clear_shutdown()
    gi._FG_PRIORITY.clear()
    try:
        gi.signal_shutdown()
        assert gi._should_abort_generation(background=True) is True
        assert gi._should_abort_generation(background=False) is True
    finally:
        gi.clear_shutdown()


def test_fg_priority_preempts_background_only_not_foreground():
    # A waiting foreground turn preempts BACKGROUND work but never aborts foreground work.
    gi.clear_shutdown()
    gi._FG_PRIORITY.set()
    try:
        assert gi._should_abort_generation(background=False) is False  # foreground runs
        assert gi._should_abort_generation(background=True) is True    # background yields
    finally:
        gi._FG_PRIORITY.clear()


def test_no_abort_when_idle():
    gi.clear_shutdown()
    gi._FG_PRIORITY.clear()
    assert gi._should_abort_generation(background=True) is False
    assert gi._should_abort_generation(background=False) is False


def test_broker_short_circuits_new_calls_during_shutdown():
    from eli.cognition.inference_broker import get_broker
    broker = get_broker()
    if broker is None or not getattr(broker, "gguf_ready", False):
        import pytest
        pytest.skip("no broker/model loaded")
    gi.signal_shutdown()
    try:
        assert broker.infer("hello", system="x", max_tokens=8) == ""
    finally:
        gi.clear_shutdown()


def test_planning_stops_at_the_next_simulation_once_shutdown_is_signalled(monkeypatch):
    """Closed while the planner simulated a large model, ELI went on simulating, a second or more each,
    with its window gone: the search now stops at the next simulation."""
    import pytest
    from eli.core import load_plan
    gi.clear_shutdown()
    try:
        gi.signal_shutdown()
        with pytest.raises(load_plan.PlanningStopped):
            load_plan._stop_if_shutting_down()
    finally:
        gi.clear_shutdown()
    load_plan._stop_if_shutting_down()          # not shutting down: no stop


def test_a_stop_signal_ends_eli_after_its_shutdown():
    """SIGTERM ran ELI's shutdown and then left the process running: the handler passed the signal on
    only to a Python handler, and SIGTERM's default is not one. It now ends the process, as the default
    does, once the shutdown has run."""
    import signal
    import subprocess
    import sys
    import textwrap
    if not hasattr(signal, "SIGKILL"):
        import pytest
        pytest.skip("POSIX signals")
    child = textwrap.dedent("""
        import os, signal, sys, time
        from eli.kernel.engine import install_shutdown_signals
        class Engine:
            def shutdown(self):
                sys.stdout.write("shutdown ran\\n"); sys.stdout.flush()
        install_shutdown_signals(Engine())
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(30)
        sys.stdout.write("still running\\n")
    """)
    out = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, timeout=60)
    assert "shutdown ran" in out.stdout and "still running" not in out.stdout
    assert out.returncode == -signal.SIGTERM
