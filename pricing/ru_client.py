"""Russian client: the item text from Ctrl+C -> the same text in English.

The rest of the code (trade, poe.ninja, dangerous modifiers, guide) works with English names, so the translation happens
once, before parsing (``parse_item`` calls ``to_english`` itself).

The tables come from the game files as published by repoe-fork.github.io: item names by id and modifier templates with
number placeholders ("Добавляет от {0} до {1} …"). The data belongs to GGG, so it is not part of the repository: it is
downloaded in the background on the first Russian item and kept in ``.cache/ru_client.json``. The headers ("Редкость:",
"Уровень предмета:") are below, checked against client_strings from Exiled Exchange 2 (MIT).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Callable

import httpx
from rapidfuzz import fuzz, process

log = logging.getLogger(__name__)

REPOE = "https://repoe-fork.github.io/poe2"
TRADE = "https://{host}.pathofexile.com/api/trade2/data/{name}"
STAT_FILES = ("stat_descriptions", "map_stat_descriptions", "endgame_map_stat_descriptions",
              "tablet_stat_descriptions", "sanctum_relic_stat_descriptions", "expedition_relic_stat_descriptions")
MAX_AGE_S = 7 * 86400
VERSION = 2

RARITY = {"Обычный": "Normal", "Волшебный": "Magic", "Редкий": "Rare", "Уникальный": "Unique", "Камень": "Gem",
          "Валюта": "Currency", "Гадальная карта": "Divination Card", "Задание": "Quest"}
STATES = {"Осквернено": "Corrupted", "Дважды осквернено": "Twice Corrupted", "Неопознано": "Unidentified",
          "Отражено": "Mirrored", "Освящено": "Sanctified", "Неизменяемый": "Unmodifiable",
          "Расколотый предмет": "Fractured Item"}
PROPS = {
    "Уровень предмета": "Item Level", "Уровень": "Level", "Размер стопки": "Stack Size", "Гнезда": "Sockets",
    "Гнёзда": "Sockets", "Качество": "Quality", "Физический урон": "Physical Damage",
    "Урон от стихий": "Elemental Damage", "Урон от молнии": "Lightning Damage", "Урон от холода": "Cold Damage",
    "Урон от огня": "Fire Damage", "Урон хаосом": "Chaos Damage", "Шанс крит. попадания": "Critical Hit Chance",
    "Атак в секунду": "Attacks per Second", "Броня": "Armour", "Уклонение": "Evasion Rating",
    "Энергетический щит": "Energy Shield", "Рунический барьер": "Runic Ward", "Шанс блока": "Block Chance",
    "Дух": "Spirit", "Время перезарядки": "Reload Time", "Ячейки оберегов": "Charm Slots", "Радиус": "Radius",
    "Примечание": "Note", "Уровень области": "Area Level", "Дарует умение": "Grants Skill",
    "Уровень путевого камня": "Waystone Tier", "Уровень монстров": "Monster Level",
    "Доступно возрождений": "Revives Available", "Размер групп монстров": "Pack Size",
    "Волшебные монстры": "Magic Monsters", "Редкие монстры": "Rare Monsters",
    "Шанс выпадения путевого камня": "Waystone Drop Chance", "Редкость предметов": "Item Rarity",
    "Редкость монстров": "Monster Rarity", "Эффективность монстров": "Monster Effectiveness",
}
OLD_CLASSES = {"Обувь": "Boots"}             # what the class was called in early versions
_REQ_WORDS = (("Уровень", "Level"), ("Сила", "Strength"), ("Ловкость", "Dexterity"), ("Интеллект", "Intelligence"))

_MARKUP = re.compile(r"\[(?:[^\]|]*\|)?([^\]|]*)\]")            # "[Attack|атакам]" -> "атакам"
_STYLE = re.compile(r"<[^<>]*>\{\{(.*?)\}\}", re.S)               # "<nemesismod>{{text}}" -> "text"
_LOCAL = re.compile(r"\s*\((?:Local|На предмете)\)", re.I)
_SLOT = re.compile(r"\{(\d+)[^}]*\}")
_NUM = re.compile(r"[+-]?\d+(?:[.,]\d+)?")
_ANY_NUM = re.compile(r"[+-]?(?:\{\d+[^}]*\}|\d+(?:[.,]\d+)?)")
_TAIL = re.compile(r"\s*\((?:implicit|rune|enchant|crafted|fractured|desecrated|augmented|unmet)\)\s*$", re.I)
_UNID = re.compile(r"^Неопознано(?:\s*\(Ранг\s*(\d+)\))?$")
_UNSCALABLE = re.compile(r"(?:\([^()\d]+-[^()\d]+\))?\s+— Неизменяемое значение$")
_ADV_RANGE = re.compile(r"(?<=\d)\([+-]?\d+(?:[.,]\d+)?(?:-[+-]?\d+(?:[.,]\d+)?)?\)")
_CYRILLIC = re.compile("[А-Яа-яЁё]")
# Latin look-alikes that OCR puts into Russian words
_LOOKALIKE = str.maketrans("ABCEHKMOPTXYaceopxyk", "АВСЕНКМОРТХУасеорхук")
_DIGIT_LIKE = str.maketrans("ЗзОоOoIl|", "330000111")
_OCR_COUNT = re.compile(r"^\s*([\dЗзОоOoIl|]{1,4})\s*[xXхХ×]\s+|\s*\(\s*([\dЗзОоOoIl|]{1,4})\s*\)[\s)\].,|]*$"
                        r"|\s+[xXхХ×]\s*(\d{1,4})\s*$")
_OCR_LEVEL = re.compile(r"\(?\s*уровень\s*:?\s*(\d{1,2})\s*\)?", re.I)
_OCR_STACK = re.compile(r"размер\s*стопки\s*[:;.]?\s*([\d\s.,]+?)\s*/\s*([\d\s.,]+)", re.I)
_SPACED = re.compile(r"(?<=\d)[  ](?=\d{3})")


def is_russian(text: str | None) -> bool:
    return bool(text) and "Редкость:" in text


def _letters(text: str) -> str:
    """Key for OCR text: only letters and digits, without spaces, case and the е/ё difference."""
    return re.sub(r"[^a-zа-я0-9]", "", text.casefold().replace("ё", "е"))


def _shape(text: str) -> str:
    """Template key: all numbers and their placeholders are "#"."""
    return " ".join(_ANY_NUM.sub("#", text).casefold().split())


# ============================================================================ tables
class RuTables:
    def __init__(self, data: dict):
        self.classes: dict[str, str] = data["classes"]
        self.bases: dict[str, str] = data["bases"]
        self.uniques: dict[str, str] = data["uniques"]
        self.zones: dict[str, str] = data["zones"]
        self._bases_ci = {k.casefold(): k for k in self.bases}
        self._uniques_ci = {k.casefold(): v for k, v in self.uniques.items()}
        # [Russian, English, 1 for a local stat] with {0}, {1} in place of the numbers
        self.stats: list[list] = data["stats"]
        self._by_shape: dict[str, list[int]] = defaultdict(list)
        for i, (ru, _en, _local) in enumerate(self.stats):
            self._by_shape[_shape(ru)].append(i)
        self._ocr_names: dict[str, str] | None = None
        self._ocr_mods: dict[str, int] | None = None
        self.max_lines = max((ru.count("\n") + 1 for ru, _, _ in self.stats), default=1)

    # --- names
    def base(self, name: str) -> str | None:
        """The Russian base name inside an item name ("Прочное Сапфировое кольцо дракона"); the longest one."""
        low = name.casefold()
        if low in self._bases_ci:
            return self._bases_ci[low]
        found = [b for b in self._bases_ci if b in low and re.search(rf"(?<!\w){re.escape(b)}(?!\w)", low)]
        return self._bases_ci[max(found, key=len)] if found else None

    def unique(self, name: str) -> str | None:
        return self._uniques_ci.get(name.casefold())

    # --- text from the screen (OCR): it has errors, so the search is fuzzy
    FUZZY, MARGIN = 88.0, 3.0

    def name_from_ocr(self, text: str) -> str | None:
        """Item name -> the English one. If the second candidate is almost as close, it is a guess: None."""
        if self._ocr_names is None:
            self._ocr_names = {_letters(k): v for src in (self.bases, self.uniques) for k, v in src.items()}
        key = _letters(text.translate(_LOOKALIKE))
        if key in self._ocr_names or len(key) < 4:
            return self._ocr_names.get(key)
        top = process.extract(key, self._ocr_names.keys(), scorer=fuzz.ratio, score_cutoff=self.FUZZY, limit=2)
        if not top or (len(top) > 1 and top[0][1] - top[1][1] < self.MARGIN):
            return None
        # "(Уровень 18)" and "(Уровень 19)" differ by one digit: digits must match exactly
        return self._ocr_names[top[0][0]] if re.findall(r"\d+", top[0][0]) == re.findall(r"\d+", key) else None

    def mod_from_ocr(self, text: str) -> str | None:
        """Modifier -> the English text with the same numbers."""
        def key(s: str) -> str:
            return re.sub(r"\d", "", _letters(_ANY_NUM.sub("", s)))
        if self._ocr_mods is None:
            self._ocr_mods = {}
            for i, (ru, _en, _local) in enumerate(self.stats):
                self._ocr_mods.setdefault(key(ru), i)
        k = key(text.translate(_LOOKALIKE))
        m = process.extractOne(k, self._ocr_mods.keys(), scorer=fuzz.ratio, score_cutoff=self.FUZZY) if len(k) >= 6 else None
        if m is None:
            return None
        ru, en, _ = self.stats[self._ocr_mods[m[0]]]
        slots, values = [x.group(1) for x in _SLOT.finditer(ru)], _NUM.findall(text)
        if len(slots) != len(values):
            return None                           # a number was lost: the modifier values are unknown
        by_slot = dict(zip(slots, values))
        return _SLOT.sub(lambda x: by_slot.get(x.group(1), "").replace(",", "."), en).replace("\n", " ")

    # --- modifiers
    def mod(self, text: str, weapon: bool = False) -> str | None:
        """weapon: of two stats with the same Russian text (life leech on a weapon and on gloves), the local one is
        right for a weapon."""
        found = []
        for i in self._by_shape.get(_shape(text), ()):
            ru, en, local = self.stats[i]
            slots: list[str] = []
            parts, pos = [], 0
            for m in _SLOT.finditer(ru):
                parts += [re.escape(ru[pos:m.start()]), r"([+-]?\d+(?:[.,]\d+)?)"]
                slots.append(m.group(1))
                pos = m.end()
            pattern = "".join(parts + [re.escape(ru[pos:])])
            pattern = re.sub(r"(?:\\?\s)+", r"\\s+", pattern)
            if hit := re.fullmatch(pattern, text, re.I):
                found.append((len(slots), bool(local) != weapon, i, dict(zip(slots, hit.groups())), en))
        if not found:
            return None
        # fewer number placeholders means more constant numbers matched literally; after that, table order
        *_, values, en = min(found, key=lambda f: f[:3])
        return _SLOT.sub(lambda m: values.get(m.group(1), "").replace(",", "."), en).replace("\n", " ")


# ============================================================================ translation
def translate(text: str, t: RuTables) -> tuple[str, str]:
    """-> (English text, Russian name for the stash search)."""
    blocks = [[l.strip() for l in b.strip().splitlines() if l.strip()]
              for b in re.split(r"^-{4,}\s*$", text.replace("\r\n", "\n"), flags=re.M)]
    blocks = [b for b in blocks if b]
    head, names, rarity = [], [], ""
    for line in blocks[0]:
        key, sep, value = line.partition(":")
        value = value.strip()
        if sep and key == "Класс предмета":
            head.append(f"Item Class: {t.classes.get(value) or OLD_CLASSES.get(value, value)}")
        elif sep and key == "Редкость":
            rarity = RARITY.get(value, value)
            head.append(f"Rarity: {rarity}")
        elif not (line.startswith("Вы не можете использовать") and rarity):
            names.append(line)
    local = ""
    if names:
        base = t.base(names[-1])
        en_base = t.bases[base] if base else names[-1]
        local = base or names[-1]
        if len(names) > 1:
            unique = t.unique(names[0]) if rarity == "Unique" else None
            if rarity == "Unique":
                local = names[0]
            names = [unique or names[0], en_base]
        else:
            names = [en_base]
    out = ["\n".join(head + names)]
    weapon = any(l.startswith("Атак в секунду:") for b in blocks for l in b)
    for block in blocks[1:]:
        if lines := _block(block, t, weapon):
            out.append("\n".join(lines))
    return "\n--------\n".join(out), local


def _block(block: list[str], t: RuTables, weapon: bool = False) -> list[str]:
    block = [l for l in (_UNSCALABLE.sub("", _ADV_RANGE.sub("", l)) for l in block) if not (l.startswith("{") and l.endswith("}"))]
    if not block:
        return []
    if len(block) == 1:
        if m := _UNID.match(block[0]):
            return [f"Unidentified (Tier {m.group(1)})" if m.group(1) else "Unidentified"]
        if block[0] in STATES:
            return [STATES[block[0]]]
    if block[0].startswith(("Требуется", "Требования")):
        req = " ".join(block)
        for ru, en in _REQ_WORDS:
            req = req.replace(ru, en)
        return [re.sub(r"^Требу\w+:?", "Requires:", re.sub(r"^Требования:?", "Требуется:", req))]
    out: list[str] = []
    i = 0
    while i < len(block):
        # a modifier may take several lines: try the longest piece first
        for n in range(min(t.max_lines, len(block) - i), 0, -1):
            lines = block[i:i + n]
            tail = _TAIL.search(lines[-1])
            en = t.mod("\n".join(_TAIL.sub("", l) for l in lines), weapon)
            if en is not None:
                out.append(en + (tail.group(0) if tail else ""))
                i += n
                break
        else:
            out.append(_property(block[i], t))
            i += 1
    return out


def _property(line: str, t: RuTables) -> str:
    key, sep, value = line.partition(":")
    if not sep or key.strip() not in PROPS:
        return line
    name, value = PROPS[key.strip()], _SPACED.sub("", value.strip())
    if name == "Note":
        return f"{name}: {value}"
    if name == "Grants Skill":
        m = re.match(r"^Уровень (\d+) (.+)$", value)
        level, skill = (f"Level {m.group(1)} ", m.group(2)) if m else ("", value)
        base = t.base(skill)
        return f"{name}: {level}{t.bases[base] if base else skill}"
    return f"{name}: " + re.sub(r"(?<=\d),(?=\d{1,2}(?!\d))", ".", value)


# ============================================================================ building the tables
def _clean(s: str) -> str:
    return _STYLE.sub(r"\1", _MARKUP.sub(r"\1", s))


def _numbered(s: str) -> str:
    """Trade text "# to # Damage" -> "{0} to {1} Damage"."""
    n = iter(range(99))
    return re.sub("#", lambda _m: "{%d}" % next(n), _LOCAL.sub("", s)).strip()


def _entries(get, name: str) -> list[list[dict]]:
    return [[e for g in get(TRADE.format(host=h, name=name))["result"] for e in g["entries"]] for h in ("ru", "www")]


def build(get) -> dict:
    """get(url) -> parsed JSON. Returns compact tables for the cache."""
    def pair(name: str):
        return get(f"{REPOE}/Russian/{name}.min.json"), get(f"{REPOE}/{name}.min.json")

    def names(name: str) -> dict[str, str]:
        ru, en = pair(name)
        out: dict[str, str] = {}
        for k, x in en.items():
            a, b = (ru.get(k) or {}).get("name"), x.get("name")
            if a and b:
                out.setdefault(a, b)
        return out

    data = {"version": VERSION, "classes": names("item_classes"), "bases": names("base_items"),
            "uniques": names("uniques"), "zones": names("world_areas")}
    on_trade: list[list[str]] = []
    other: list[list[str]] = []
    seen = set()
    for f in STAT_FILES:
        ru, en = pair(f"stat_translations/{f}")
        en_by_id = {tuple(x["ids"]): x for x in en}
        for x in ru:
            e = en_by_id.get(tuple(x["ids"]))
            if e is None or len(x.get("Russian", ())) != len(e.get("English", ())):
                continue
            for a, b in zip(x["Russian"], e["English"]):
                p = (_clean(a["string"]).strip(), _clean(b["string"]).strip())
                if all(p) and p not in seen:
                    seen.add(p)
                    local = int(x["ids"][0].startswith("local_"))
                    (on_trade if e.get("trade_stats") else other).append([*p, local])
    data["stats"] = on_trade + other             # when the Russian text is the same, the stat from trade matters more
    # what repoe lacks comes from the trade reference data in both languages
    try:
        # stats go by id: "Активирует …", "Малые пассивные умения в радиусе также дают: …"
        known = {_shape(ru) for ru, _en, _local in data["stats"]}
        ru, en = _entries(get, "stats")
        en_text = {e["id"]: e["text"] for e in en}
        for e in ru:
            p = (_numbered(e["text"]), _numbered(en_text.get(e["id"], "")))
            if all(p) and p not in seen and (_shape(p[0]) not in known or _NUM.search(_SLOT.sub("", p[0]))):
                seen.add(p)
                data["stats"].append([*p, 0])
        # uniques (relics, tablets) have no id, and the order is shifted in places: a pair is trusted only if the base
        # matches too
        for a, b in zip(*(get(TRADE.format(host=h, name="items"))["result"] for h in ("ru", "www"))):
            for x, y in zip(a["entries"], b["entries"]):
                if x.get("name") and y.get("name") and data["bases"].get(x["type"]) == y["type"]:
                    data["uniques"].setdefault(x["name"], y["name"])
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        log.warning("russian names from trade: %s", exc)
    return data


def _download() -> dict:
    with httpx.Client(timeout=60, follow_redirects=True, headers={"User-Agent": "poe2-overlay/0.2"}) as c:
        def get(url: str):
            r = c.get(url)
            r.raise_for_status()
            return r.json()
        return build(get)


# ============================================================================ state
_lock = threading.Lock()
_path: Path | None = None
_tables: RuTables | None = None
_thread: threading.Thread | None = None
failed = False                       # the last download failed
# the tables have arrived, so the client is Russian; called from a background thread
on_ready: list[Callable[[], None]] = []


def configure(cache_dir: Path, russian: bool = False) -> None:
    """At start: if the tables are already downloaded (the client is Russian), read them in the background. russian:
    the settings say the client is Russian, so download without waiting for a Russian item."""
    global _path
    _path = cache_dir / "ru_client.json"
    if russian or _path.exists():
        request()


def tables() -> RuTables | None:
    return _tables


def request() -> None:
    """Read the tables from the cache or download them, in the background. Calling it again while loading does no
    harm."""
    global _thread
    with _lock:
        if _path is None or _tables is not None or (_thread is not None and _thread.is_alive()):
            return
        _thread = threading.Thread(target=_work, name="ru-tables", daemon=True)
        _thread.start()


def _work() -> None:
    global _tables, failed
    fresh = False
    try:
        data = json.loads(_path.read_text(encoding="utf-8"))
        if data.get("version") == VERSION:
            _tables = RuTables(data)
            fresh = time.time() - _path.stat().st_mtime < MAX_AGE_S
            _ready()
    except (OSError, ValueError, KeyError):
        pass
    if fresh:
        return
    try:
        data = _download()
        new = RuTables(data)
        _path.parent.mkdir(parents=True, exist_ok=True)
        tmp = _path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_path)
        first, _tables, failed = _tables is None, new, False
        if first:
            _ready()
        log.info("russian tables: %d items, %d uniques, %d stats", len(new.bases), len(new.uniques), len(new.stats))
    except Exception as exc:
        failed = _tables is None
        log.warning("russian tables download failed: %s", exc)


def _ready() -> None:
    for cb in on_ready:
        try:
            cb()
        except Exception:
            log.exception("russian client listener failed")


def zone(name: str) -> str:
    """"Берег" -> the English zone name: the campaign route knows only those."""
    if not re.search("[А-Яа-яЁё]", name):
        return name
    if _tables is None:
        request()
        return name
    return _tables.zones.get(name, name)


def item_line(text: str) -> str:
    """A line from the screen: "Сфера хаоса (3)" -> "3x Chaos Orb", "Неогранённый камень умения (уровень 19)" ->
    "Uncut Skill Gem (Level 19)". Lines that are not Russian or not recognized stay as they are."""
    if not _CYRILLIC.search(text) or _tables is None:
        return text
    m = _OCR_COUNT.search(text)
    rest = text[:m.start()] + text[m.end():] if m else text
    name = _tables.name_from_ocr(rest)
    if name is None and (lvl := _OCR_LEVEL.search(rest)):
        base = _tables.name_from_ocr(rest[:lvl.start()] + rest[lvl.end():])
        name = f"{base} (Level {lvl.group(1)})" if base else None
    if name is None:
        return text
    return f"{next(g for g in m.groups() if g).translate(_DIGIT_LIKE)}x {name}" if m else name


def tooltip_text(text: str) -> str:
    """Tooltip rows below the header: stack size and level."""
    if not _CYRILLIC.search(text):
        return text
    return _OCR_LEVEL.sub(r"Level: \1", _OCR_STACK.sub(r"Stack Size: \1/\2", text))


def mod_line(text: str) -> str:
    """A modifier from the screen -> the English one; unrecognized ones stay as they are."""
    if not _CYRILLIC.search(text) or _tables is None:
        return text
    return _tables.mod_from_ocr(text) or text


def currency(name: str) -> str:
    """"Сфера хаоса" -> "Chaos Orb"; everything else stays as it is."""
    return _tables.bases.get(name, name) if _tables is not None else name


def to_english(text: str) -> tuple[str, str] | None:
    """None: the tables are not there yet (the download has been started)."""
    t = _tables
    if t is None:
        request()
        return None
    return translate(text, t)
