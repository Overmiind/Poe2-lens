"""The time of every game frame, from PresentMon (Intel, MIT).

PresentMon listens to Windows events about presented frames: nothing is injected into the game and its memory is not
read. Windows gives these events to an administrator or a member of the "Performance Log Users" group. The overlay runs
without administrator rights, so the group is needed: ``grant()`` adds the user to it with a single UAC prompt; it takes
effect at the next Windows sign-in.

The program (1 MB) is downloaded from Intel's GitHub when the monitor is first turned on and runs only if the checksum
matches.
"""
from __future__ import annotations

import hashlib
import io
import logging
import os
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

import win32api
import win32event
import win32job
import win32net
import win32security

log = logging.getLogger(__name__)
VERSION = "2.6.1"
URL = f"https://github.com/GameTechDev/PresentMon/releases/download/v{VERSION}/PresentMon-{VERSION}-x64.exe"
SHA256 = "809c339627136cb618b1c702a330045614d90bed42a9a4c74f0d817d8142845a"
SESSION = "PoeLens"
_LOG_USERS, _ADMINS = "S-1-5-32-559", "S-1-5-32-544"

# --- permission --------------------------------------------------------------------------------------


def _in_token(sid: str) -> bool:
    return bool(win32security.CheckTokenMembership(None, win32security.ConvertStringSidToSid(sid)))


def _me():
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
    return win32security.GetTokenInformation(token, win32security.TokenUser)[0]


def _group() -> str:
    """The group name in the Windows language."""
    return win32security.LookupAccountSid(None, win32security.ConvertStringSidToSid(_LOG_USERS))[0]


def rights() -> str:
    """ok: frames are available, relogin: sign out of Windows and sign in again, no: there is no permission."""
    try:
        if _in_token(_LOG_USERS) or _in_token(_ADMINS):
            return "ok"
        me = win32security.ConvertSidToStringSid(_me())
        members = win32net.NetLocalGroupGetMembers(None, _group(), 0)[0]
        return "relogin" if any(win32security.ConvertSidToStringSid(m["sid"]) == me for m in members) else "no"
    except (win32api.error, win32net.error) as exc:
        log.warning("cannot check the performance log group: %s", exc)
        return "no"


def grant() -> str:
    """Add yourself to the group: Windows shows a UAC prompt. Waits for the answer, so do not call it in the GUI
    thread."""
    from win32com.shell import shell, shellcon
    name, domain, _ = win32security.LookupAccountSid(None, _me())
    try:
        done = shell.ShellExecuteEx(fMask=shellcon.SEE_MASK_NOCLOSEPROCESS, lpVerb="runas", lpFile="net.exe",
                                    lpParameters=f'localgroup "{_group()}" "{domain}\\{name}" /add', nShow=0)
    except win32api.error as exc:                     # 1223: the user pressed "No"
        log.info("the permission was not granted: %s", exc)
        return "no"
    win32event.WaitForSingleObject(done["hProcess"], 60_000)
    return rights()


# --- program -----------------------------------------------------------------------------------------


def _valid(path: Path) -> bool:
    return path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == SHA256


def fetch(folder: Path) -> Path | None:
    path = folder / f"PresentMon-{VERSION}-x64.exe"
    if _valid(path):
        return path
    import httpx
    try:
        data = httpx.get(URL, follow_redirects=True, timeout=15).raise_for_status().content
    except httpx.HTTPError as exc:
        log.warning("PresentMon not downloaded: %s", exc)
        return None
    if hashlib.sha256(data).hexdigest() != SHA256:
        log.error("PresentMon: wrong checksum, the file is not used")
        return None
    folder.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return path


# --- reading -----------------------------------------------------------------------------------------


def read_rows(stream, offset: float = 0.0):
    """PresentMon CSV rows -> (time, ms, GPU share | None, present mode). offset: from QPC to the clock."""
    head: dict[str, int] = {}
    for line in stream:
        row = line.strip().split(",")
        if not head:
            head = {n: i for i, n in enumerate(row)}
            continue
        try:
            ms = float(row[head["MsBetweenPresents"]])
            at = (float(row[head["CPUStartQPCTimeInMs"]]) + float(row[head["MsCPUBusy"]])) / 1000 + offset
        except (ValueError, IndexError, KeyError):              # NA in the first frame, a truncated line
            continue
        try:
            gpu = min(1.0, float(row[head["MsGPUBusy"]]) / ms) if ms > 0 else None
        except (ValueError, IndexError, KeyError):
            gpu = None
        yield at, ms, gpu, row[head["PresentMode"]]


class FrameReader:
    """state: off | no | relogin (see rights) | download | ok | error."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.state = "off"
        self.pid = 0                              # the PresentMon process itself
        self._exe: Path | None = None
        self._proc: subprocess.Popen | None = None
        self._job = None
        self._frames: deque = deque(maxlen=20_000)

    def start(self, game_pid: int) -> None:
        """From the monitor thread: downloads the program the first time."""
        self.stop()
        self.state = rights()
        if self.state != "ok":
            return
        self.state = "download"
        self._exe = self._exe or fetch(self.folder)
        if self._exe is None:
            self.state = "error"
            return
        self._run(["--process_id", str(game_pid), "--terminate_on_proc_exit", "--session_name", SESSION,
                   "--stop_existing_session"])

    def _run(self, args: list[str]) -> None:
        cmd = [str(self._exe), *args, "--output_stdout", "--no_console_stats", "--qpc_time_ms", "--no_track_input"]
        self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                      creationflags=subprocess.CREATE_NO_WINDOW)
        self.pid = self._proc.pid
        # if the overlay crashes, PresentMon must not keep running
        self._job = win32job.CreateJobObject(None, "")
        info = win32job.QueryInformationJobObject(self._job, win32job.JobObjectExtendedLimitInformation)
        info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(self._job, win32job.JobObjectExtendedLimitInformation, info)
        win32job.AssignProcessToJobObject(self._job, int(self._proc._handle))
        self.state = "ok"
        threading.Thread(target=self._read, args=(self._proc,), name="presentmon", daemon=True).start()

    def _read(self, proc: subprocess.Popen) -> None:
        offset = time.time() - time.perf_counter()              # perf_counter and PresentMon both use QPC
        with io.TextIOWrapper(proc.stdout, encoding="utf-8", errors="replace") as stream:
            for row in read_rows(stream, offset):
                self._frames.append(row)
        code = proc.wait()
        if code and proc is self._proc:
            log.warning("PresentMon exited with code %s", code)
            self.state = "error"

    def drain(self) -> list[tuple]:
        """New frames since the last call."""
        out = []
        while self._frames:
            out.append(self._frames.popleft())
        return out

    def stop(self) -> None:
        proc, self._proc, self.pid, self.state = self._proc, None, 0, "off"
        self._frames.clear()
        if proc is not None and proc.poll() is None:
            # close the Windows session, then the program exits by itself; killing it would leave the session hanging
            subprocess.run([str(self._exe), "--terminate_existing_session", "--session_name", SESSION], timeout=10,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                proc.kill()
        self._job = None
