"""A Qt object a test makes on the main thread is freed there, whichever thread's collection finds it.

Python's cycle collector runs on whatever thread is allocating when it falls due. A QTextDocument a
test laid out on the main thread, kept in a reference cycle by its frame, was freed by a later test's
worker thread: its layout timer stayed on the main thread's event loop and the next processEvents fired
it at freed memory. tests/conftest.py keeps what another thread's collection finds and frees it on the
main thread when the test ends."""
import gc
import sys
import threading


def test_a_qt_object_another_thread_finds_in_a_cycle_is_freed_on_the_main_thread():
    from PySide6.QtCore import QObject, Qt
    from PySide6.QtWidgets import QApplication

    conftest = sys.modules.get("tests.conftest") or sys.modules.get("conftest")
    free_on_the_main_thread = conftest.free_on_the_main_thread
    QApplication.instance() or QApplication([])
    freed_on = []
    collecting = gc.isenabled()
    gc.disable()                     # the worker's collection is the one that finds it
    try:
        made = QObject()
        made.destroyed.connect(lambda *_: freed_on.append(threading.current_thread().name),
                               Qt.ConnectionType.DirectConnection)
        cycle = [made]
        cycle.append(cycle)
        del made, cycle
        worker = threading.Thread(target=gc.collect, name="worker")
        worker.start()
        worker.join()
        assert freed_on == []
        free_on_the_main_thread()
        assert freed_on == [threading.main_thread().name]
    finally:
        if collecting:
            gc.enable()
