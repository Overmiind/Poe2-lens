"""The words of the performance monitor: the cause of a drop, a table row, the report as text."""
from __future__ import annotations

import time

from perf.diagnose import CAUSES, NOTES, Cause, Dip, Summary
from ui.i18n import tr

KINDS = {"loading": "Loading", "stutter": "Freeze", "drop": "FPS drop", "lag": "Ping", "disconnect": "Disconnect"}


def cause_text(c: Cause) -> str:
    return tr(CAUSES[c.key][0], **c.values)


def advice(c: Cause) -> str:
    text = CAUSES[c.key][1]
    return tr(text) if text else ""


def note_text(c: Cause) -> str:
    return tr(NOTES[c.key], **c.values)


def clock(t: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(t))


def span(seconds: float) -> str:
    if seconds < 60:
        return tr("{v} s", v=f"{seconds:.1f}" if seconds < 10 else f"{seconds:.0f}")
    minutes = round(seconds / 60)
    return tr("{m} min", m=minutes) if minutes < 60 else tr("{h} h {m} min", h=minutes // 60, m=f"{minutes % 60:02d}")


def what(d: Dip) -> str:
    if d.kind == "lag":
        return tr("{a} → {b} ms", a=f"{d.before:.0f}", b=f"{d.worst_ms:.0f}")
    if d.kind == "drop":
        return tr("{a} → {b} FPS, {s}", a=f"{d.before:.0f}", b=f"{d.low:.0f}", s=span(d.seconds))
    return tr("frame {v} ms", v=f"{d.worst_ms:.0f}") if d.worst_ms else ""


def why(d: Dip) -> str:
    return "; ".join([cause_text(d.causes[0])] + [tr("also: {what}", what=cause_text(c)) for c in d.causes[1:]])


def report(s: Summary, info: dict, when: str) -> str:
    """The report for the clipboard. It contains no addresses or player names."""
    num = lambda v, unit="": f"{v:.0f}{unit}" if v is not None else "—"  # noqa: E731
    lines = [tr("PoE2 performance, {when}, {time}", when=when, time=span(s.seconds)),
             " | ".join(str(v) for v in (info.get("cpu"), info.get("gpu")) if v),
             ", ".join(f"{k}: {v}" for k, v in info.items() if k not in ("cpu", "gpu", "cores")),
             tr("FPS {fps}, 1% low {low}, zone loading {n} × {s}", fps=num(s.fps), low=num(s.low), n=s.loads, s=span(s.load_s)),
             tr("Peaks: CPU {cpu}, video card {gpu}, SSD {ssd}, video memory {vram} GB", cpu=num(s.peaks.get("cpu_temp"), "°"),
                gpu=num(s.peaks.get("gpu_temp"), "°"), ssd=num(s.peaks.get("ssd_temp"), "°"), vram=num(s.peaks.get("vram"))),
             tr("Ping {ping} ms, 95% below {bad} ms, lost {lost}%", ping=num(s.ping), bad=num(s.ping_bad), lost=f"{s.lost:.1f}"), ""]
    lines += [f"{n}× {span(sec)}  {cause_text(c)}" for _, n, sec, c in s.tally]
    lines += ["", *(note_text(c) for c in s.notes), ""]
    lines += [f"{clock(d.start)}  {tr(KINDS[d.kind])}  {what(d)}  {why(d)}" for d in s.dips if d.kind != "loading"][:60]
    return "\n".join(lines).strip()
