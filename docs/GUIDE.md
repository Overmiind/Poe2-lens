# User guide

**English** · [Русский](GUIDE.ru.md) · [Back to README](../README.md)

- [Installing and running](#installing-and-running)
- [Hotkeys](#hotkeys)
- [Screen scan (Alt+S)](#screen-scan-alts)
- [Stash value (Alt+S)](#stash-value-alts)
- [Price check (Alt+D)](#price-check-altd)
- [Craft calculator (Alt+C)](#craft-calculator-altc)
- [Waystones, tablets and regexes](#waystones-tablets-and-regexes)
- [Well of Souls](#well-of-souls)
- [Trade Companion](#trade-companion)
- [Performance monitor (Alt+P)](#performance-monitor-altp)
- [Campaign guide (Ctrl+Shift+Space)](#campaign-guide-ctrlshiftspace)
- [Live HUD](#live-hud)
- [Russian client](#russian-client)
- [Troubleshooting](#troubleshooting)

## Installing and running

**Without Python:** download the `.zip` from the [latest release](https://github.com/Overmiind/Poe2-lens/releases/latest), unpack it and run `PoE2Overlay.exe`.
Settings and the log are stored next to the `.exe`.

**From source:** double-click **`run.bat`**. The first run creates `.venv`, installs the requirements and downloads the currency
icons; after that it simply starts the overlay without a console. `run_debug.bat` does the same with a console and red ROI frames.

By hand:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m tools.fetch_assets            # Ex/Div/Chaos icons
python -m tools.fetch_assets --icons    # (optional) icon templates; otherwise the overlay downloads them itself
python main.py
```

Run the game in **Windowed Fullscreen**: overlays are not visible above DirectX in exclusive fullscreen.

Windows 11 hides the tray icon under the `^` arrow next to the clock; you can drag it onto the taskbar. If the overlay is already
running, starting it again offers to close the previous copy.

The `.exe` is not signed. On the first start Windows SmartScreen shows "Windows protected your PC": choose
"More info", then "Run anyway".

## Hotkeys

Hotkeys work only while the game is focused. All of them can be changed in the settings (F7).

<img src="images/settings.png" alt="Settings window" width="600">

| Hotkey | Feature |
|---|---|
| `Alt+D` | Price check of the item under the cursor |
| `Alt+S` | Scan the screen once: Expedition, Ritual, stash tab, Well of Souls, hovered item |
| `Alt+C` | Craft calculator for the item under the cursor |
| `Alt+Q` | Map info: dangerous waystone modifiers, a regex for waystones and tablets |
| `Alt+R` | Your own stash regexes: a list at the cursor, a click copies |
| `Alt+F` | Highlight the item in the open stash (Ctrl+F + its name) |
| `Alt+W` / `Alt+G` | Open the item on poe2wiki / poe2db |
| `Alt+P` | Performance monitor on / off |
| `Ctrl+wheel` | Switch stash tabs |
| `F5` / `F6` / `Ctrl+F5` | `/hideout`, `/dnd`, `/reloaditemfilter`; the "hotkey = command" list is configurable |
| `Ctrl+Alt+1` / `Ctrl+Alt+2` | Bookmarks: any "hotkey = URL" |
| `Ctrl+Shift+Space` | Show / hide the campaign guide |
| `Ctrl+Shift+P` | Speedrun timer: start / pause |
| `Ctrl+Shift+←` / `→` | Campaign: previous / next stop |
| `Ctrl+Shift+H` | Hide / show all overlay windows |
| `F7` | Settings (also a double click on the tray icon) |

## Screen scan (Alt+S)

By default the screen is read only when you press **Alt+S**. One press checks the tooltip under the cursor, the Expedition window, the
Ritual altar and the open stash tab. Expedition and Ritual price tags stay for 20 seconds (`scan_show_s`) and go out earlier if you
close the window or scroll the list; the hover price tag goes out as soon as the cursor moves. To notice that, the overlay compares
the place under the price tags with a snapshot four times a second, without text recognition, and only while price tags are visible.

It is not clear how GGG's rules treat constant screen reading, so the hotkey mode is the main one. Background scanning is available
as `scan_mode: "auto"` (F7 → Overlay).

- `5.00 Chaos ×?` means the count was not read: the price is for one piece, and the row is never marked as the best.
- Prices from 1 chaos are shown in Chaos, from half a divine with divines in brackets, from 1 divine in Div, below 1 chaos in Ex.
- A dimmed price tag means low recognition confidence or a price older than an hour.
- The first time you open Ritual, Expedition, the Well of Souls or the stash, a "Press Alt+S…" hint appears for 10 seconds. Once shown,
  that window is never checked in the background again. F7 → Overlay turns the hints off or shows them again.

**What reads the screen.** Expedition rows are read by a PP-OCR model (8 MB, downloaded on the first start), everything else by Windows
OCR. On 28 rows of real screenshots PP-OCR made no errors in 27, Windows OCR in 20. To use only Windows OCR, set `ocr_backend: "winrt"`.

## Stash value (Alt+S)

Open a tab and press **Alt+S**: every cell gets the price of its stack, and the tab total with the eight most expensive items appears on
the right. Go through the tabs pressing Alt+S on each one, and the grand total adds up at the bottom. Viewing a tab again replaces its
previous value; after 10 minutes without views the count starts over. A click, Esc, switching or closing the tab removes the prices.

- Special tabs (currency, essences, runes, soul cores, idols, Abyss, Delirium, Expedition, Ritual) and regular tabs work. No layouts are
  stored: an item is found by the dark blue background of its cell, so a new tab works by itself.
- Prices come from poe.ninja. Gear, uniques, gems and anything larger than one cell are not valued: use Alt+D for them. The number of
  items left without a price is shown below the total.
- `≥` means several items share one picture and the cheapest was taken. `×?` means the stack was not read and counts as one piece.
- Move the cursor away from the stash: the game's tooltip covers items.
- On screenshots at 1440p, 1200p and 1080p, 98 of 99 items were named correctly (the last one has no icon in this league) and 98–99
  stacks were read, with no wrong numbers. A tab takes about a second.

**Limits.** The Abyss, Delirium, Expedition and Ritual tabs were checked only on HDR-lightened screenshots (names 22 of 22, stacks 19 of
22). The 24×24 tab has not been checked on a real screenshot. Names and numbers are unreliable with HDR on. The whole stash cannot be
valued at once: PoE 2 has no public stash API, and the overlay should not switch tabs for you.

## Price check (Alt+D)

Hover an item and press **Alt+D**. The overlay sends the game one Ctrl+C, reads the item text, restores your clipboard and opens the
evaluation window next to the game's tooltip. The window never takes the focus away from the game; Esc, a click outside or another
Alt+D closes it.

**Similar items are chosen for you.** Maps are compared by drop chance, rarity and pack size, weapons by DPS, other rares by their
modifiers. If there are no exact matches, the search is relaxed one stat at a time, and the window says so:

- "Closer: 4 of 5 stats…" is a separate line for the one or two listings closer than the rest.
- "Similar from" is used when prices differ several times over. It is the start of the most expensive set of close stats, because the
  cheapest listings usually lack the thing people pay for.
- "+N to Level of all … Skills" always stays required.
- A dash instead of a tick means some of the listings may lack that stat. Each listing shows how many matched ("4/6").
- A red "No close match" line means the price belongs to similar items, not to this one.

**Filters.** Click any property or modifier to include it in the search. The number on the right is its bound (`≥ 73.8`): the wheel changes
the minimum, Shift+wheel the maximum, a wheel click resets it. Rarity, sockets, quality and item level are separate rows. The ≡ menu has
the league, Online/Any, the sale type, the number of results and Reset.

**Accuracy.** DPS and defence are compared at 20% quality, as on the trade site. Crafted, fractured and desecrated modifiers count as
the same stat. For harmful modifiers the search looks for the same harm or less.

**Uniques** show the average poe.ninja price by name and base at once, and below it a trade search with this item's rolls.

**Exchange rate** (poe.ninja): the rate, the stack total, the 7-day trend and a chart. The wheel switches between Ex, Div and Chaos.

**Trade results**: mean, median, mode and range, a histogram or a table of listings. Hover a row to see that item's card with tiers and
ranges; it makes no extra requests. Answers are cached for 30 minutes, and "Refresh?" asks trade again. If trade does not answer or the
request limit is used up, the window shows a countdown and repeats the search itself.

**Which stats drive the price**: a button below the results searches without each stat in turn and shows how far the price falls.

**Loot filter**: the bottom of the window shows which rule of your filter shows or hides the item, with its line number.

## Craft calculator (Alt+C)

Pick a ready-made goal or tick the modifiers and tiers you want. The window compares the ways to get the item, from cheap to expensive:

- **buy a finished one**: the trade price, right away;
- **craft from a white base**: the next step, chances, the average price and its spread, the currency it takes;
- **finish your own item**: if it does not pay off, the window tells you to sell it as it is;
- **buy a half-made item and finish it**: the "Find on trade" button looks for items that already have some of the modifiers and open
  slots for the rest. This is often several times cheaper than a white base.

Press `Alt+C` again after every step in the game: the plan is recalculated from what came out.

- **Included:** orbs of all three ranks, omens, essences and alloys, desecration and the Well of Souls, Fracturing Orb, catalysts,
  Forgemarks and Bloodvials, fluxes and Astrid's Creativity.
- The calculation is exact for the given weights (a Markov decision process), with prices from poe.ninja.
- **Weights are estimates.** The game files do not contain them, so all chances are approximate. Shields, swords, axes, flails and claws
  have no weights on poe2db at all; the window warns about that in red.
- "My time" is what one action is worth to you, in chaos. At 0 the cheapest plan is always thousands of clicks.
- Modifiers and weights come from poe2db and refresh themselves when the league changes.

The rules, their sources and the assumptions are in [CRAFTING.md](CRAFTING.md).

## Waystones, tablets and regexes

**Map info (`Alt+Q`)** highlights dangerous waystone modifiers in red (the list is configurable) and builds a regex that hides dangerous
waystones in the stash. On a tablet, click the modifiers you want and copy a regex that highlights tablets with any of them.

**Your own regexes (`Alt+R`)**: a click on a row copies the regex, then press Ctrl+F and Ctrl+V in the stash. Edit the list in F7 → Regex:
name, regex, a note and an optional hotkey that copies right away. The editor warns about regexes longer than 250 characters, an unclosed
quote or a hotkey that is already taken. Two regexes for Expedition tablets are included; they are for the English client.

## Well of Souls

Press `Alt+S` with the window open. Next to each offered modifier the overlay writes whose it is ("Amanamu · 8–16" comes only from
desecration) or its tier ("T7 of 8 · 9–12"). So far this works only with the English client.

## Trade Companion

A panel with trade notifications from `Client.txt`: incoming and outgoing requests, price, time, and whether the player has joined your
area. Buttons invite, trade, kick, whisper and travel to the seller's hideout; replies are configurable and support
`{player} {item} {price} {league}`. One click is always one action in the game. A click on the item name highlights its cell in the stash.

## Performance monitor (Alt+P)

**Alt+P** turns on a panel over the game and session recording. A click on the panel opens the report: how many frame drops there were
and why, charts with a shared time axis and a list by minute. The wheel zooms, dragging pans, a double click shows the whole session.

<img src="images/perf_panel.png" alt="Performance panel over the game" width="360">

| Recorded twice a second | Source |
|---|---|
| Time of every frame, FPS, 1% low, whether the game waited for the GPU | PresentMon (Intel, MIT): Windows events about presented frames |
| CPU: load, the busiest game thread, clock, drivers (DPC), other programs | Windows |
| GPU: load, temperature, clock, power, video memory, why the clock dropped | NVIDIA driver (NVML) |
| CPU and SSD temperature, free memory, disk response, battery power | Windows |
| Ping of the game server and the router, losses | ICMP; the server address comes from `Client.txt` |
| Zone loading, "Insufficient VRAM", disconnects | `Client.txt` |

- A **drop** is a frame 2.5 times longer than usual (and at least 20 ms) or FPS below 70% of the last minute's usual value.
- The **cause is a likely one**: it is what was unusual at that moment. If nothing stands out, the report says so.
- **FPS needs a permission.** Windows gives frame events to administrators and to the "Performance Log Users" group. The "Allow" button in
  the report adds you to it (one UAC prompt); it works after the next Windows sign-in. To leave the group, run
  `net localgroup "Performance Log Users" <user> /delete` as administrator.
- PresentMon 2.6.1 is downloaded from Intel's GitHub and runs only if its checksum matches. Nothing is injected into the game.
- AMD and Intel GPUs: only load and video memory, without temperature and clocks.
- Sessions are stored in `.cache/perf` (the last 30, about 5 MB per hour).

**Limits.** This has not been checked in a running game: PresentMon was checked on a recording from its own tests, and the causes on an
artificial session.

## Campaign guide (Ctrl+Shift+Space)

One window that follows `Client.txt` by itself. ◉ collapses it into a strip with your zone, power-ups, the next step and the timer.

| Tab | What it does |
|---|---|
| **Campaign** | Act map (★ permanent bonus, ◆ gem or item, ⚡ great XP). The zone switches by itself, steps are ticked from NPC lines, and skipped boss bonuses go to "⚠ Possibly skipped". |
| **Build** | A build guide that follows your level: gems of the stage, what changes next, the passive tree, ascendancy, gear stats, quest rewards. |
| **XP** | The experience multiplier in the current zone, bars for nearby zone levels, waystone tiers with full experience. |
| **Regex** | Search strings for vendors, the stash and relics, with a 250-character counter. |
| **Timer** | A campaign speedrun with automatic splits by act, a personal best and best segments. |

To use your own data, put an edited `route.json`, `levels.json`, `vendor.json`, `relics.json`, `build.json` or `passivetree.json` into a
`companion_data` folder next to `main.py`. It takes precedence over `assets/companion`.

## Live HUD

A map timer, gold, experience, profit and loot. Divines per hour count only time on maps. Loot comes from ground labels (a click on a label
and its disappearance) or from comparing the inventory before and after a map. The HUD reads the screen in the background even in hotkey
mode, so it is off until you turn it on.

## Russian client

Price check, wiki, poe2db, Map info and the stash search also work with the Russian client: the language is detected from the item text. On
the first Russian item the overlay downloads name tables to `.cache/ru_client.json` and refreshes them weekly. Items are shown in
English, because that is how trade and poe.ninja search for them. Screen reading switches to Russian after the first Russian item; to do
it right away, use F7 → Overlay → "Game client language".

The interface language follows Windows and can be changed in F7 → General. Other languages are not supported.

## Troubleshooting

- **"No item under the cursor"**: the game did not answer Ctrl+C. Hover the item and try again.
- **Nothing is visible over the game**: switch the game to Windowed Fullscreen.
- **OCR does not work**: install the English OCR language pack in Windows: Settings → Time & Language → Language.
- **The map timer, Trade Companion or the guide do nothing**: check the path to `Client.txt` in F7 → General.
- **Prices are in the wrong place**: if you changed UI Scale in the game, set `ui_scale`, or calibrate the areas as described in
  [ARCHITECTURE.md](ARCHITECTURE.md#roi-calibration).
- Errors are written to `.cache/overlay.log`. It may contain local paths, so read it before you share it.
