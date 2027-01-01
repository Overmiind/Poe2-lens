# Crafting rules

[Back to README](../README.md)

What the craft calculator (Alt+C) knows about the game, where each rule comes from and what it assumes. Patch 1.0, league
Conquerors of Wraeclast, December 2026.

## Why it compares ways

Crafting from a white base rarely pays off. Live market, 2026-12-23, prices in Ex (1 Div ≈ 307 Ex):

| Goal | From a white base | Buy half-made and finish | Buy finished, from |
|---|---:|---:|---:|
| Ring: life, two resistances | 308 | 96 | 24 |
| Boots (strong base): movement speed, life, two resistances | 1,547 | 46 | 36 |
| Bow (strong base): physical damage, attack speed | 5,440 | 401 | 120 |
| Amulet: spell levels, spirit, life | 14,267 | 423 | 600 |

Common items are cheaper to buy, rare combinations are cheaper to assemble from a half-made item. The base level matters too: the same
amulet costs 2.3 times less from a level 45 base than from a level 82 one.

## Where things are

| File | What it does |
|---|---|
| `pricing/craft_data.py` | modifiers, tags, desecrated and Bloodmark modifiers, bases from poe2db |
| `pricing/craft_solver.py` | the solver: states, currencies, average price |
| `pricing/craft_routes.py` | ways and their comparison, choosing the base level |
| `pricing/craft_market.py` | trade requests, reading listings, choosing the base |
| `pricing/craft_goals.py` | ready-made goals by slot |
| `pricing/craft_quality.py` | jewellery quality as part of the goal |
| `modules/craft.py`, `ui/craft_window.py` | background work and the window |
| `tests/craft_sim.py` | an independent simulator: crafts items by the solver's strategy and compares the average price |

## Confirmed rules

By patch notes, item texts or live listings:

| Rule | Source |
|---|---|
| An item has at most one crafted modifier (essence, alloy) and at most one desecrated one | [0.5.0 patch notes](https://www.pathofexile.com/forum/view-thread/3932540); no rings with two crafted ones on trade |
| A Forgemark also works on a desecrated modifier, after which a bone can be used again | helmet and bow guides, shown several times |
| A flux turns one random resistance of another element into its own, keeping the tier; it does nothing if that one is already there | [poe2db](https://poe2db.tw/us/Stackable_Currency), a body armour guide |
| Astrid's Creativity allows one more crafted modifier; one per item, cannot be removed | [poe2db](https://poe2db.tw/us/Astrids_Creativity) |
| Fracturing Orb needs at least 4 modifiers that can be fractured; a desecrated one does not count; it does not work on a fractured item | [1.0 patch notes](https://pathofexile2.com/community/post/683), [poe2db](https://poe2db.tw/us/Fracturing_Orb) |
| Essence of the Breach adds a fractured modifier; other fractured ones do not get in its way | 1.0 patch notes; 139 Penumbra Rings with it on trade, some with a Forgemark |
| One reforge can mark two modifiers | a video; listings with two `forgemarked` modifiers |
| On a level 79 ring one catalyst gives 1% quality | a video: 1 of 20 gives "+1%" |
| "+3 to level" becomes "+4" at 34% quality | trade listings |
| Dusk, Gloam, Penumbra and Tenebrous rings have a different number of prefixes and suffixes; white Penumbra Rings are not sold | poe2db, trade |
| Omens of Crystallisation also work on alloys | 1.0 patch notes |
| A Forgemark replaces a modifier of your choice, the result is fractured, an item can be reforged once | [poe2db](https://poe2db.tw/us/Stackable_Currency), [poe2craft](https://poe2craft.com/codex/forgemarks) |
| A Forgemark takes a specific prefix or suffix | trade listings: `P1`, `S1` |
| Gnawed bones are for items up to level 64, Ancient ones give modifiers from level 40 | poe2db |
| Special desecrated modifiers need item level 65; at least one of the three options is special | PoE2 wiki (through a [list of rules](https://github.com/Rasslabsya4el/crafting-system)) |
| The Essence of the Abyss mark can be a prefix or a suffix, and desecration takes its place | trade listings, PoE2 wiki |
| Next to a Breach modifier, trade shifts the labels (stat, side, tier) of other fractured ones; `settle` in `pricing/trade_item.py` puts them back | 2026-12-30: 44 of 67 listings with two or more fractured modifiers |

## Assumptions

The game does not reveal these:

| Assumption | How reliable it is |
|---|---|
| Catalysts: at 20% quality matching modifiers roll 5 times more often | measured by Prohibited Library, 0.4 |
| Below item level 60 a catalyst gives 2% | **a guess** |
| A flux works on a resistance from an essence, which stays crafted; it does not touch a fractured one | **a guess**, looks like what a guide shows |
| The element tracked for a flux is one of the unwanted ones; the other counts as ordinary junk | a simplification: the plan is slightly more expensive than in reality |
| A magic item on an unusual base loses and gains slots the same way a rare one does | **a guess** |
| At 40% quality matching modifiers roll no more often than at 20% | on the safe side: there are no measurements |
| Special modifiers among the three options: 1 / 2 / 3 with 80% / 15% / 5% | as in Craft of Exile |
| A bone on a full item removes a random modifier; with a side omen, one from that side | as in Craft of Exile |
| After a Forgemark a prefix stays a prefix and a suffix a suffix | follows from listings, not stated directly |
| Greater and Perfect currency does not work on items below its minimum level | one source (poe2craft) |
| A second crafted modifier cannot be added even if the essence would remove the first one | on the safe side |

**Not calculated:** Vaal Orb and infusers, Divine Orb, runes (except Astrid's Creativity), Void Flux (chaos resistance), Omen of
Putrefaction, Upgrading Forgemark (only up to item level 35), more than two Forgemarks at once, jewels, Omens of Homogenising (they no
longer drop).

## Trade limit

Without signing in, trade allows 5 searches per 10 seconds, 15 per minute and 30 per 5 minutes. "Find on trade" uses up to 9, so it only
runs when you press the button. If the limit runs out halfway, the window calculates from what was found and says when to try again.
