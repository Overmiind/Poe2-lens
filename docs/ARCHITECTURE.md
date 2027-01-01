# Architecture

[Back to README](../README.md)

## How it works

```mermaid
flowchart LR
    subgraph Game
        W[PoE2 window]
        C[Client.txt]
        T[Item text, Ctrl+C]
    end
    W -->|"screen capture"| V["vision/<br>OpenCV + OCR"]
    C --> L["core/log_watcher"]
    T --> I["pricing/item_text"]
    V --> M["modules/"]
    L --> M
    I --> M
    N[(poe.ninja)] --> P["pricing/"]
    R[(trade)] --> P
    D[(poe2db)] --> P
    P --> M
    M -->|"DrawItem list"| U["ui/<br>PySide6 windows"]
```

Modules never touch Qt. They return a list of `DrawItem` in game window pixels, so the same result can be drawn by the overlay or
rendered to a PNG in tests.

## Layout

```
main.py                  entry point, wires services and signals together
config.py                settings (atomic writes, type checks, DPAPI for the session id), ROIs
core/                    geometry, scheduler, hotkeys, clipboard, log watcher, single instance
vision/                  screen capture, OCR engines, CV detectors, digits, icon matching, stash tabs
pricing/                 poe.ninja, trade, item parser, loot filter, Russian client, craft solver
modules/                 features: expedition, ritual, stash, hover, price check, craft, trade companion, HUD
perf/                    performance monitor: sensors, frames, ping, sessions, diagnosis
companion/               campaign guide logic, without Qt
ui/                      overlay, evaluation window, settings, guide, reports, translations
tools/                   calibration, previews, asset download, .exe build
assets/                  icons, digit samples, guide data, fonts, third-party licences
tests/                   unit tests and end-to-end tests with real OCR
```

Every file starts with a docstring that says what it does and why.

## Threads

| Thread | What it does | Load |
|---|---|---|
| GUI (Qt) | only `paintEvent`; redraws on events, plus 30 Hz while a gold frame pulses | ~0 |
| `vision-pipeline` (QThread) | 60 Hz: cursor and keys; every 0.5 s the game window and focus; gives tasks to modules | microseconds |
| `cv-0..N` (ThreadPoolExecutor) | region capture, CV, OCR | on demand |
| `market-refresh` | asyncio + httpx every 20 minutes, with backoff on errors | network |
| `trade` | asyncio, trade searches with rate limits taken from response headers | network |
| `client-log` | watchdog plus a 1 s poll | ~0 |

## Performance

| What | Effect |
|---|---|
| Direct WinRT OCR: one engine per thread, a buffer straight from numpy, no PIL, no new asyncio loop per call | the main OCR backend |
| Single-line OCR without a detector + CV row segmentation | Expedition 8.2 s → 0.32 s, Ritual 7.1 s → 0.2 s, Hover 1.5 s → 0.29 s (on a slow 2-core server) |
| OCR warm-up at start | no model loading delay on the first scan |
| `timeBeginPeriod(1)` + Power Throttling (EcoQoS) off | a precise 16 ms tick; Windows 11 does not move the overlay to E-cores |
| ABOVE_NORMAL priority, limited OpenCV and onnxruntime threads | OCR neither starves next to the game nor takes all cores |
| poe.ninja prices in memory + SQLite | the price window opens at once, trade loads in the background |
| HTTP keep-alive, parallel fetches, limits from headers | no extra TLS handshakes and no 429s |
| Only the needed regions are captured, cached by hash | a static window is not recognized twice |
| `--onedir` build | starts in ~1 s instead of 3–6 s with `--onefile` |

All windows together with the scanners take about 120 MB of RAM. The mouse hook is installed only while Ctrl is held and the game is
active, so mouse movement does not go through Python the rest of the time.

## ROI calibration

ROIs are stored as fractions of a 16:9 canvas (`NormRect`), so one calibration fits 1080p, 1440p and 4K. Ultrawide screens use the
`left` and `right` anchors. If UI Scale is changed in the game, set `ui_scale`.

```powershell
python -m tools.calibrate shot.png                       # calibration_preview.png with all ROIs
python -m tools.calibrate shot.png expedition_list       # select with the mouse and save
python -m tools.run_on_screenshot shot.png --module expedition --debug -o out.png
python -m tools.run_on_screenshot shot.png --module hover --cursor 1210,640
```

Previews without the game: `python -m tools.render_evaluate out\` and `python -m tools.render_ui out\`.

## Tests

```powershell
pip install pytest
python -m pytest -q tests
```

Recognition is tested on real screenshots from open-source projects; their sources and licences are in the `NOTICE.md` files in
`tests/data`. GitHub Actions runs the tests on Windows and builds the `.exe`.
