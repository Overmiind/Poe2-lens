"""One copy of the overlay: a second one sees the first and can close it; exiting does not wait for hung threads."""
import subprocess
import sys
import time
from pathlib import Path

import pytest

from core.single_instance import SingleInstance

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
ROOT = Path(__file__).resolve().parents[1]


def other_copy(tmp_path, mutex: str) -> subprocess.Popen:
    """A copy that does not respond: it holds the lock and does nothing."""
    code = ("import sys, time; from pathlib import Path; from core.single_instance import SingleInstance; "
            f"s = SingleInstance(Path(sys.argv[1]), {mutex!r}); print(s.acquire(), flush=True); time.sleep(60)")
    p = subprocess.Popen([sys.executable, "-c", code, str(tmp_path / "overlay.pid")], cwd=ROOT, stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "True"
    return p


def test_second_copy_closes_the_first(tmp_path):
    mutex = f"Local\\PoeLensTest{time.time_ns()}"
    p = other_copy(tmp_path, mutex)
    try:
        me = SingleInstance(tmp_path / "overlay.pid", mutex)
        assert not me.acquire()
        assert me.close_other() and me.acquire()
        assert p.wait(5) == 1
    finally:
        p.kill()


def test_foreign_process_is_not_killed(tmp_path):
    """After a reboot the id from the file may belong to another program."""
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        f = tmp_path / "overlay.pid"
        me = SingleInstance(f, "Local\\PoeLensTestForeign")
        for text in (f"{p.pid} 12345", "", "abc", "99999999 1"):
            f.write_text(text)
            assert not me.close_other()
        f.unlink()
        assert not me.close_other()
        assert p.poll() is None
    finally:
        p.kill()


def test_exit_does_not_wait_for_a_stuck_thread():
    code = ("import time, main; from concurrent.futures import ThreadPoolExecutor; "
            "ThreadPoolExecutor(1).submit(time.sleep, 60); main.leave_anyway(0.3); time.sleep(60)")
    t0 = time.monotonic()
    p = subprocess.run([sys.executable, "-X", "utf8", "-c", code], cwd=ROOT, timeout=40, capture_output=True)
    assert p.returncode == 1 and time.monotonic() - t0 < 30
