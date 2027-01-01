"""Russian client: translation of the item text. The tables are a small excerpt in the repoe and trade formats."""
import pytest

from core.log_watcher import Died, LevelUp, Whisper, ZoneEntered, parse_line
from modules.trade_companion import parse_trade
from modules.waystone_regex import danger_regex_ru
from pricing import ru_client
from pricing.item_text import parse_item
from pricing.trade_api import prop_filters

STATS = [  # id, Russian, English
    ("base_maximum_life", "{0} к максимуму здоровья", "{0} to maximum Life"),
    ("base_fire_res", "{0}% к сопротивлению [Resistances|огню]", "{0}% to [Resistances|Fire Resistance]"),
    ("added_phys", "Добавляет от {0} до {1} [Physical|физического] урона к [Attack|атакам]",
     "Adds {0} to {1} [Physical] Damage to [Attack|Attacks]"),
    ("swapped", "За {1} секунд восстанавливает {0} маны", "Recover {0} Mana over {1} seconds"),
    ("per_dex", "{0}% повышение скорости атаки за каждые 20 ловкости", "{0}% increased Attack Speed per 20 Dexterity"),
    ("attack_speed", "{0}% снижение скорости атаки", "{0}% reduced Attack Speed"),
    ("life_leech", "{0}% физического урона от атак похищается в виде здоровья",
     "Leech {0}% of Physical Attack Damage as Life"),
    ("local_life_leech", "{0}% физического урона от атак похищается в виде здоровья",
     "Leeches {0}% of Physical Damage as Life"),
    ("two_lines", "Меняется каждые 5 секунд:\n{0}% увеличение брони", "Alternating every 5 seconds:\n{0}% increased Armour"),
    ("curse", "Монстры накладывают проклятия", "Monsters inflict Curses"),
    ("safe", "Монстры дают больше опыта", "Monsters grant more Experience"),
]
BASES = {"Sapphire Ring": "Кольцо с сапфиром", "Ring": "Кольцо", "Crude Bow": "Грубый лук",
         "Divine Orb": "Божественная сфера", "Urn Relic": "Урна"}


def fake_get(url: str):
    ru = "/Russian/" in url or "//ru." in url
    if "base_items" in url:
        return {e: {"name": r if ru else e} for e, r in BASES.items()}
    if "uniques" in url:
        return {"1": {"name": "Астраментис" if ru else "Astramentis"}}
    if "world_areas" in url:
        return {"G1_1": {"name": "Берег реки" if ru else "The Riverbank"}}
    if "item_classes" in url:
        return {"Ring": {"name": "Кольца" if ru else "Rings"}}
    if url.endswith("/stat_descriptions.min.json"):
        lang = "Russian" if ru else "English"
        return [{"ids": [i], lang: [{"string": r if ru else e}], "trade_stats": [{}]} for i, r, e in STATS]
    if url.endswith("data/stats"):
        return {"result": [{"entries": [{"id": "enchant.1", "text": "Активирует Разорение" if ru else "Allocates Ruin"}]}]}
    if url.endswith("data/items"):
        names = [("Урна", "Последнее пламя"), ("Кольцо", "Чужое имя")] if ru else \
                [("Urn Relic", "The Last Flame"), ("Sapphire Ring", "Wrong Pair")]
        return {"result": [{"entries": [{"type": t, "name": n} for t, n in names]}]}
    return []


@pytest.fixture
def tables(monkeypatch):
    t = ru_client.RuTables(ru_client.build(fake_get))
    monkeypatch.setattr(ru_client, "_tables", t)
    return t


def item(*blocks: str):
    return parse_item("\n--------\n".join(blocks))


def test_rare_ring(tables):
    text = ("Класс предмета: Кольца\nРедкость: Редкий\nМрачный Виток\nКольцо с сапфиром", "Требуется: Уровень 40",
            "Уровень предмета: 79", "+19% к сопротивлению огню (implicit)",
            "+82 к максимуму здоровья\nДобавляет от 3 до 7 физического урона к атакам\n12% снижение скорости атаки",
            "Осквернено")
    it = item(*text)
    assert (it.item_class, it.rarity_key, it.base_type) == ("Rings", "rare", "Sapphire Ring")
    assert it.item_level == 79 and it.required_level == 40 and it.corrupted
    assert [(m.text, m.kind) for m in it.mods] == [
        ("+19% to Fire Resistance", "implicit"), ("+82 to maximum Life", "explicit"),
        ("Adds 3 to 7 Physical Damage to Attacks", "explicit"), ("12% reduced Attack Speed", "explicit")]
    assert it.local_name == "Кольцо с сапфиром" and "Редкость" in it.raw


def test_mod_details(tables):
    # order of the numbers
    assert tables.mod("За 5 секунд восстанавливает 30 маны") == "Recover 30 Mana over 5 seconds"
    assert tables.mod("8% повышение скорости атаки за каждые 20 ловкости") == "8% increased Attack Speed per 20 Dexterity"
    # 20 is part of the modifier
    assert tables.mod("8% повышение скорости атаки за каждые 10 ловкости") is None
    assert tables.mod("Меняется каждые 5 секунд:\n9% увеличение брони") == "Alternating every 5 seconds: 9% increased Armour"
    assert tables.mod("Активирует Разорение") == "Allocates Ruin"                                     # only on trade
    assert tables.unique("Последнее пламя") == "The Last Flame" and tables.unique("Чужое имя") is None


def test_weapon_uses_local_stat(tables):
    leech = "8,5(7-9)% физического урона от атак похищается в виде здоровья"
    bow = item("Класс предмета: Луки\nРедкость: Волшебный\nПрочный грубый лук волка",
               "Физический урон: 50-100 (augmented)\nАтак в секунду: 1,25", "Уровень предмета: 5",
               '{ Префикс "Прочный" (Уровень: 1) — Урон }\n' + leech)
    assert bow.base_type == "Crude Bow" and bow.mods[0].text == "Leeches 8.5% of Physical Damage as Life"
    assert {p.id: p.value for p in prop_filters(bow)}["dps"] == 112.5
    ring = item("Класс предмета: Кольца\nРедкость: Редкий\nА\nКольцо с сапфиром", "Уровень предмета: 5", leech)
    assert ring.mods[0].text == "Leech 8.5% of Physical Attack Damage as Life"


def test_unique_currency_and_unknown(tables):
    u = item("Класс предмета: Кольца\nРедкость: Уникальный\nАстраментис\nКольцо с сапфиром", "Уровень предмета: 80",
             "Непонятный мод 5")
    assert (u.name, u.base_type, u.local_name) == ("Astramentis", "Sapphire Ring", "Астраментис")
    assert u.mods[0].text == "Непонятный мод 5"                       # it is not lost: the window says "Not on trade"
    c = item("Класс предмета: Валюта\nРедкость: Валюта\nБожественная сфера", "Размер стопки: 1 234/10")
    assert c.name == "Divine Orb" and c.stack == (1234, 10)


def test_unidentified(tables):
    it = item("Класс предмета: Кольца\nРедкость: Редкий\nКольцо с сапфиром высокого качества", "Уровень предмета: 80",
              "Неопознано (Ранг 3)")
    assert it.unidentified and it.base_type == "Sapphire Ring" and not it.mods


def test_english_states_and_superior():
    it = item("Item Class: Rings\nRarity: Rare\nSuperior Sapphire Ring", "Item Level: 80", "Unidentified (Tier 4)")
    assert it.unidentified and not it.mods and it.base_type == "Sapphire Ring"
    assert item("Item Class: Rings\nRarity: Rare\nA\nRing", "Twice Corrupted").corrupted
    assert item("Item Class: Stackable Currency\nRarity: Currency\nExceptional Verisium").name == "Exceptional Verisium"


def test_tables_not_ready_starts_download(monkeypatch):
    calls = []
    monkeypatch.setattr(ru_client, "_tables", None)
    monkeypatch.setattr(ru_client, "request", lambda: calls.append(1))
    assert item("Класс предмета: Кольца\nРедкость: Редкий\nА\nКольцо") is None and calls


def test_danger_regex_ru(tables):
    corpus = ["monsters inflict curses", "monsters grant more experience"]
    rx = danger_regex_ru(["inflict curses"], corpus, tables.stats)
    token = rx.strip('"!')
    assert token in "монстры накладывают проклятия" and token not in "монстры дают больше опыта"


# Real texts from players in Exiled Exchange 2 issues (1136 and 677): a Russian client, with a choice of item names
REAL_HELMET = """Класс предмета: Шлемы
Редкость: Редкий
Агоническая корона
Кольцо с сапфиром
--------
Энергетический щит: 266 (augmented)
--------
Требуется: Уровень 80, 115 (unmet) Инт
--------
Уровень предмета: 81
--------
{ Префикс "Живой" (Уровень: 3) — Здоровье }
+42(42-47) к максимуму здоровья
{ Суффикс "вулкана" (Уровень: 3) — Стихийный, Огонь, Сопротивление }
+33(31-35)% к сопротивлению огню
"""


def test_real_texts(tables):
    it = parse_item(REAL_HELMET)
    assert it.required_level == 80 and [m.text for m in it.mods] == ["+42 to maximum Life", "+33% to Fire Resistance"]
    en_names = parse_item(REAL_HELMET.replace("Шлемы", "Обувь").replace("Кольцо с сапфиром", "Daggerfoot Shoes"))
    assert (en_names.item_class, en_names.base_type) == ("Boots", "Daggerfoot Shoes")


def test_unscalable_suffix(tables):
    ru = REAL_HELMET + "Активирует Разорение(Аметист-Топаз) — Неизменяемое значение"
    assert parse_item(ru).mods[-1].text == "Allocates Ruin"
    en = item("Item Class: Belts\nRarity: Rare\nA\nBelt", "Legacy of Jade(Amethyst-Topaz) — Unscalable Value")
    assert en.mods[0].text == "Legacy of Jade"


def test_russian_trade_whispers():
    """The texts come from trade itself (the listing's whisper field) for sellers with the Russian and the English
    client."""
    n = parse_trade('Здравствуйте, хочу купить у вас Железное кольцо облаков за 1 transmute в лиге Conquerors of Wraeclast '
                    '(секция "Торговля"; позиция: 3 столбец, 1 ряд)', True, "A")
    assert (n.item, n.price, n.tab, n.left, n.top) == ("Железное кольцо облаков", "1 transmute", "Торговля", 3, 1)
    b = parse_trade("Здравствуйте, хочу купить у вас 10 Сфера хаоса за 2 Сфера возвышения в лиге Conquerors of Wraeclast",
                    True, "A")
    assert (b.item_amount, b.item, b.price) == ("10", "Сфера хаоса", "2 Сфера возвышения")
    e = parse_trade("Hi, I'd like to buy your 10 Chaos Orb for my 2 Exalted Orb in Conquerors of Wraeclast", True, "A")
    assert (e.item, e.price, e.league) == ("Chaos Orb", "2 Exalted Orb", "Conquerors of Wraeclast")


def test_russian_zones(tables):
    pre = "2026/12/22 10:00:00 1 bad [INFO Client 1] : "
    assert parse_line(pre + "<<set:MS>><<set:M>><<set:S>>Вы вошли в область Берег реки.") == ZoneEntered("The Riverbank")
    assert parse_line(pre + "Вася был повержен.") == Died("Вася")


def test_russian_log_lines():
    pre = "2026/12/22 10:00:00 1 2 [INFO Client 1] "
    assert parse_line(pre + ": Вася (Наёмник) достигает 12 уровня") == LevelUp("Вася", "Наёмник", 12)
    assert parse_line(pre + "@От кого <G> Петя: привет") == Whisper(True, "Петя", "привет")
    assert parse_line(pre + "@Кому Петя: привет") == Whisper(False, "Петя", "привет")
