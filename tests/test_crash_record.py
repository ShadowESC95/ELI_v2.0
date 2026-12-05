"""The crash record: what ends ELI before Python can say anything (eli/utils/log.py keep_crash_record)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap

import pytest

from eli.utils import log as L

_CHILD = textwrap.dedent("""
    import ctypes, sys
    if sys.platform.startswith("linux"):
        ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)   # PR_SET_DUMPABLE 0: no core dump, no crash dialog
    from eli.utils import log as L
    L.keep_crash_record(sys.argv[1])
    def in_the_model_runtime():
        {how}
    in_the_model_runtime()
""")


def _session(folder, how):
    """A session in its own process that ends as `how` says, its crash record in `folder`."""
    return subprocess.run([sys.executable, "-c", _CHILD.format(how=how), str(folder)],
                          capture_output=True, text=True, timeout=120,
                          env={**os.environ, "PYTHONFAULTHANDLER": ""})


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the child turns its own core dump off on Linux")
def test_a_native_fault_leaves_its_stack_and_the_next_start_says_so(tmp_path):
    out = _session(tmp_path, "import faulthandler; faulthandler._sigsegv()")
    assert out.returncode != 0
    end = L.last_session_end(tmp_path)
    assert end and end["fault"], out.stderr
    assert any("Segmentation fault" in ln for ln in end["fault"])
    assert any("in_the_model_runtime" in ln for ln in end["fault"]), "the stack names where it was"
    said = L.describe_session_end(end, tmp_path)
    assert said.startswith("ELI's last session, started ") and "ended without closing" in said
    assert "Segmentation fault" in said and "in_the_model_runtime" in said
    assert str(tmp_path / L.CRASH_LOG_NAME) in said


def test_a_session_that_closed_leaves_no_notice(tmp_path):
    out = _session(tmp_path, "pass")
    assert out.returncode == 0, out.stderr
    assert not (tmp_path / L.SESSION_MARK_NAME).exists()
    assert L.last_session_end(tmp_path) is None and L.describe_session_end(None) == ""


def test_a_session_ended_from_outside_says_nothing_recorded_a_crash(tmp_path):
    out = _session(tmp_path, "import os; os._exit(1)")
    assert out.returncode == 1
    end = L.last_session_end(tmp_path)
    assert end and not end["fault"]
    said = L.describe_session_end(end, tmp_path)
    assert "Nothing recorded a crash" in said and "task manager" in said


def test_only_the_session_that_ended_is_read_and_a_running_one_is_not_reported(tmp_path):
    _session(tmp_path, "import faulthandler; faulthandler._sigsegv()") if sys.platform.startswith("linux") else None
    _session(tmp_path, "import os; os._exit(1)")
    end = L.last_session_end(tmp_path)
    assert end and not end["fault"], "the earlier session's fault is not the later one's"
    mark = tmp_path / L.SESSION_MARK_NAME
    mark.write_text(json.dumps({"pid": os.getppid(), "started": 1.0, "record_from": 0}), encoding="utf-8")
    assert L.last_session_end(tmp_path) is None, "a process still running has not ended"


def test_what_native_libraries_print_with_nowhere_to_print_it_is_kept(tmp_path):
    child = textwrap.dedent("""
        import os, sys
        from eli.utils import log as L
        L.keep_crash_record(sys.argv[1])
        os.write(2, b"GGML_ASSERT(ctx) failed\\n")
        os._exit(3)
    """)
    out = subprocess.run([sys.executable, "-c", child, str(tmp_path)], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=120)
    assert out.returncode == 3
    assert "GGML_ASSERT(ctx) failed" in (tmp_path / L.NATIVE_LOG_NAME).read_text(encoding="utf-8")
    said = L.describe_session_end(L.last_session_end(tmp_path), tmp_path)
    assert "The last thing a library said: GGML_ASSERT(ctx) failed" in said


def test_a_process_with_a_terminal_keeps_its_own_output(tmp_path):
    child = textwrap.dedent("""
        import os, sys
        from eli.utils import log as L
        L.keep_crash_record(sys.argv[1])
        os.write(2, b"to the terminal\\n")
    """)
    out = subprocess.run([sys.executable, "-c", child, str(tmp_path)], capture_output=True, timeout=120)
    assert b"to the terminal" in out.stderr
    assert not (tmp_path / L.NATIVE_LOG_NAME).exists()


_EVENT = """<Events><Event xmlns='http://schemas.microsoft.com/win/2004/08/events/event'><System>
<Provider Name='Application Error'/><EventID>1000</EventID></System><EventData>
<Data Name='AppName'>{app}</Data><Data Name='AppVersion'>3.0.180.0</Data><Data Name='AppTimeStamp'>6745a1b2</Data>
<Data Name='ModuleName'>ggml-cpu.dll</Data><Data Name='ModuleVersion'>0.0.0.0</Data>
<Data Name='ModuleTimeStamp'>6745a1b3</Data><Data Name='ExceptionCode'>c000001d</Data>
<Data Name='FaultingOffset'>000000000001a2b3</Data><Data Name='ProcessId'>{pid}</Data>
</EventData></Event></Events>"""


def test_windows_record_of_the_crash_names_the_module_and_what_its_code_means():
    events = _EVENT.format(app="python.exe", pid="0x1f40") + _EVENT.format(app="ELI.exe", pid="0x1f40")
    got = L.parse_windows_crash_events(events, 8000, "ELI.exe")
    assert got == {"module": "ggml-cpu.dll", "module_version": "0.0.0.0", "code": "0xc000001d",
                   "meaning": L._WINDOWS_EXCEPTIONS[0xC000001D]}
    assert L.parse_windows_crash_events(events, 8001, "ELI.exe") is None, "another ELI process's crash"
    unnamed = _EVENT.format(app="ELI.exe", pid="0x1f40").replace(" Name='", " x='")
    assert L.parse_windows_crash_events(unnamed, 8000, "eli.exe")["module"] == "ggml-cpu.dll"
    said = L.describe_session_end({"started": None, "fault": [], "native": [], "windows": got})
    assert said.startswith("ELI's last session ended without closing.")
    assert "Windows recorded a crash in ggml-cpu.dll (exception 0xc000001d: the processor met an instruction" in said


def test_a_crash_record_not_written_yet_is_not_a_failure(tmp_path, caplog):
    """The first start of an install has no crash record yet; checking its size printed a traceback to the
    console ("crash record not started afresh", FileNotFoundError) on every such start."""
    import logging
    from eli.utils import log as eli_log
    with caplog.at_level(logging.DEBUG):
        eli_log._start_fresh_if_full(tmp_path / "eli-crash.log")
    assert "not started afresh" not in caplog.text
    assert not (tmp_path / "eli-crash.log").exists()
