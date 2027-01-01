"""Interface language: ``tr("Search")`` -> "Искать". The key is the English string; without a translation it stays as it
is.

The overlay's windows are translated. Item names, modifiers and the guide (campaign route, build) stay in English:
trade, poe.ninja and the guide's sources work with them. The ``ui_language`` setting: auto follows the Windows language.
"""
from __future__ import annotations

import re

from PySide6.QtCore import QLocale

LANGUAGES = ("auto", "en", "ru")
_lang = "en"


def setup(setting: str = "auto") -> str:
    """Called at start and after the settings are saved; windows that are already open get translated when they are
    rebuilt."""
    global _lang
    if setting not in ("en", "ru"):
        setting = "ru" if QLocale.system().language() == QLocale.Language.Russian else "en"
    _lang = setting
    return _lang


def language() -> str:
    return _lang


def tr(text: str, **values) -> str:
    """values are substituted into "{name}", both in the translation and in the English text."""
    out = RU.get(text, text) if _lang == "ru" else text
    return out.format(**values) if values else out


def plural(n: int, one: str, few: str, many: str) -> str:
    """Russian plural forms: 1 минута, 2 минуты, 5 минут, 11 минут."""
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many


_UNITS = {"minute": ("минуту", "минуты", "минут"), "hour": ("час", "часа", "часов"), "day": ("день", "дня", "дней"),
          "month": ("месяц", "месяца", "месяцев"), "year": ("год", "года", "лет")}
_AGO = re.compile(r"^(\d+|an?) (few seconds|minute|hour|day|month|year)s? ago$")


def ago(text: str) -> str:
    """"5 minutes ago" (``trade_api.from_now``) -> "5 минут назад"."""
    m = _AGO.match(text) if _lang == "ru" else None
    if m is None:
        return text
    if m[2] == "few seconds":
        return "только что"
    n = int(m[1]) if m[1].isdigit() else 1
    word = plural(n, *_UNITS[m[2]])
    return f"{n} {word} назад" if m[1].isdigit() else f"{word} назад"


def note(text: str) -> str:
    """A ``trade_api`` note: a constant beginning + names."""
    for start in ("Not on trade, ignored: ", "Unidentified. Could be: "):
        if text.startswith(start):
            return tr(start) + text[len(start):]
    return tr(text)


RU: dict[str, str] = {
    # --- price window (Alt+D)
    "any": "любое",
    "Switch": "Поменять местами",
    "Click to open in browser": "Клик — открыть в браузере",
    "poe.ninja price from {age}: it could not be updated. Click to open in browser":
        "Цена poe.ninja получена {age}, обновить не удалось. Клик — открыть в браузере",
    "Last 7 days": "За 7 дней",
    "Price": "Цена", "Seller": "Продавец", "Age": "Выставлен",
    "Search": "Искать", "Loading...": "Загрузка…", "Cancel?": "Отменить?",
    "Found {total}. Fetching {count} entries...": "Найдено: {total}. Загружаю {count}…",
    "No results. Open in browser?": "Ничего не найдено. Открыть в браузере?",
    "Search canceled. Open in browser?": "Поиск отменён. Открыть в браузере?",
    "An error occured.": "Ошибка.",
    "Could not communicate with the trade website.": "Сайт трейда не ответил.",
    "Trade limit reached. Searching again in {n} s": "Лимит трейда. Поиск продолжится через {n} с",
    "The trade site is not responding. Searching again in {n} s": "Сайт трейда не отвечает. Повтор через {n} с",
    "The trade site is not responding. This is on their side, try again later.":
        "Сайт трейда не отвечает. Проблема на их стороне, попробуй позже.",
    "{age}. Refresh?": "{age}. Обновить?",
    "This result is saved from the last search. Click to ask the trade site again":
        "Это сохранённый ответ на прошлый поиск. Клик — спросить трейд заново",
    "Try again": "Повторить", "Trade is responding slowly…": "Трейд отвечает медленно…",
    "Trade limit reached. Try again in {n} s": "Лимит трейда. Повтори через {n} с",
    "{n} listing(s) under 60% of the median hidden (likely fake prices)":
        "Скрыто лотов дешевле 60% медианы: {n} (скорее всего, фейковые цены)",
    "Sockets: ": "Гнёзда: ", "Requires: ": "Требуется: ", "Unidentified": "Не опознан",
    "{n} such listings from this seller, the first one is shown": "Таких лотов у продавца: {n}, показан первый",
    "Cheapest": "Дешевле всего",
    "Prices differ many times over: the median is unreliable, look at the cheapest listings":
        "Цены расходятся в разы: медиане верить нельзя, смотри на самые дешёвые лоты",
    "Median": "Медиана", "Mean": "Среднее", "Mode": "Чаще всего", "Range": "Разброс",
    "Click a bar to copy a price note": "Клик по столбцу — скопировать цену для тайника",
    "Which stats drive the price? ({n} more searches)": "Какие статы дают цену? (ещё запросов: {n})",
    "Checking stat {i} of {n} (searching without it)…": "Проверяю стат {i} из {n} (ищу без него)…",
    "Price without each stat (median of the cheapest 10):": "Цена без каждого стата (медиана 10 самых дешёвых):",
    "{stat}: no comparable prices without it": "{stat}: без него сравнить не с чем",
    "{stat}: {sign}{pct}% without it": "{stat}: без него {sign}{pct}%",
    "Copied: {note}": "Скопировано: {note}",
    # --- your own regexes (Alt+R)
    "Click to copy, then Ctrl+F and Ctrl+V in the stash": "Клик копирует, дальше в тайнике Ctrl+F и Ctrl+V",
    "Add or change": "Добавить или изменить",
    "Regex": "Регексы", "Show the list at the cursor": "Показать список у курсора",
    "Your stash search regexes: a click in the list or the hotkey of a regex copies it":
        "Свои регексы для поиска в тайнике: копирует клик в списке или хоткей самого регекса",
    "Add": "Добавить", "Delete": "Удалить", "Name": "Название", "Hotkey": "Хоткей", "Note": "Заметка",
    "New regex": "Новый регекс", "not required, for example ctrl+alt+3": "не обязателен, например ctrl+alt+3",
    "what to do with the highlighted items": "что делать с подсвеченным",
    "{n} of {limit} characters": "Символов: {n} из {limit}",
    "{n} characters, the game accepts up to {limit}": "Символов: {n}, игра принимает не больше {limit}",
    "A quote is not closed": "Не закрыта кавычка", "Broken regex: {part}": "Ошибка в регексе: {part}",
    "Unknown hotkey: {key}": "Непонятный хоткей: {key}",
    "Hotkey {key} already does something else": "Хоткей {key} уже занят другой функцией",
    "Expedition tablets: before Alchemy": "Плитки Экспедиции: до алхимии",
    "Expedition tablets: after Alchemy": "Плитки Экспедиции: после алхимии",
    "After Transmutation and Augmentation. Highlighted: Regal, then Exalted. The rest: Alchemy":
        "После Transmutation и Augmentation. Подсветились — Regal, затем Exalted. Остальные — Alchemy",
    "Highlighted: price check. The rest: sell in bulk or use":
        "Подсветились — прайсчекай. Остальные — продавай оптом или используй сам",
    "Instant buyout": "Мгновенная покупка", "Instant + in person": "Мгновенная + лично",
    "In person (online)": "Лично (онлайн)", "Any (incl. offline)": "Любые (и офлайн)",
    "Yes": "да", "No": "нет", "Any": "не важно",
    "Any rarity": "Любая редкость", "Normal only": "Только обычные", "Magic only": "Только магические",
    "Rare only": "Только редкие", "Unique only": "Только уникальные", "Rarity: ": "Редкость: ",
    "Wheel over the value: another rarity. Middle click: reset": "Колесо над значением — другая редкость, клик колесом — сброс",
    "Nobody sells one with this item level: these are lower": "С таким уровнем предмета лотов нет, здесь уровни ниже",
    "Values −10%": "Значения −10%", "Same values or better": "Такие же или лучше",
    "Values rounded down": "Значения округлены вниз", "Any value (stat only)": "Любое значение (только стат)",
    "Corrupted": "Осквернён", "Mirrored": "Отражён", "Sanctified": "Освящён",
    "Required level ≤ {n}": "Нужный уровень ≤ {n}", "Any required level": "Любой нужный уровень",
    "{n} Results": "Результатов: {n}", "Reset": "Сброс",
    "Level: ": "Уровень: ", "Item Level: ": "Уровень предмета: ",
    "Wheel over the number: minimum. Shift + wheel: maximum. Middle click: reset":
        "Колесо над числом — минимум, Shift + колесо — максимум, клик колесом — сброс",
    "same values or better": "такие же или лучше", "rounded down": "округлены вниз", "any value": "любые значения",
    "No close match: price of any copy, stats ignored": "Похожих нет: цена любого экземпляра, без статов",
    "No close match: items with at least {need} of {full} stats": "Похожих нет. Здесь совпало хотя бы {need} из {full} статов",
    "Similar from": "Похожие от",
    "The cheapest lack stats that yours has. This price: only missing {stats}":
        "У самых дешёвых нет статов, которые есть у твоего. Это цена лотов, где нет только: {stats}",
    "Yours should cost more": "Твой должен стоить дороже",
    "Closer: {need} of {full} stats, {n} listed, from": "Ближе: {need} из {full} статов, лотов {n}, от",
    "Filled boxes always match, dashed ones may be missing": "Закрашенные есть на всех лотах, с чертой — не на всех",
    "Missing: {stat}": "Нет: {stat}", "Lower: {stat} (here {n})": "Меньше: {stat} (здесь {n})",
    "Similar items ({mode}). Untick what does not matter": "Похожие ({mode}). Сними отметку с неважного",
    "Searching with the ticked stats ({mode})": "Ищу по отмеченным статам ({mode})",
    "Price ignores stats: tick the ones that matter": "Цена без учёта статов: отметь важные",
    "Loot filter: no rule matches (shown by default)": "Лут-фильтр: ни одно правило не подошло (предмет виден)",
    "Loot filter: shown by the rule at line {n}": "Лут-фильтр: показан правилом в строке {n}",
    "Loot filter: hidden by the rule at line {n}": "Лут-фильтр: скрыт правилом в строке {n}",
    "Loot filter: shown small by the rule at line {n}": "Лут-фильтр: показан мелко правилом в строке {n}",
    "; but shown by line {n} if {conds}": "; но показан строкой {n}, если {conds}",
    "; but hidden by line {n} if {conds}": "; но скрыт строкой {n}, если {conds}",
    "Not on trade, ignored: ": "Нет на трейде, пропущено: ", "Unidentified. Could be: ": "Не опознан. Может быть: ",
    # --- Map info
    "Click the modifiers you want. Picked: ": "Кликни по нужным модам. Выбрано: ",
    "Dangerous modifiers: ": "Опасных модов: ", "No dangerous modifiers": "Опасных модов нет",
    "show tablets with any picked modifier": "показать таблички с любым из выбранных",
    "hide dangerous waystones": "спрятать опасные вейстоуны",
    "Copy stash regex: {what} ({n} chars)": "Скопировать regex для тайника: {what} (символов: {n})",
    "Copy stash regex: {what} ({n} chars, over {limit}: shorten the list)":
        "Скопировать regex для тайника: {what} (символов: {n}, больше {limit} — сократи список)",
    "Open in wiki?": "Открыть вики?",
    # --- hints at the cursor and the tray
    "Downloading Russian item names, try again in a few seconds": "Скачиваю русские названия, повтори через несколько секунд",
    "Could not download Russian item names, retrying": "Русские названия не скачались, пробую ещё раз",
    "Only the English and Russian game clients are supported": "Поддерживаются только английский и русский клиент",
    "No item under the cursor": "Под курсором нет предмета",
    "Settings (F7)": "Настройки (F7)", "Trade panel": "Панель трейдов",
    "Price sheet (all poe.ninja prices)": "Таблица цен (всё с poe.ninja)", "Craft calculator": "Калькулятор крафта",
    "Recent price checks": "Последние прайс-чеки", "Nothing yet": "Пока пусто",
    "Companion: campaign route": "Гид: маршрут кампании", "Companion: build guide": "Гид: билд",
    "Companion: full build guide": "Гид: весь гайд по билду", "Companion: speedrun timer": "Гид: таймер спидрана",
    "Quit": "Выход",
    "Hotkey {key} is taken by another program. Change it: tray → Settings.":
        "Хоткей {key} занят другой программой. Поменять: трей → Настройки.",
    "PoE2 Overlay is running": "PoE2 Overlay запущен",
    "Price check: {key}. ": "Прайс-чек: {key}. ", "Screen scan: {key}. ": "Сканирование экрана: {key}. ",
    "Settings: {key}.": "Настройки: {key}.",
    "The overlay is already running. Its icon may be hidden under the ^ arrow next to the clock.\n\n"
    "Close that copy and start again?":
        "Оверлей уже запущен. Его значок может быть спрятан под стрелкой ^ рядом с часами.\n\n"
        "Закрыть ту копию и запустить заново?",
    "Could not close it. End «pythonw.exe» in Task Manager and start the overlay again.":
        "Закрыть не получилось. Заверши «pythonw.exe» в Диспетчере задач и запусти оверлей снова.",
    # --- HUD
    "Hide the loot HUD (F7 → Overlay → Loot HUD brings it back)": "Скрыть HUD (вернуть: F7 → Оверлей → HUD лута)",
    "Profit: {v}": "Профит: {v}", "{v} Div/h": "{v} Div/ч",
    "Reset session": "Сбросить сессию", "Loot source": "Откуда брать лут",
    "Ground labels (screen)": "Подписи на земле (экран)", "Inventory snapshot diff": "Разница инвентаря до и после",
    "Debug bounds": "Рамки отладки", "Hide HUD": "Скрыть HUD", "Quit overlay": "Закрыть оверлей",
    "prices: loading…": "цены загружаются…",
    "open inventory in hideout before the map": "открой инвентарь в хайдауте перед картой",
    # --- price table
    "PoE2 Overlay — Price Sheet": "PoE2 Overlay — таблица цен",
    "Search: name or part of it": "Поиск: название или его часть",
    "Item": "Предмет", "Category": "Категория", "7 days": "7 дней", "Listings": "Объём",
    "Prices are loading…": "Цены загружаются…", "All categories": "Все категории",
    "  * — category could not be updated, older prices": "  * — категория не обновилась, цены старые",
    "{league}: {n} prices, 1 Div = {div} Chaos, 1 Chaos = {chaos} Ex, updated {age} min ago{note}":
        "{league}: цен — {n}, 1 Div = {div} Chaos, 1 Chaos = {chaos} Ex, обновлено {age} мин назад{note}",
    # --- trade panel
    "Expand": "Развернуть", "Collapse": "Свернуть", "{player} — click to whisper": "{player} — клик: написать",
    "Incoming trade": "У тебя покупают", "Outgoing trade": "Ты покупаешь",
    "Invite to party": "Пригласить в пати", "Request trade": "Предложить обмен", "Kick from party": "Выгнать из пати",
    "Go to player's hideout": "В хайдаут продавца", "Leave party": "Покинуть пати", "Who is": "Кто это (/whois)",
    "Whisper player": "Написать", "Dismiss": "Убрать", "Ask if still interested": "Спросить, нужно ли ещё",
    "Repeat trade whisper": "Повторить сообщение о покупке", "Kick": "Выгнать", "Leave": "Выйти",
    "Message sent. Click again to kick from party": "Сообщение отправлено. Ещё клик — выгнать из пати",
    "Message sent. Click again to leave party": "Сообщение отправлено. Ещё клик — покинуть пати",
    "Locked — click to unlock": "Закреплена — клик, чтобы открепить", "Unlocked — drag to move": "Откреплена — можно двигать",
    "Unlock to move": "Открепи, чтобы двигать", "Drag handle": "Тащи за меня", "Hideout": "Хайдаут",
    "Settings": "Настройки", "Hide panel": "Скрыть панель",
    # --- first-run wizard
    "PoE2 Overlay — first start": "PoE2 Overlay — первый запуск", "Welcome to PoE2 Overlay": "Добро пожаловать в PoE2 Overlay",
    "Browse…": "Обзор…", "Client.txt (game folder → logs)": "Client.txt (папка игры → logs)",
    "Press {key} to see the prices": "Нажми {key}, чтобы увидеть цены",
    "Press {key} to see the modifier tiers": "Нажми {key}, чтобы увидеть тиры модов",
    "Remind me of the hotkey when I first open Ritual, Expedition, Well of Souls or the stash":
        "Напомнить о хоткее, когда впервые открою Ритуал, Экспедицию, Well of Souls или тайник",
    "First-time hints: look for the window once a second until each hint is shown":
        "Подсказки при первом открытии: раз в секунду искать окно, пока подсказка не показана",
    "Show first-time hints again": "Показать первые подсказки снова",
    "Read the screen": "Читать экран",
    "Only when I press the scan hotkey (recommended)": "Только по хоткею сканирования (рекомендуется)",
    "In the background, all the time": "В фоне, постоянно",
    "price check of the item under the cursor": "цена предмета под курсором",
    "price the stash tab / Expedition / Ritual / tooltip on screen": "цены на экране: тайник, Экспедиция, Ритуал, тултип",
    "waystone info and stash regex": "вейстоуны, таблички и regex для тайника",
    "hide / show all overlay windows": "скрыть / показать все окна оверлея",
    "settings (also the tray icon)": "настройки (ещё — иконка в трее)",
    "English and Russian game clients are supported. Hotkeys work only while the game is active.":
        "Поддерживаются английский и русский клиент. Хоткеи работают, только пока активна игра.",
    "Start": "Начать", "Found.": "Найден.",
    "Not found: map timer, trade panel and guide will not work until it is set.":
        "Не найден: без него не работают таймер карт, панель трейдов и гид.",
    # --- craft calculator
    "PoE2 Overlay — Craft": "PoE2 Overlay — крафт",
    "What one action of yours is worth, in Chaos. 0 = the cheapest plan, even with thousands of clicks.\n"
    "Buying one more item on trade counts as 10 actions.\n"
    "It only affects the choice of the plan and is not included in the price.":
        "Во сколько хаосов ты ценишь одно действие. 0 — самый дешёвый план, даже в тысячи кликов.\n"
        "Купить ещё один предмет на трейде — это 10 действий.\n"
        "Влияет только на выбор плана, в цену не входит.",
    "Item level": "Уровень предмета", "New base, Chaos": "Новая база, хаосы",
    "My time, Chaos per action": "Моё время, хаосов за действие", "White base": "Белая база",
    "Forget the item from the game and plan from a white base": "Забыть предмет из игры и считать от белой базы",
    "Search modifiers": "Поиск модов", "I want": "Хочу", "This tier or better": "Этот тир или лучше",
    "Prefixes": "Префиксы", "Suffixes": "Суффиксы",
    "  (essence / alloy only)": "  (только эссенция / сплав)", "  (weight guessed)": "  (вес — догадка)",
    "Could not download modifiers from poe2db, will retry: {error}": "Моды с poe2db не скачались, попробую ещё: {error}",
    "Downloading modifiers from poe2db…": "Скачиваю моды с poe2db…",
    "{n} h ago": "{n} ч назад", "{n} days ago": "{n} дн. назад",
    "Weights: poe2db, updated {when}, league {league}. They are community estimates: the game does not publish them, "
    "so every chance here is approximate.":
        "Веса: poe2db, обновлены {when}, лига {league}. Это оценка сообщества: игра их не публикует, "
        "поэтому все шансы приблизительные.",
    "Rough numbers for this item type: {pct} of its pool has no published weight, it is taken from similar modifiers.":
        "Для этого типа предметов числа грубые: у {pct} пула вес неизвестен и взят у похожих модов.",
    "Last update failed, using the old data: {error}": "Обновить не удалось, данные старые: {error}",
    "The item already has everything you want.": "На предмете уже есть всё, что нужно.",
    "Half of the tries cost up to ≈ {median}, 1 in 10 costs more than ≈ {p90}. About {steps} actions.":
        "Половина попыток обойдётся до ≈ {median}, одна из 10 — дороже ≈ {p90}. Действий: около {steps}.",
    "Next step:": "Следующий шаг:", " — ≈ {p} to add a modifier you want": " — ≈ {p}, что добавится нужный мод",
    "done": "готово", "…and {n} rarer results": "…и ещё редких исходов: {n}", "Spent on average:": "В среднем уйдёт:",
    "clean base": "чистая база", "nothing changes": "ничего не изменится", "{name}, but a low tier": "{name}, но слабый тир",
    "{name} lost": "пропал {name}", "low {name} removed": "снят слабый {name}",
    "unwanted prefix": "лишний префикс", "unwanted suffix": "лишний суффикс",
    "Only equipment is supported (jewellery, armour, weapons), this is: {cls}":
        "Считается только экипировка (бижутерия, броня, оружие), а это: {cls}",
    "{n} modifiers": "модов: {n}", "White base.": "Белая база.",
    "Hover an item in the game and press {key} to start from it.": "Наведи курсор на предмет в игре и нажми {key}, чтобы начать с него.",
    "normal": "обычный", "magic": "магический", "rare": "редкий", "unique": "уникальный",
    "Modifiers are still downloading…": "Моды ещё скачиваются…",
    "Prices are still loading, try again in a few seconds.": "Цены ещё загружаются, повтори через несколько секунд.",
    "Calculating…": "Считаю…",
    "Calculation failed: {error}": "Расчёт не удался: {error}",
    "No price, so not used: {names}": "Нет цены, поэтому не учтены: {names}",
    "Looking for a ready item on trade…": "Ищу готовый предмет на трейде…",
    "Ready item: trade search failed ({error})": "Готовый предмет: поиск на трейде не удался ({error})",
    "open on trade": "открыть на трейде", "Buy ready: none listed": "Купить готовый: никто не продаёт",
    # ways
    "Buy it ready": "Купить готовый", "Buy half-made and finish": "Купить полуфабрикат и доделать",
    "Craft from a white base": "Скрафтить с белой базы", "Finish this item at any cost": "Доделать этот предмет любой ценой",
    "Finish this item, start over if it fails": "Доделывать этот предмет, а не выйдет — начать заново",
    "{n} on sale": "лотов: {n}", "from {price}": "от {price}", "about {n} actions": "действий: около {n}",
    "Do not put more currency into this item: sell it as it is.": "Больше не вкладывай в этот предмет: продай как есть.",
    "{way} costs {price} instead of {own}.": "{way} — {price} вместо {own}.",
    "The cheapest ones cost about {median} each.": "Самые дешёвые стоят около {median}.",
    "These modifiers do not fit on this item: planning for {base}.":
        "На этот предмет столько модов не помещается. План посчитан для базы {base}.",
    "White {base} is not on sale: only rare ones to start from.":
        "Белых {base} в продаже нет: начинать можно только с редкого.",
    "unwanted {name}":
        "лишний мод {name}",
    "one more rare base":
        "ещё одна редкая база",
    "The alloy's modifier is not a goal: it only takes the place of the bad desecrated one, and the next bone removes it. No Omen of Light needed.":
        "Мод сплава сам не нужен: он встаёт на место неудачного осквернённого, а следующая кость его снимет. Omen of Light не нужен.",
    "Its modifier is locked at once and lets quality go up to 40%. Modifiers locked earlier do not get in the way.":
        "Этот мод сразу закреплён и поднимает предел качества до 40%. Закреплённые раньше моды ему не мешают.",
    "A resistance of another element is not lost: the flux turns it into the one you need, same tier. "
    "If the item has several, it picks one at random.":
        "Резист другой стихии не пропал: расплав превратит его в нужный, тир останется тем же. "
        "Если таких резистов несколько, он выберет случайный.",
    "With this rune the item can have one more crafted modifier. It takes a socket and cannot be taken out.":
        "С этой руной на предмете может быть ещё один крафтовый мод. Она занимает гнездо, и вынуть её нельзя.",
    "Reforging the desecrated modifier also frees its place: a new bone can be used after it.":
        "Перековка осквернённого мода освобождает и его место: после неё можно кинуть новую кость.",
    "Everything needed on that side is already there. Filling its empty places makes the next step land where it "
    "should and touch the good modifiers less often.":
        "Всё нужное на этой стороне уже есть. Когда пустых мест на ней нет, следующий шаг попадёт куда надо "
        "и реже заденет хорошие моды.",
    "A white base of item level {levels} is enough: it costs {price} instead of {usual} at level {level}. The plan below is for it.":
        "Хватит белой базы уровня {levels}: она стоит {price}, а база уровня {level} — {usual}. План ниже — для неё.",
    "The white base is searched with {n} sockets and costs {price}. Untick «Exceptional base» for a usual one.":
        "Белая база ищется с гнёздами: {n}, она стоит {price}. Для обычной сними галочку «Exceptional-база».",
    "the unwanted desecrated modifier": "лишний осквернённый мод",
    "Life and three resistances": "Здоровье и три резиста",
    "Three resistances raised by Sovereign Alloy": "Три резиста, усиленные Sovereign Alloy",
    "Two added damage modifiers, two resistances": "Два мода с добавленным уроном, два резиста",
    "Flat and increased defence, two resistances": "Защита числом и в процентах, два резиста",
    "Flat and increased defence, spirit": "Защита числом и в процентах, дух",
    "Physical damage, attack speed, extra arrow": "Физический урон, скорость атаки, доп. стрела",
    "Mark both, then reforge once: both places get locked, and orbs stop touching them.":
        "Пометь оба и перекуй один раз: оба места закрепятся, и сферы их больше не тронут.",
    "Locked prefixes: {n}. One free prefix is left, so the new modifier can only go there.":
        "Закреплено префиксов: {n}. Свободным остался один, поэтому новый мод встанет только туда.",
    "Locked suffixes: {n}. One free suffix is left, so the new modifier can only go there.":
        "Закреплено суффиксов: {n}. Свободным остался один, поэтому новый мод встанет только туда.",
    "Keep {name} for now: it cannot roll twice, so everything else on its side comes {pct} more often.":
        "{name} пока не снимай: второй раз этот мод не выпадет, и остальные моды на его стороне попадаются чаще на {pct}.",
    "The way there, if it goes well:":
        "Весь путь, если везёт:",
    "about {n} times":
        "примерно {n} раз",
    "Last of all raise quality to {q}%: {n} × {name}, ≈ {price}. Not earlier: Omen of Catalysing Exaltation spends quality.":
        "В самом конце подними качество до {q}%: {n} × {name}, ≈ {price}. Раньше не надо: Omen of Catalysing Exaltation тратит качество.",
    "{base} holds {p} prefixes and {s} suffixes: crafting on it is about {price} cheaper. Worth it if the base itself costs less than that.":
        "{base}: префиксов {p}, суффиксов {s}. Крафт на ней дешевле примерно на {price}. Выгодно, если сама база стоит меньше.",
    "{q}% quality and Essence of the Breach":
        "качество {q}% и Essence of the Breach",
    "{q}% quality":
        "качество {q}%",
    "{base}  (prefixes {p}, suffixes {s})":
        "{base}  (префиксов {p}, суффиксов {s})",
    "Quality can boost only one kind of modifiers: these need different catalysts":
        "Качество усиливает моды только одного вида, а этим нужны разные катализаторы",
    "+4 spell levels with quality, spirit, life":
        "+4 к уровню чар с качеством, дух, жизнь",
    "+4 minion levels with quality, spirit, life":
        "+4 к уровню приспешников с качеством, дух, жизнь",
    "+4 melee levels with quality, spirit, life":
        "+4 к уровню ближнего боя с качеством, дух, жизнь",
    "Four added damage modifiers (Dusk or Penumbra Ring)":
        "Четыре мода с добавленным уроном (Dusk или Penumbra Ring)",
    "Buy one of these:": "Купи один из этих:", "unwanted: {p} prefixes, {s} suffixes": "лишних: префиксов {p}, суффиксов {s}",
    "The plan below is for the first one. After buying it press the hotkey over it.":
        "План ниже — для первого. Купишь — наведи на него курсор и нажми хоткей.",
    "Many modifiers at once: Forgemarks, fracturing or desecration were left out.":
        "Модов много, поэтому посчитано без части шагов: Forgemark'ов, закрепления или осквернения.",
    "buy one more with {what}": "купить ещё один: {what}", "New base": "Новая база",
    "on: {what}": "на: {what}", "low {name}": "слабый {name}",
    "any unwanted prefix": "любой лишний префикс", "any unwanted suffix": "любой лишний суффикс",
    "ruined: a useless modifier is locked": "испорчен: закрепился ненужный мод",
    "{name} locked for good": "{name} закреплён навсегда", "unwanted modifier": "лишний мод",
    "a mark that desecration replaces": "метка, которую заменит осквернение",
    "Catalysts: before the Exalted Orb raise quality to 20%. By community tests this makes matching modifiers 5 times "
    "more likely. One catalyst gives 1%.":
        "Катализаторы: перед Exalted Orb подними качество до 20%. По замерам игроков подходящие моды выпадают тогда в 5 раз "
        "чаще. Один катализатор даёт 1%.",
    "Desecration: at the Well of Souls take a modifier you want; if there is none, take any other, but not a low tier of "
    "what you want. Chances follow Craft of Exile.":
        "Осквернение: в Well of Souls бери нужный мод, а если его нет — любой другой, но не слабый тир нужного. "
        "Шансы — как у Craft of Exile.",
    "Forgemark: mark the modifier, then reforge it at the bench. An item can be reforged only once. Assumed that a prefix "
    "stays a prefix and a suffix stays a suffix.":
        "Forgemark: пометь мод и перекуй предмет на станке. Перековать предмет можно один раз. Считаем, что префикс "
        "остаётся префиксом, а суффикс — суффиксом.",
    "Best item level of a white base: {levels}, about {pct} cheaper than 82: useless top tiers cannot roll.":
        "Выгодный уровень белой базы: {levels}, примерно на {pct} дешевле, чем 82: лишние верхние тиры не выпадут.",
    "Use it": "Взять его",
    "Trade limit: {n} of {all} searches done. Repeat in {s} s for the rest.":
        "Лимит трейда: сделано запросов {n} из {all}. Остальные — повтори через {s} с.",
    "Trade limit reached, try again in {s} s.": "Лимит трейда, повтори через {s} с.",
    "Goal": "Цель", "Base": "База", "Any base": "Любая", "Strong bases": "Сильные базы",
    "Pick a goal…": "Выбери цель…", "Exceptional base": "Exceptional-база",
    "A white base with one more socket than usual": "Белая база, у которой на один сокет больше обычного",
    "Ticks the usual modifiers for this item; then adjust tiers on the left":
        "Отмечает обычные моды для такого предмета, тиры можно поправить слева",
    "Which bases to look for on trade. Strong: at least 85% of the best defence or DPS":
        "Какие базы искать на трейде. Сильные — не хуже 85% лучшей защиты или DPS",
    "Find on trade": "Подобрать на трейде",
    "Looks for a white base and for half-made items with free slots, up to 9 searches":
        "Ищет белую базу и полуфабрикаты с пустыми местами, до 9 запросов",
    "Pick a goal above or tick the modifiers you want on the left.": "Выбери цель вверху или отметь нужные моды слева.",
    "Searching trade…": "Ищу на трейде…", "Searching trade: {n} of {all}…": "Ищу на трейде: {n} из {all}…",
    "Nothing half-made that suits is on sale.": "Подходящих полуфабрикатов в продаже нет.",
    "Trade search failed: {error}": "Поиск на трейде не удался: {error}",
    "No way to get there with the currency that has a price. Pick lower tiers.":
        "Валютой с известной ценой этого не получить. Выбери тиры ниже.",
    "Too many modifiers at once, untick some.": "Слишком много модов сразу, сними часть галочек.",
    "  (desecration only: {who})": "  (только осквернение: {who})", "  (Bloodvial only: {who})": "  (только Bloodvial: {who})",
    # targets
    "Movement speed, life, two resistances": "Скорость бега, жизнь, два сопротивления",
    "Attack speed, added damage, life": "Скорость атаки, добавленный урон, жизнь",
    "Spell levels, spirit, life": "Уровни чар, дух, жизнь", "Minion levels, spirit, life": "Уровни приспешников, дух, жизнь",
    "Projectile levels, spirit, life": "Уровни снарядов, дух, жизнь", "Melee levels, spirit, life": "Уровни ближнего боя, дух, жизнь",
    "Life and two resistances": "Жизнь и два сопротивления", "Defence, life, a resistance": "Защита, жизнь, сопротивление",
    "Defence and two resistances": "Защита и два сопротивления", "Attack damage, life, a resistance": "Урон атак, жизнь, сопротивление",
    "Cast speed, mana, a resistance": "Скорость чар, мана, сопротивление", "Item rarity, life": "Редкость предметов, жизнь",
    "Physical damage, attack speed": "Физический урон, скорость атаки",
    "Elemental damage, attack speed": "Урон стихиями, скорость атаки",
    "Spell damage, spell levels, cast speed": "Урон чар, уровни чар, скорость чар",
    "Spirit and minion levels": "Дух и уровни приспешников",
    "Bow damage, attack speed, critical hits": "Урон луком, скорость атаки, криты",
    # --- settings
    "PoE2 Overlay — Settings": "PoE2 Overlay — настройки",
    "Changes apply right after Save; items marked (restart) — after restart.":
        "Изменения действуют сразу после сохранения, с пометкой (перезапуск) — после перезапуска.",
    "Close": "Закрыть", "Save": "Сохранить", "Saved.": "Сохранено.",
    "General": "Общее", "Evaluate": "Прайс-чек", "Trade Companion": "Панель трейдов", "Commands": "Команды",
    "Companion": "Гид", "Map info": "Вейстоуны", "Overlay": "Оверлей",
    "Interface language (restart)": "Язык интерфейса (перезапуск)",
    "League (empty = current from poe.ninja)": "Лига (пусто — текущая с poe.ninja)",
    "Character name (for «leave party»)": "Имя персонажа (для «покинуть пати»)",
    "Dialog opacity": "Непрозрачность окон", "Dialog zoom": "Масштаб окон",
    "Show price window in screenshots": "Показывать окно цены на скриншотах",
    "Hide overlay when game is not focused": "Прятать оверлей, когда игра не активна",
    "Above-normal process priority (restart)": "Повышенный приоритет процесса (перезапуск)",
    "Client.txt path (restart)": "Путь к Client.txt (перезапуск)",
    "Price check hotkey": "Хоткей прайс-чека", "Search the official trade site (restart)": "Искать на трейде (перезапуск)",
    "Run initial search": "Искать сразу", "Listing status": "Какие лоты", "Fetch count": "Сколько лотов загружать",
    "Contact for trade User-Agent (restart)": "Контакт в User-Agent трейда (перезапуск)",
    "POESESSID (optional, restart)": "POESESSID (не обязателен, перезапуск)",
    "Also evaluate on manual Ctrl+C": "Оценивать и при ручном Ctrl+C",
    "Show which loot filter rule shows / hides the item": "Показывать правило лут-фильтра для предмета",
    "Loot filter file (empty = newest in My Games\\Path of Exile 2)":
        "Файл лут-фильтра (пусто — самый новый в My Games\\Path of Exile 2)",
    "Enabled": "Включено", "Max visible notifications": "Сколько уведомлений показывать", "Opacity": "Непрозрачность",
    "Stash highlight duration, s": "Сколько подсвечивать ячейку тайника, с",
    "Incoming buttons:  Label | message | kick | dismiss": "Кнопки продажи:  название | сообщение | выгнать | убрать",
    "Outgoing buttons:  Label | message | leave | dismiss": "Кнопки покупки:  название | сообщение | выйти | убрать",
    "Open item in wiki": "Предмет в вики", "Open item in poe2db": "Предмет в poe2db",
    "Highlight item in stash": "Подсветить предмет в тайнике", "Hide / show all overlay windows": "Скрыть / показать все окна",
    "Ctrl + mouse wheel navigates stash tabs": "Ctrl + колесо листает вкладки тайника",
    "Chat commands:  hotkey = /command": "Команды в чат:  хоткей = /команда",
    "Bookmarks:  hotkey = https://url": "Закладки:  хоткей = https://адрес",
    "Enabled: campaign route, build guide, XP, regex, timer (restart)": "Включён: маршрут, билд, опыт, regex, таймер (перезапуск)",
    "Show the companion window on start": "Показывать окно гида при запуске",
    "Pop-up hints (zone, skipped buffs, XP penalty, build)": "Всплывающие подсказки (зона, бонусы, штраф опыта, билд)",
    "Show / hide companion": "Показать / скрыть гид", "Speedrun timer: start / pause": "Таймер спидрана: старт / пауза",
    "Campaign: previous stop": "Кампания: предыдущая точка", "Campaign: next stop": "Кампания: следующая точка",
    "Opacity (restart)": "Непрозрачность (перезапуск)",
    "Dangerous waystone modifiers (one per line, # = number)": "Опасные моды вейстоунов (по одному в строке, # — число)",
    "Wanted tablet modifiers (or click them in Map info on a tablet)":
        "Нужные моды табличек (или кликай по ним в окне Alt+Q на табличке)",
    "Expedition rewards": "Награды Экспедиции", "Ritual favours": "Награды Ритуала", "Price on hover (OCR)": "Цена при наведении (OCR)",
    "Well of Souls: source and tier of offered modifiers": "Well of Souls: чей мод и какого он тира",
    "Read the screen: hotkey = once per key press, auto = in background":
        "Читать экран: hotkey — раз на нажатие, auto — в фоне",
    "Scan hotkey (hover, Expedition, Ritual, stash)": "Хоткей сканирования (наведение, Экспедиция, Ритуал, тайник)",
    "Stash: prices on the cells and the value of the open tab": "Тайник: цены на ячейках и сумма открытой вкладки",
    "Tab: {sum}": "Вкладка: {sum}", "Tabs viewed: {n}, in total {sum}": "Просмотрено вкладок: {n}, всего {sum}",
    "Stack size not read: {n} (counted as one)": "Стопка не прочитана: {n} (посчитана как 1 шт.)",
    "Without a price: {n}": "Без цены: {n}",
    "Move the cursor off the stash: a tooltip hides items": "Убери курсор с тайника: подсказка закрывает предметы",
    "Keep scan results on screen, s": "Сколько держать результаты на экране, с",
    "Loot HUD": "HUD лута", "Idle scan rate, FPS": "Частота проверок в покое, раз/с", "Active scan rate, FPS": "Частота при открытом окне, раз/с",
    "Game client language (restart): auto = detect by the first copied item":
        "Язык клиента игры (перезапуск): auto — по первому скопированному предмету",
    "OCR backend (restart)": "Движок OCR (перезапуск)", "Capture backend (restart)": "Захват экрана (перезапуск)",
    "In-game UI scale": "Масштаб интерфейса в игре",
    # performance monitor
    "Performance": "Производительность", "Performance report": "Отчёт о производительности",
    "Monitor: FPS, load, temperatures, ping and reasons of drops": "Монитор: FPS, загрузка, температуры, пинг и причины просадок",
    "Turn the monitor on / off": "Включить / выключить монитор",
    "PoE2 Overlay — Performance": "PoE2 Overlay — производительность",
    "Waiting for the game…": "Жду запуска игры…", "Click — report, drag — move": "Клик — отчёт, перетаскивание — сдвинуть",
    "FPS needs a permission: click here": "Для FPS нужно разрешение: нажми сюда",
    "FPS will appear after you sign out of Windows and back in": "FPS появится, когда выйдешь из Windows и войдёшь снова",
    "Downloading PresentMon…": "Скачиваю PresentMon…",
    "FPS is not available: see the overlay log": "FPS недоступен: подробности в логе оверлея",
    "1% low {v}": "1% худших {v}", "{v} ms": "{v} мс", "{v} GHz": "{v} ГГц", "{v} W": "{v} Вт", "{v} MHz": "{v} МГц",
    "{v} GB": "{v} ГБ", "{v}%, game thread {t}%": "{v}%, поток игры {t}%", "{v} GB free": "{v} ГБ своб.",
    "video {v}/{all} GB": "видео {v}/{all} ГБ", "router {v} ms": "роутер {v} мс",
    "CPU": "Процессор", "GPU": "Видео", "Memory": "Память", "Ping": "Пинг",
    "No drops so far": "Просадок пока не было", "Drops: {n}. Last: {why}": "Просадок: {n}. Последняя: {why}",
    "Turn the monitor off": "Выключить монитор",
    "Loading": "Загрузка", "Freeze": "Рывок", "FPS drop": "Просадка FPS", "Disconnect": "Обрыв связи",
    "{v} s": "{v} с", "{m} min": "{m} мин", "{h} h {m} min": "{h} ч {m} мин",
    "{a} → {b} ms": "{a} → {b} мс", "{a} → {b} FPS, {s}": "{a} → {b} FPS, {s}", "frame {v} ms": "кадр {v} мс",
    "also: {what}": "ещё: {what}",
    "PoE2 performance, {when}, {time}": "Производительность PoE2, {when}, {time}",
    "FPS {fps}, 1% low {low}, zone loading {n} × {s}": "FPS {fps}, 1% худших {low}, загрузок зон {n}, в среднем {s}",
    "Peaks: CPU {cpu}, video card {gpu}, SSD {ssd}, video memory {vram} GB":
        "Максимумы: процессор {cpu}, видеокарта {gpu}, SSD {ssd}, видеопамять {vram} ГБ",
    "Ping {ping} ms, 95% below {bad} ms, lost {lost}%": "Пинг {ping} мс, 95% ответов быстрее {bad} мс, потеряно {lost}%",
    "Load, %": "Загрузка, %", "Temperature, °C": "Температура, °C", "Ping, ms": "Пинг, мс",
    "CPU: main thread of the game": "Процессор: главный поток игры", "Video card": "Видеокарта", "Game server": "Сервер игры",
    "Router": "Роутер", "Longest frame": "Самый долгий кадр", "Whole CPU": "Процессор целиком", "CPU frequency": "Частота процессора",
    "Video card frequency": "Частота видеокарты", "Video card power": "Мощность видеокарты", "Video memory": "Видеопамять",
    "Free memory": "Свободная память", "Disk answer": "Ответ диска",
    "No records yet: turn the monitor on and play.": "Записей пока нет: включи монитор и поиграй.",
    "Show zone loading": "Показывать загрузки зон", "Refresh": "Обновить", "Copy report": "Скопировать отчёт", "Copied": "Скопировано",
    "Open folder": "Открыть папку", "Allow": "Разрешить",
    "Time": "Время", "What": "Что", "How much": "Насколько", "Probable reason": "Вероятная причина",
    "Done. Sign out of Windows and back in (or restart the computer): after that the monitor will see FPS.":
        "Готово. Выйди из Windows и войди снова (или перезагрузи компьютер): после этого монитор увидит FPS.",
    "FPS and frame time are not recorded yet: Windows gives them only to members of the «Performance Log Users» "
    "group. The button adds your account to it: Windows asks for an administrator once. The group only allows "
    "reading performance events.":
        "FPS и время кадра пока не записываются: Windows показывает их только участникам группы «Performance Log Users». "
        "Кнопка добавит в неё твою учётную запись: Windows один раз спросит права администратора. Группа разрешает "
        "только читать события производительности.",
    "Played": "Сыграно", "Average FPS": "Средний FPS", "1% low": "1% худших", "Drops": "Просадок", "CPU, max": "Процессор, макс.",
    "Video card, max": "Видеокарта, макс.", "Packets lost": "Потеряно пакетов",
    "No drops found.": "Просадок не найдено.",
    "Without FPS, drops cannot be found; the sensors and ping are recorded.":
        "Без FPS просадки не найти; датчики и пинг записаны.",
    # causes
    "Zone loading": "Загрузка зоны",
    "This overlay was reading the screen ({what}, {ms} ms)": "Этот оверлей читал экран ({what}, {ms} мс)",
    "Scan with the hotkey when nothing is going on.": "Нажимай сканирование в спокойный момент.",
    "Video memory ran out ({used} of {all} GB)": "Кончилась видеопамять ({used} из {all} ГБ)",
    "Lower the texture quality; close the browser and other programs that use the video card.":
        "Снизь качество текстур; закрой браузер и другие программы, которым нужна видеокарта.",
    "The video card slowed down from heat ({temp}°, {mhz} MHz)": "Видеокарта сбросила частоту из-за нагрева ({temp}°, {mhz} МГц)",
    "Clean the fans, raise the laptop, choose the performance cooling mode or limit FPS.":
        "Почисти вентиляторы, приподними ноутбук, включи усиленное охлаждение или ограничь FPS.",
    "The video card hit its power limit ({w} W, {mhz} MHz)": "Видеокарта упёрлась в предел мощности ({w} Вт, {mhz} МГц)",
    "Choose the performance mode in the laptop utility, use the original charger or limit FPS.":
        "Включи режим производительности в утилите ноутбука, играй от родной зарядки или ограничь FPS.",
    "The video card could not keep up ({gpu}% load)": "Видеокарта не успевала (загрузка {gpu}%)",
    "Lower shadows and lighting or choose a faster upscaling (DLSS) mode.":
        "Снизь тени и освещение или выбери более быстрый режим DLSS.",
    "The laptop was running on battery": "Ноутбук работал от батареи",
    "Plug in the charger: on battery Windows and the video card save power.":
        "Подключи зарядку: от батареи Windows и видеокарта экономят энергию.",
    "Other programs took the processor: {names}": "Процессор заняли другие программы: {names}",
    "Close them while playing.": "Закрой их на время игры.",
    "The processor slowed down from heat ({temp}°, frequency {drop}% lower)":
        "Процессор сбросил частоту из-за нагрева ({temp}°, частота ниже на {drop}%)",
    "Clean the fans, raise the laptop or choose the performance cooling mode.":
        "Почисти вентиляторы, приподними ноутбук или включи усиленное охлаждение.",
    "The processor lowered its frequency by {drop}%": "Процессор снизил частоту на {drop}%",
    "Choose the performance mode in Windows and in the laptop utility.":
        "Включи режим производительности в Windows и в утилите ноутбука.",
    "Memory ran out ({free} GB free)": "Кончилась оперативная память (свободно {free} ГБ)",
    "Close the browser and other heavy programs.": "Закрой браузер и другие тяжёлые программы.",
    "The disk answered slowly ({ms} ms per request)": "Диск отвечал медленно ({ms} мс на запрос)",
    "Pause downloads and updates; keep free space on the disk.": "Останови загрузки и обновления; держи на диске свободное место.",
    "Drivers held the processor ({pct}% of all its time)": "Процессор держали драйверы ({pct}% всего времени)",
    "Update the Wi-Fi, sound and video drivers; LatencyMon shows which one it is.":
        "Обнови драйверы Wi-Fi, звука и видео; какой именно виноват, покажет LatencyMon.",
    "The game itself loaded the processor much more than usual ({cores} cores): it was probably building shaders or loading the area":
        "Игра сама нагрузила процессор сильнее обычного (ядер: {cores}): вероятно, собирала шейдеры или подгружала область",
    "It passes by itself: next time the same place goes smoother.": "Проходит само: в следующий раз там же будет плавнее.",
    "One thread of the game was the limit ({pct}% of a core): many monsters and effects":
        "Упор в один поток игры ({pct}% ядра): много монстров и эффектов",
    "The video card will not help here; limiting FPS makes the drops less visible.":
        "Видеокарта тут не поможет; с ограничением FPS такие просадки менее заметны.",
    "Neither the processor nor the video card was busy: the game was waiting for something":
        "Ни процессор, ни видеокарта не были заняты: игра чего-то ждала",
    "The sensors show nothing unusual": "Датчики не показывают ничего необычного",
    "Ping {ms} ms, and the router is slow too ({router} ms): Wi-Fi or phone hotspot":
        "Пинг {ms} мс, роутер тоже тормозит ({router} мс): дело в Wi-Fi или раздаче с телефона",
    "Use a cable or move closer to the router.": "Подключись кабелем или сядь ближе к роутеру.",
    "Ping {ms} ms while the router answers quickly: the provider or the game server":
        "Пинг {ms} мс, а роутер отвечает быстро: дело в провайдере или сервере игры",
    "Try another gateway on the login screen.": "Попробуй другой шлюз на экране входа.",
    "Ping {ms} ms": "Пинг {ms} мс", "Connection to the server was lost": "Связь с сервером оборвалась",
    # session remarks
    "FPS is held by the limit {limit} from the game settings: this is not a drop.":
        "FPS держит ограничение {limit} из настроек игры: это не просадка.",
    "The processor was hotter than 95° for {pct}% of the time.": "Процессор был горячее 95° {pct}% времени.",
    "The video card was slowed down by heat for {pct}% of the time.": "Видеокарта сбрасывала частоты из-за нагрева {pct}% времени.",
    "Video memory was almost full for {pct}% of the time.": "Видеопамять была почти полной {pct}% времени.",
    "The laptop ran on battery for {pct}% of the time.": "Ноутбук работал от батареи {pct}% времени.",
    "Took the processor all the time: {names}.": "Всё время занимали процессор (в скобках — ядер): {names}.",
    "The game reported a lack of video memory {n} times while loading zones.":
        "Игра сообщала о нехватке видеопамяти при загрузке зон, раз: {n}.",
    "Frames go through the Windows compositor: some program draws over the game. It adds a little latency.":
        "Кадры идут через композитор Windows: поверх игры рисует другая программа. Это добавляет немного задержки.",
}
