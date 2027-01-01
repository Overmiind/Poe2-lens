<div align="center">

<img src="docs/images/banner.png" alt="PoE2 Overlay: prices, crafting, trading and a campaign guide on top of Path of Exile 2" width="100%">

# PoE2 Overlay: price checker, craft calculator and guide for Path of Exile 2

[![Download](https://img.shields.io/github/v/release/Overmiind/Poe2-lens?label=Download&color=c8963c)](https://github.com/Overmiind/Poe2-lens/releases/latest)
[![CI](https://github.com/Overmiind/Poe2-lens/actions/workflows/ci.yml/badge.svg)](https://github.com/Overmiind/Poe2-lens/actions/workflows/ci.yml)
![Windows 10 | 11](https://img.shields.io/badge/Windows-10%20%7C%2011-c8963c)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-c8963c)
![Game client: English, Russian](https://img.shields.io/badge/Game%20client-EN%20%7C%20RU-c8963c)

**[Download](https://github.com/Overmiind/Poe2-lens/releases/latest)** · **[Quick start](#quick-start)** · **[Features](#features)** · **[Hotkeys](#hotkeys)** · **[User guide](docs/GUIDE.md)** · **[Руководство на русском](docs/GUIDE.ru.md)**

</div>

PoE2 Overlay shows prices and hints on top of Path of Exile 2. It reads the screen, the item text the game copies to the clipboard and the
game log, and takes prices from poe.ninja and the official trade site. It does not read the game's memory, inject code or touch its
network traffic.

## Features

### Price check · `Alt+D`

Hover an item and press the hotkey. Similar items are found without setting anything up: weapons are compared by DPS, waystones by drop
chance, rares by the modifiers that matter. Click any line to include it in the search, turn the wheel to change its bound.

<table>
<tr>
<td width="50%"><img src="docs/images/evaluate_rare_list.png" alt="Price check of a rare ring with a list of similar listings"></td>
<td width="50%"><img src="docs/images/evaluate_unique_graph.png" alt="Price check of a unique ring"></td>
</tr>
</table>

### Stash value · `Alt+S`

Every stack in the open tab gets its price, with the tab total and the most valuable items next to it. Go through your tabs and the grand
total adds up.

<img src="docs/images/stash.png" alt="Essence tab with a price on every stack and a tab total" width="100%">

### Craft calculator · `Alt+C`

Pick the modifiers you want. The calculator compares buying the item finished, buying it half-made and crafting it from a white base, and
shows the next step with its chances, the average cost and the currency it takes.

<img src="docs/images/craft.png" alt="Craft calculator: a plan for a ring with life and two resistances" width="100%">

### League mechanics · `Alt+S`

Expedition and Ritual rewards get price tags, and the best one is framed in gold. In the Well of Souls you see the tier and range of each
offered modifier.

<div align="center"><img src="docs/images/expedition.png" alt="Runeshape Combinations with a price next to every reward" width="75%"></div>

### Campaign guide · `Ctrl+Shift+Space`

The guide follows the game log by itself: the route with permanent bonuses you may have skipped, a build that matches your level with its
passive tree, an XP calculator, vendor regexes and a speedrun timer.

<table>
<tr>
<td width="50%"><img src="docs/images/guide_campaign.png" alt="Campaign route of the first act"></td>
<td width="50%"><img src="docs/images/guide_build.png" alt="Build guide with skills and the passive tree"></td>
</tr>
</table>

### Trading and waystones

Trade requests become a panel with one-click replies, and a click on an item highlights its cell in the stash. `Alt+Q` marks dangerous
waystone modifiers and builds a regex that hides such waystones.

<table>
<tr>
<td width="50%"><img src="docs/images/trade_panel.png" alt="Trade Companion panel with three requests"></td>
<td width="50%"><img src="docs/images/map_info.png" alt="Waystone with dangerous modifiers in red"></td>
</tr>
</table>

### Performance monitor · `Alt+P`

Why did the FPS drop? The monitor records frames, temperatures, clocks, background programs and ping, and names the likely cause of every
drop.

<img src="docs/images/perf.png" alt="Session report with FPS, load, temperature and ping charts" width="100%">

<details>
<summary><b>And also</b></summary>

- A price sheet of everything on poe.ninja, with search and 7-day trends
- Your own stash regexes in a menu at the cursor (`Alt+R`)
- Which rule of your loot filter shows or hides an item, and which stats drive its price
- Chat commands and bookmarks on hotkeys, stash tab switching with `Ctrl+wheel`
- A live HUD: map timer, gold, experience and profit per hour (off by default)
- English and Russian interface and game client

</details>

## Quick start

1. Download the `.zip` from the [latest release](https://github.com/Overmiind/Poe2-lens/releases/latest) and unpack it to any folder you can write to.
2. Run **`PoE2Overlay.exe`**. It is not signed, so Windows SmartScreen may warn you: choose **More info → Run anyway**.
3. In the game, turn on **Windowed Fullscreen**, hover an item and press `Alt+D`.

Keep the `.exe` together with the `_internal` folder: it does not work without it.

The overlay lives in the tray; `F7` opens the settings. Screen reading needs the English OCR language pack of Windows (Settings →
Time & Language → Language).

<details>
<summary><b>Run from source or build the .exe yourself</b></summary>

Install [Python 3.12](https://www.python.org/downloads/) with the `py` launcher, then:

```powershell
git clone https://github.com/Overmiind/Poe2-lens.git
cd Poe2-lens
.\run.bat                         # installs everything into .venv on the first start
.venv\Scripts\python -m tools.build_exe        # dist\PoE2Overlay\PoE2Overlay.exe
```

Releases are built by [GitHub Actions](https://github.com/Overmiind/Poe2-lens/actions) from this source code: the tests run first, then the
packed program is started to check that it works.

</details>

## Hotkeys

| Hotkey | What it does |
|:---|:---|
| `Alt+D` | Price check of the item under the cursor |
| `Alt+S` | Price tags: stash tab, Expedition, Ritual, Well of Souls, hovered item |
| `Alt+C` | Craft calculator |
| `Alt+Q` | Dangerous waystone modifiers and a regex |
| `Alt+R` | Your stash regexes |
| `Alt+F` | Find the item in the open stash |
| `Alt+W` / `Alt+G` | Open the item on poe2wiki / poe2db |
| `Alt+P` | Performance monitor |
| `Ctrl+Shift+Space` | Campaign guide |
| `Ctrl+Shift+H` | Hide or show everything |
| `F5` / `F6` | `/hideout` / `/dnd` |
| `F7` | Settings, where every hotkey can be changed |

## Privacy and fair play

- **No memory reading, injection or packet capture.** The overlay uses screen capture, the clipboard, `Client.txt` and public web data.
- **You play, not the overlay.** One click or key press is one action in the game.
- **The screen is read when you press a key.** Background scanning exists, but it is off by default.
- **Your data stays on your PC.** Settings, logs and sessions are stored next to the program and are ignored by git. There is no telemetry.
  The overlay goes online for prices, item data and its own components, and to measure ping.
- **A trade session id is optional.** If you set one, it is encrypted with your Windows account.

GGG does not approve third-party tools, so you use the overlay at your own risk.

## Documentation

| Document | What is inside |
|:---|:---|
| [User guide](docs/GUIDE.md) · [на русском](docs/GUIDE.ru.md) | Every feature, its settings and limits |
| [Crafting rules](docs/CRAFTING.md) | What the craft calculator knows, its sources and assumptions |
| [Architecture](docs/ARCHITECTURE.md) | Structure, threads, performance, calibration, tests |

## Credits

| Part | Source | Licence |
|:---|:---|:---|
| Evaluation window design, item header sprites | [PoE Overlay Community Fork](https://github.com/PoE-Overlay-Community/PoE-Overlay-Community-Fork) | MIT |
| Campaign guide logic and data | P4wny Companion | MIT |
| Campaign route, vendor presets | [ExileXP](https://github.com/andreins/ExileXP) | MIT |
| Zone levels | ["How To: Campaign EXP"](https://mobalytics.gg/poe-2/profile/guythatdies/guides/how-to-campaign-exp) by GuyThatDies | credited source |
| Build guide | [Earthshatter League Starter](https://mobalytics.gg/poe-2/builds/earthshatter-warrior-league-starter) by Ulfhednar | credited source |
| Area and reward pictures | [Path of Exile 2 Wiki](https://www.poe2wiki.net) | CC BY-NC 3.0 |
| Icon font | [Material Icons](https://github.com/google/material-design-icons) | Apache 2.0 |
| Test screenshots | see the `NOTICE.md` files in [`tests/data`](tests/data) | MIT |

Prices come from [poe.ninja](https://poe.ninja), the experience table, modifiers and weights from [poe2db](https://poe2db.tw), Russian
client tables from [RePoE](https://repoe-fork.github.io/poe2/); Russian item text headers were checked against
[Exiled Exchange 2](https://github.com/Kvan7/Exiled-Exchange-2). Licence texts are in [`assets/companion`](assets/companion) and
[`assets/poe_overlay`](assets/poe_overlay).

The screenshots above use the Fontin SmallCaps font. Its licence does not allow sharing the file, so it is not in the repository and the
overlay falls back to Georgia. To get the same look, download it from [exljbris](https://www.exljbris.com/fontin.html) and save it as
`assets/fonts/FontinSmallCaps.ttf`.

The project's own code has no licence yet.

<div align="center"><sub>

Not affiliated with or endorsed by Grinding Gear Games. Path of Exile 2 and its artwork belong to Grinding Gear Games.

</sub></div>
