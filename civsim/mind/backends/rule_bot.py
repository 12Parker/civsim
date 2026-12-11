"""Rule bot: acts on its most urgent drive using simple greedy plans.

Each drive has a handler that returns an Action or None ("can't help that drive right now"),
and the bot falls through to the next most urgent drive. It only uses what the mind knows:
the current observation plus the remembered map (`mind.seen`).
"""
from __future__ import annotations

import random

from civsim.mind.social import bundle_value, value_of
from civsim.protocol.actions import Action

Pos = tuple[int, int]

# Below these values a drive is not worth acting on.
TRIP = 25              # T6: the furthest a rule mind sets out to see a place it knows of
TINKER_CREATIVE, TINKER_OTHERS = 0.35, 0.08          # K2: chance an idle moment goes to making something
MONUMENT_RANGE, MONUMENT_WORK, MONUMENT_FOUND = 20, 0.6, 0.04     # K4
ART_CREATIVE, ART_OTHERS = 0.06, 0.015                              # K3
LANDWORK = 0.04                                                     # K5
VILLAGE_FOUND, VILLAGE_MOVE, VILLAGE_KIN, VILLAGE_DAYS = 0.004, 0.01, 0.05, 4   # daughter villages: chances a turn
CAVE_SHELTER, CAVE_TRIP, CAVE_TRIP_EVERY, CAVE_STAY = 4, 20, 150, 30     # T7
SITED = {"docks": ("ocean", "lake", "river", "open sea"), "shrine": ("standing stones",), "bridge": (),
         "watermill": ("river",), "mine": ("hills", "copper hills", "peaks"), "shipyard": ("ocean", "open sea", "lake")}
SITED_CLOSE = ("docks", "watermill", "mine", "shipyard")   # these must be right beside what they need
BUILDABLE_GROUND = ("grass", "beach", "scrub", "tundra", "desert")
OPPOSITE_DIR = {"e": "w", "w": "e", "ne": "sw", "sw": "ne", "nw": "se", "se": "nw", "n": "s", "s": "n"}
PARTY_NEAR = 4          # H2: a hero who isn't leading keeps this close to the leader
THRESHOLD = {"hunger": 0.25, "rest": 0.55, "safety": 0.2, "curiosity": 0.2, "social": 0.3, "ambition": 0.25,
             "kin": 0.5}
KIN_CONSENT = 0.25      # how much I must want a family myself before agreeing to one
FAMILY_TRUST = 0.6      # only start a family with someone trusted at least this much
LOW_ENERGY = 2
STUDY = 0.12            # T2: chance a calm, fed turn goes to study (times 0.5 + curiosity; 0.25 cut births)
STUDY_WALK = 10         # T2: how far a scholar walks to a place of learning
STUDY_KIN = 0.8         # T7: no study once the wish for family is this near its threshold
STUDY_PLACES = ("shrine", "library", "temple", "academy", "observatory", "printing_press")
SCRIBE = 0.03           # chance a turn, with reeds and an ink at hand, to write a manual of something I know
JOURNEY, JOURNEY_TURNS = 0.01, 400      # R5: chance a turn to set out for another people's home; how long to try
MEMORY_OF_PEOPLE = 30   # turns a last-seen position stays worth walking to
ACCEPT_MARGIN = 1.2     # want a bit more than I give ...
TRUST_GENEROSITY = 0.2  # ... less so if I trust them (never below an even trade)
DECLINE_COOLDOWN = 15
HUT_DETOUR = 4          # walk this far to rest in a hut's shelter
INVENT_CHANCE = 0.2     # chance per turn that a person with nothing left to make experiments
FIRE_DETOUR = 3         # walk this far to cook food by a fire   # turns before re-offering to someone who turned me down




WARM_DETOUR = 4          # tiles a rule mind will walk to shelter on a cold night


# M32: plans for the build grid, piece by piece (slot, shape). "{door}" is the first direction of the grid; the
# other walls go on every other edge. Kept as data; a builder works through the pieces in order.
PLANS = {
    "hut": [("walls", "wall"), ("wall_{door}@0", "door"), ("roof@0", "roof"), ("centre@0", "hearth")],
    "store": [("walls", "wall"), ("wall_{door}@0", "door"), ("roof@0", "roof"), ("centre@0", "chest")],
    "workshop": [("walls", "wall"), ("wall_{door}@0", "door"), ("roof@0", "roof"), ("centre@0", "workbench")],
}
BUILDER, BUILD_DAYS = 0.01, 6        # chance a turn to start a house (near home, rested); give up after (days)
STRONGHOLD, STRONGHOLD_FAR, STRONGHOLD_DAYS = 0.04, 25, 2   # chance a turn to set out; how far; give up after (days)
VOYAGE, VOYAGE_TURNS, VOYAGE_MIN =0.05, 150, 10     # L7: chance a turn at a coast with a boat; give up after; how far

RULE_CUSTOMS = ["Share food with anyone who is hungry.", "Teach every child a craft before they are grown.",
                "Never cut the last tree of a grove.", "Welcome strangers at the fire.",
                "Give the first catch of the season to the oldest.", "Mend what you break.",
                "Keep a fire burning in winter for those without a home.", "Tell the young where the good places are."]


class RuleBackend:
    def __init__(self, seed: int):
        self.rng = random.Random(seed)

    # ------------------------------------------------------------ top level

    def decide(self, obs: dict, mind) -> Action:
        if "commons" in obs["self"]:                       # B2: keep to my people's limits on the commons
            spare = {}
            for c in obs["self"]["commons"]:
                if c.get("spare"):
                    spare.setdefault(c["resource"], set()).update(tuple(p) for p in c["spare"])
            mind.spare = spare
        action = self._decide(obs, mind)
        if action is not None and action.type == "gather" and (mind.__dict__.get("spare") or {}):
            here = tuple(obs["self"]["pos"])
            res = action.params.get("resource")
            near = {p for p in (mind.spare.get(res) or ()) if mind.grid.distance(here, p) <= 1}
            if here in near or (res == "fish" and near):
                mind.blocked_gather = obs["turn"]
                other = self._decide_without(obs, mind, res)
                if other is not None:
                    action = other
        if "routine" in obs["self"] and isinstance(action, Action):
            action = self._lasting(obs, mind, action)    # M1: in a real day, what's worth doing goes on a while
        return action

    def _decide(self, obs: dict, mind) -> Action:
        me = obs["self"]
        if me["energy"] <= LOW_ENERGY:
            if me["satiety"] <= 1:                     # eating costs no energy: don't starve while resting
                food = self._food(obs, mind)
                edible = sorted((f for f in me["inventory"] if f in food), key=lambda f: -food[f])
                if edible:
                    return self._task(mind, "hunger", Action("eat", {"item": edible[0]}, reason="starving"))
            if "routine" in me and me["routine"]["now"] in ("sleep", "leisure") and me["energy"] <= 1:
                return self._task(mind, "resting", Action("sleep", reason="worn out"))     # C4: sleep it off
            return self._task(mind, "resting", Action("rest", {"hours": 1} if "routine" in me else {}, reason="exhausted"))
        if "routine" in me:
            daily = self._routine(obs, mind)            # C6: sleep at night, eat at mealtimes
            if daily is not None:
                return daily

        power = self._powers(obs, mind)                   # A1: burn a power when there's a reason (it costs no energy)
        if power is not None:
            return self._task(mind, "magic", power)
        if me.get("underground"):                         # T7: below, the cave decides
            return self._task(mind, "exploring", self._below(obs, mind))
        self._see_walls(obs, mind)
        walls, pos = mind.__dict__.get("walls") or set(), tuple(me["pos"])
        if walls and all((pos, d) in walls for d in mind.grid.dirs):    # walled in with no door: take one down
            return self._task(mind, "safety", Action("take", {"slot": f"wall_{mind.grid.dirs[0]}", "level": 0,
                                                              "where": "here"}, reason="walled in: making a way out"))
        shelter = self._cave_shelter(obs, mind)            # T7: a cave mouth close by on a cold night
        if shelter:
            return self._task(mind, "safety", shelter)
        fire = self._fire(obs, mind)
        if fire:
            return self._task(mind, "safety", fire)
        warm = self._warmth(obs, mind)
        if warm:
            return self._task(mind, "safety", warm)

        if me["inventory"].get("poultice") and me["health"] <= max(2, me["max_health"] // 2):
            return self._task(mind, "safety", Action("eat", {"item": "poultice"}, reason="tending my wounds"))   # L6
        answer = self._answer_proposal(obs, mind)
        if answer:
            return self._task(mind, "kin", answer)

        if "society" in me:
            voyage = self._voyage(obs, mind) or self._settle(obs, mind)   # L7: far shores
            if voyage:
                return self._task(mind, "journey", voyage)
        visit = self._visit(obs, mind)                    # L7: a trader among another people
        if visit:
            return self._task(mind, "journey", visit)
        needy = me["satiety"] < me["max_satiety"] * 0.35 or me["health"] <= me["max_health"] // 2
        if me.get("party") and not needy:                 # H2: a band of heroes keeps together and keeps a quest
            quest = self._party(obs, mind)
            if quest is not None:
                return self._task(mind, "journey", quest)
        fest = (me.get("society") or {}).get("festival_today") if not needy else None   # (needs first)
        if fest and me["energy"] >= 3:
            at = tuple(fest["pos"])
            if 1 < mind.grid.distance(tuple(me["pos"]), at) <= 30:
                step = self._step_toward(obs, mind, at, reason=f"going to the festival at {fest['place']}")
                if step is not None:
                    return self._task(mind, "kin", step)
        move = None if needy else self._village(obs, mind)    # a crowded home: found a daughter village, or move to one
        if move:
            return self._task(mind, "journey", move)
        house = None if needy else self._builder(obs, mind)   # M32: a house of pieces near home, from a plan
        if house:
            return self._task(mind, "building", house)
        hold = None if needy else self._stronghold(obs, mind)   # strongholds of an older age: claim one, delve
        if hold:
            return self._task(mind, "journey", hold)
        journey = self._journey(obs, mind)                # R5: on the road to another people's home
        if journey:
            return self._task(mind, "journey", journey)

        naming = self._name_a_place(obs, mind)            # T6: a place I've seen that my band has no name for
        if naming:
            return self._task(mind, "curiosity", naming)

        offer = next(iter(obs["offers_to_me"]), None)
        if offer:
            return self._task(mind, "trading", self._respond(offer, obs, mind))

        calm = (mind.drives.values["safety"] < THRESHOLD["safety"] and mind.drives.values["kin"] < THRESHOLD["kin"]
                and not any(a.get("danger") and a["distance"] <= 3 for a in obs.get("animals_nearby", [])))
        if "sites" in me and calm and me["satiety"] >= me["max_satiety"] * 0.6 and me["energy"] >= 4:
            made = (self._art(obs, mind, scale=0.25) or self._tinker(obs, mind, scale=0.25)    # K2-K3: making has its turn
                    or self._landwork(obs, mind))                                              # K5: and the land
            if made is not None:
                return self._task(mind, "making", made)
            monument = self._monument(obs, mind)           # K4: fed and rested, they work on the band's monument
            if monument is not None:
                return self._task(mind, "building", monument)
        safe = not any(a.get("danger") and a["distance"] <= 3 for a in obs.get("animals_nearby", []))
        if me.get("arcana", {}).get("talent") and safe and me["energy"] >= 4 and self.rng.random() < 0.4:
            craft = self._arcana(obs, mind)                # A1-A5: find lodes, rituals, heirlooms
            if craft is not None:
                return self._task(mind, "magic", craft)
        if "society" in me:
            civic = self._civic(obs, mind)                 # L5: customs (no energy cost; only a roll when one's due)
            if civic is not None:
                return self._task(mind, "customs", civic)
        family_now = (me.get("ready") and me.get("fertile") and mind.drives.values["kin"] >= THRESHOLD["kin"]
                      and any(p.get("fertile") and not p.get("kin") and p["distance"] <= 6 for p in obs["people_nearby"]))
        if "books" in me and safe and me["energy"] >= 4 and not family_now:
            scribe = self._scribe(obs, mind)               # writing things down; libraries (not when family calls:
                                                           # a soak found writing cut births by a third)
            if scribe is not None:
                return self._task(mind, "writing", scribe)

        if "tech" in obs and safe and me["energy"] >= 4 and me["satiety"] >= me["max_satiety"] * 0.5 and not family_now \
                and mind.drives.values["kin"] < THRESHOLD["kin"] * STUDY_KIN:   # T7: family first (births fell by 2/3)
            study = self._study(obs, mind)                 # T2: work at an idea, at a place of learning if one's near
            if study is not None:
                return self._task(mind, "studying", study)

        for drive, urgency in self._drive_order(obs, mind):
            if mind.drives.values[drive] < THRESHOLD[drive]:
                continue
            action = getattr(self, f"_{drive}")(obs, mind)
            if action is not None:
                return self._task(mind, drive, action)

        art = self._art(obs, mind)                         # K3: and sometimes, art
        if art is not None:
            return self._task(mind, "art", art)
        tinker = self._tinker(obs, mind)                   # K2: with time on their hands, they make things
        if tinker is not None:
            return self._task(mind, "making", tinker)

        if me["energy"] < me["max_energy"] and self.rng.random() < 0.5:
            return self._task(mind, "idle", Action("rest", {"hours": 1} if "routine" in me else {},
                                                   reason="nothing pressing"))
        return self._task(mind, "idle", self._explore(obs, mind) or Action("wait", reason="nothing to do"))

    FLEE_DIST = 2                                   # how close a dangerous animal comes before they step away

    # ------------------------------------------------------------ a working day (M1 of docs/day-plan.md)

    @staticmethod
    def _hours_left(obs) -> float:
        """Hours until the routine's current block ends."""
        t, r = obs["world"].get("time") or {}, obs["self"].get("routine") or {}
        if not t or not r.get("until"):
            return 1.0
        hh, mm = (int(x) for x in r["until"].split(":"))
        return max(0.25, ((hh + mm / 60) - (t["hour"] + t["minute"] / 60)) % 24)

    def _lasting(self, obs, mind, action: Action) -> Action:
        """Give an action hours: gathering, study and tending go on to the end of the block (up to 3 hours); a craft
        or a building goes on until it's made (the world ends it then)."""
        if "hours" in action.params or "until" in action.params:
            return action
        left = self._hours_left(obs)
        t = action.type
        if t in ("gather", "study", "tend", "read"):
            hours = min(3.0, left) if t != "gather" else min(2.0, left)
        elif t == "rest":
            hours = min(1.0, left)
        elif t in ("craft", "build"):
            hours = 6.0
        else:
            return action
        if hours < 0.5:
            return action
        return Action(t, {**action.params, "hours": round(hours, 2)}, reason=action.reason)

    def _trade(self, obs, mind) -> str:
        """The trade I work at: the skill I've most hours in (once 20), else one chosen by my aptitudes."""
        me = obs["self"]
        if me.get("trade"):
            return me["trade"]
        if "trade" not in mind.__dict__:
            g = me.get("genome") or {}
            options = [("farming", g.get("vigour", 1.0) * (1.2 if "field" in me["known_recipes"] else 0.8)),
                       ("foraging", g.get("vigour", 1.0) * 0.7),
                       ("cooking", g.get("hands", 1.0) * (1.0 if {"flour", "smoked_fish"} & set(me["known_recipes"]) else 0.5)),
                       ("making", g.get("hands", 1.0)),
                       ("building", g.get("vigour", 1.0) * 0.8)]
            if "tech" in obs:
                options.append(("scholarship", g.get("mind", 1.0) * 0.9))
            total = sum(w for _, w in options)
            x, acc = self.rng.random() * total, 0.0
            mind.__dict__["trade"] = options[-1][0]
            for name, w in options:
                acc += w
                if x < acc:
                    mind.__dict__["trade"] = name
                    break
        return mind.__dict__["trade"]

    def _workday(self, obs, mind):
        """What a working block is spent on, by trade. None: the usual choices (which then last, see _lasting)."""
        teach = self._teach(obs, mind)                     # R3: someone close by is learning what I know
        if teach is not None:
            return teach
        deal = self._orders(obs, mind)                     # W5: work orders, filled or put up
        if deal is not None:
            return deal
        master = self._apprentice(obs, mind)               # W3: learning a trade from a master
        if master is not None:
            return master
        trade = self._trade(obs, mind)
        work = self._project(obs, mind, trade)             # K6: a cart, a longboat, a bell; or a hand with one
        if work is not None:
            return work
        if trade == "farming":
            return self._farm(obs, mind)
        if trade == "cooking":
            return self._cook(obs, mind) or self._farm(obs, mind, harvest_only=True)
        if trade == "foraging" and obs["world"].get("forage") \
                and sum(obs["self"]["inventory"].values()) < obs["self"]["inventory_cap"] - 3:
            pos = tuple(obs["self"]["pos"])
            wanted = [r for r in ("berries", "fiber", "reeds", "herbs", "roots") if r in obs["catalog"]["resources"]]
            have = {}
            for p, t in mind.seen.items():
                if mind.grid.distance(pos, p) <= 2:
                    for r in wanted:
                        have[r] = have.get(r, 0) + (t.get("resources") or {}).get(r, 0)
            best = max(sorted(have), key=lambda r: have[r], default=None)
            if best and have[best] >= 3:
                return Action("forage", {"resource": best, "hours": 2}, reason=f"foraging for {best} round about")
        if trade == "foraging":
            return self._get_resource(obs, mind, {r: None for r in ("berries", "fiber", "reeds", "herbs", "roots")
                                                  if r in obs["catalog"]["resources"]}, "foraging")
        if trade == "scholarship" and "tech" in obs:
            return self._study(obs, mind)
        if trade == "making":
            return self._make(obs, mind)
        if trade == "building":
            return self._build_work(obs, mind) or self._make(obs, mind, stock_only=True)
        return None

    COOKED = {"flour", "bread", "stew", "smoked_fish", "dried_meat"}

    def _project(self, obs, mind, trade):
        """K6: work on my project (getting each stage's materials first); lend a hand with one close by whose
        materials are in; a maker or builder now and then sets out to make one they can supply."""
        pj = obs["self"].get("projects")
        if not pj:
            return None
        inv = obs["self"]["inventory"]
        mine = pj.get("mine")
        if mine is not None:
            name = mine["name"]
            if mine["materials_in"] or all(inv.get(m, 0) >= n for m, n in mine.get("needs", {}).items()):
                return Action("project", {"name": name, "hours": 2}, reason=f"working on the {mine['stage']} of my {name}")
            got = self._supply(obs, mind, mine.get("needs", {}), f"getting what the {mine['stage']} of my {name} takes")
            if got is not None:
                return got
            return None
        for q in pj.get("nearby", ()):
            if q["materials_in"]:
                return Action("project", {"name": q["name"], "with": q["owner"], "hours": 1},
                              reason=f"lending a hand with the {q['stage']} of a {q['name']}")
        aim = mind.__dict__.get("project_aim")
        if aim is None:
            if trade not in ("making", "building") or self.rng.random() > 0.15:
                return None
            names = sorted(n for n in (pj.get("blueprints") or {}) if not inv.get(n))   # one of each is enough
            aim = names[self.rng.randrange(len(names))] if names else None
            if aim is None:
                return None
            mind.__dict__["project_aim"] = aim
        first = ((pj.get("blueprints") or {}).get(aim) or {}).get("first")
        if not first:
            mind.__dict__.pop("project_aim", None)
            return None
        if all(inv.get(m, 0) >= n for m, n in first.items()):
            mind.__dict__.pop("project_aim", None)
            return Action("project", {"name": aim, "hours": 2}, reason=f"starting a {aim}")
        got = self._supply(obs, mind, first, f"getting what a {aim} takes")
        if got is None:
            mind.__dict__.pop("project_aim", None)             # can't supply it from here: give the idea up
        return got

    def _supply(self, obs, mind, cost: dict, reason: str):
        """Get what's missing of a cost: gather resources; make what I know how to make (planks, rope)."""
        inv, cat = obs["self"]["inventory"], obs["catalog"]["recipes"]
        pos = tuple(obs["self"]["pos"])
        for m, n in sorted(cost.items()):
            if inv.get(m, 0) >= n:
                continue
            r = cat.get(m)
            if r and m in obs["self"]["known_recipes"] and r.get("cost"):
                if all(inv.get(k, 0) >= v for k, v in r["cost"].items()):
                    station = r.get("station")
                    if station:
                        near = self._building_near(obs, mind, station, 12)
                        if near is None:
                            return None
                        if mind.grid.path_distance(pos, near) > 2:
                            return self._step_toward(obs, mind, near, f"taking my things to the {station}")
                    return Action("craft", {"item": m}, reason=reason)
                return self._materials(obs, mind, r["cost"], reason)
            return self._materials(obs, mind, {m: n}, reason)
        return None

    def _apprentice(self, obs, mind):
        """W3: without a trade of my own, ask a journeyman close by to take me on; as an apprentice, keep near my
        master during the working day and work at their trade."""
        me = obs["self"]
        if "orders" not in me:
            return None
        mid = me.get("master")
        if mid:
            m = next((p for p in obs["people_nearby"] if p["id"] == mid), None)
            skill = ((m or {}).get("trade") or {}).get("skill")
            if skill:                                      # work at the master's trade
                mind.__dict__["trade"] = skill if skill in ("farming", "cooking", "foraging", "building",
                                                            "scholarship") else "making"
            if m is not None and m["distance"] > 2:
                return self._step_toward(obs, mind, tuple(m["pos"]), f"going to work beside {m['name']}")
            return None
        mine = (me.get("skills") or {}).get(me.get("trade") or "", {}).get("level", "untried")
        if mine in ("journeyman", "expert", "master") or self.rng.random() > 0.1 \
                or mind.__dict__.get("asked_master", -999) > obs["turn"] - 3 * obs["world"]["day_length"]:
            return None
        for p in sorted(obs["people_nearby"], key=lambda p: (p["distance"], p["id"])):
            t = p.get("trade") or {}
            if p["distance"] <= 3 and p.get("adult") and t.get("level") in ("journeyman", "expert", "master"):
                mind.__dict__["asked_master"] = obs["turn"]
                return Action("apprentice", {"master": p["id"]}, reason=f"asking {p['name']} to teach me {t['skill']}")
        return None

    def _market_pool(self, obs, mind):
        """B1: on market day, take surplus to market and sell it for tallies; buy food (or a missing material) with
        them. Once nothing is left to do there, the day's market is done."""
        me, inv = obs["self"], obs["self"]["inventory"]
        if mind.__dict__.get("market_done") == obs["turn"] // obs["world"]["day_length"]:
            return None
        food = self._food(obs, mind)
        recipes = obs["catalog"]["recipes"]
        def keep(item):
            return 4 if item in food else 1 if item in recipes else 3
        surplus = sorted(((n - keep(k), k) for k, n in inv.items() if n - keep(k) >= 2), reverse=True)
        mp = me["market_prices"]
        tallies = mp.get("tallies", 0.0)
        want = None
        prices = mp.get("prices") or {}
        if me["satiety"] <= 0.6 * me.get("max_satiety", 10):
            want = next((g for g in sorted(prices, key=lambda g: prices[g]["price"]) if g in food
                         and prices[g]["stock"] >= 2), None)
        if want is None:
            for name in sorted(me["known_recipes"]):
                r = recipes.get(name)
                short = {k: v - inv.get(k, 0) for k, v in (r or {}).get("cost", {}).items() if inv.get(k, 0) < v}
                if len(short) == 1:
                    (g, n), = short.items()
                    if prices.get(g, {}).get("stock", 0) > n:
                        want = g
                        break
        if mp.get("prices") is None:                       # not there yet: go if there's business
            if surplus or (want is None and tallies >= 3 and me["satiety"] <= 5):
                return Action("travel", {"to": list(me["market"])}, reason="taking goods to market")
            return None
        if surplus:
            n, good = surplus[0]
            return Action("market", {"sell": {good: min(n, 10)}}, reason=f"selling {good} at the market")
        room = me.get("inventory_cap", 99) - sum(inv.values())
        if want and tallies > 0 and room >= 1:
            p = prices[want]
            n = next((n for n in ((2, 1) if want in food and room >= 2 else (1,))
                      if p.get(f"buy_{n}") is not None and p[f"buy_{n}"] <= tallies), None)
            if n:
                return Action("market", {"buy": {want: n}}, reason=f"buying {want} at the market")
        mind.__dict__["market_done"] = obs["turn"] // obs["world"]["day_length"]
        return None

    def _orders(self, obs, mind):
        """W5: fill an order I can (walking it over), make for one I know how to; a farmer without a sickle orders one."""
        me = obs["self"]
        if "orders" not in me:
            return None
        inv, known = me["inventory"], set(me["known_recipes"])
        for o in me["orders"]:
            if o["mine"]:
                continue
            if inv.get(o["item"], 0) >= o["count"]:
                if o["distance"] <= 3:
                    return Action("fill", {"order": o["id"]}, reason=f"bringing {o['name']} the {o['item']}")
                who = next((p for p in obs["people_nearby"] if p["id"] == o["by"]), None)
                if who is not None:
                    return self._step_toward(obs, mind, tuple(who["pos"]), f"taking {o['name']} the {o['item']}")
        if me.get("market") and me.get("market_prices") is not None:     # B1: a market with prices
            act = self._market_pool(obs, mind)
            if act is not None:
                return act
        if me.get("market"):                               # market day: take orders and goods to the market
            mk = tuple(me["market"])
            can = [o for o in me["orders"] if not o["mine"] and inv.get(o["item"], 0) >= o["count"]]
            if (can or any(o["mine"] for o in me["orders"])) and mind.grid.distance(tuple(me["pos"]), mk) > 2:
                return Action("travel", {"to": list(mk)}, reason="going to market")
            for o in can:
                if o["distance"] <= 2 * 3:                  # they've come to market too
                    return Action("fill", {"order": o["id"]}, reason=f"filling {o['name']}'s order at the market")
        for o in me["orders"]:
            r = obs["catalog"]["recipes"].get(o["item"])
            if not o["mine"] and o["item"] in known and r and not r.get("station"):
                if all(inv.get(k, 0) >= v for k, v in r["cost"].items()):
                    return Action("craft", {"item": o["item"]}, reason=f"making a {o['item']} for {o['name']}")
                got = self._materials(obs, mind, r["cost"], f"getting what {o['name']}'s {o['item']} takes")
                if got is not None:
                    return got
        if mind.__dict__.get("trade") == "farming" and not inv.get("sickle") and "sickle" in obs["catalog"]["recipes"] \
                and "sickle" not in known and not any(o["mine"] for o in me["orders"]) \
                and mind.__dict__.get("ordered", -999) < obs["turn"] - 3 * obs["world"]["day_length"]:
            food = self._food(obs, mind)
            pay = next((f for f in sorted(inv) if f in food and inv[f] >= 4), None)
            if pay:
                mind.__dict__["ordered"] = obs["turn"]
                return Action("order", {"item": "sickle", "count": 1, "pay": {pay: 2}}, reason="asking for a sickle")
        return None

    def _teach(self, obs, mind):
        """R3: a lesson for whoever within 2 tiles is studying an idea I know, or practising a skill I'm a journeyman
        at (and they're not)."""
        me = obs["self"]
        known, sk = set(me["known_recipes"]), me.get("skills") or {}
        good = {k for k, v in sk.items() if v["level"] in ("journeyman", "expert", "master")}
        for p in sorted(obs["people_nearby"], key=lambda p: (p["distance"], p["id"])):
            d = p.get("doing") or {}
            if p["distance"] > 2 or not d.get("topic"):
                continue
            if d["action"] == "study" and d["topic"] in known:
                return Action("lesson", {"topic": d["topic"], "hours": min(2.0, self._hours_left(obs))},
                              reason=f"teaching {p['name']} {d['topic'].replace('_', ' ')}")
            if me.get("trade") in good and d["action"] in ("craft", "gather", "build", "tend") \
                    and self.rng.random() < 0.1:
                return Action("lesson", {"topic": me["trade"], "hours": 1.0}, reason=f"showing {p['name']} how it's done")
        return None

    def _materials(self, obs, mind, cost: dict, reason: str):
        """Go and get what's missing of a cost (resources only); None if something can't be gathered."""
        inv, res = obs["self"]["inventory"], obs["catalog"]["resources"]
        missing = {k: n - inv.get(k, 0) for k, n in cost.items() if inv.get(k, 0) < n}
        if any(k not in res for k in missing):
            return None
        if sum(obs["self"]["inventory"].values()) + sum(missing.values()) > obs["self"]["inventory_cap"]:
            return None
        return self._get_resource(obs, mind, {k: None for k in sorted(missing)}, reason)

    def _make(self, obs, mind, stock_only: bool = False):
        """A maker's day: make the useful things I know and don't have (two of each at most), getting what they
        take; else lay in wood and stone."""
        me, inv, cat = obs["self"], obs["self"]["inventory"], obs["catalog"]["recipes"]
        pos = tuple(me["pos"])
        if not stock_only:
            cands = []
            for n in sorted(me["known_recipes"]):
                r = cat.get(n)
                if not r or r.get("kind") != "item" or n in self.COOKED or inv.get(n, 0) >= 2 or not r.get("cost"):
                    continue
                short = sum(max(0, k - inv.get(m, 0)) for m, k in r["cost"].items())
                cands.append((short, sum(r["cost"].values()), n))
            for short, _, n in sorted(cands):
                r = cat[n]
                station = r.get("station")
                if short == 0:
                    if station:
                        near = self._building_near(obs, mind, station, 12)
                        if near is None:
                            continue
                        if mind.grid.path_distance(pos, near) > 2:
                            return self._step_toward(obs, mind, near, f"taking my things to the {station}")
                    return Action("craft", {"item": n}, reason=f"making a {n.replace('_', ' ')}")
                got = self._materials(obs, mind, r["cost"], f"getting what a {n.replace('_', ' ')} takes")
                if got is not None:
                    return got
        stock = {r: None for r in ("wood", "stone") if inv.get(r, 0) < 4 and r in obs["catalog"]["resources"]}
        if stock and sum(inv.values()) < me["inventory_cap"] - 5:
            return self._get_resource(obs, mind, stock, "laying in wood and stone")
        return None

    def _build_work(self, obs, mind):
        """A builder's day: a building we don't have near here yet (the cheapest first), its materials first."""
        me, inv, cat = obs["self"], obs["self"]["inventory"], obs["catalog"]["recipes"]
        pos = tuple(me["pos"])
        here = next((x for x in obs["visible_tiles"] if tuple(x["pos"]) == pos), {})
        have = {(t.get("building") or {}).get("type") for p, t in mind.seen.items() if mind.grid.path_distance(pos, p) <= 6}
        refused = mind.__dict__.setdefault("build_refused", {})
        cands = []
        for n in sorted(me["known_recipes"]):
            r = cat.get(n)
            if not r or r.get("kind") != "building" or n in have or n == "field" or refused.get(n, 0) >= 2:
                continue
            cost = r.get("cost") or {}
            if not cost or any(k not in obs["catalog"]["resources"] for k in cost):
                continue
            cands.append((sum(cost.values()), n))
        for _, n in sorted(cands)[:3]:
            cost = cat[n]["cost"]
            if all(inv.get(k, 0) >= v for k, v in cost.items()):
                if here.get("building"):
                    free = self._nearest(mind, pos, lambda t: not t.get("building") and t.get("walkable", True))
                    return self._step_toward(obs, mind, free, "finding ground to build on") if free else None
                refused[n] = refused.get(n, 0) + 1          # forgiven when it's built (see _lasting's world events)
                return Action("build", {"type": n}, reason=f"building a {n.replace('_', ' ')}")
            got = self._materials(obs, mind, cost, f"getting what a {n.replace('_', ' ')} takes")
            if got is not None:
                return got
        return None

    def _farm(self, obs, mind, harvest_only: bool = False):
        me = obs["self"]
        pos = tuple(me["pos"])
        fields = [p for p, t in mind.seen.items() if (t.get("building") or {}).get("type") == "field"
                  and mind.grid.path_distance(pos, p) <= 12]
        ripe = [p for p in fields if mind.seen[p].get("resources", {}).get("grain", 0) >= 3]
        room = sum(me["inventory"].values()) < me["inventory_cap"] - 3
        if ripe and room:
            best = min(ripe, key=lambda p: (mind.grid.path_distance(pos, p), p))
            if best == pos:
                return Action("gather", {"resource": "grain"}, reason="bringing in the grain")
            return self._step_toward(obs, mind, best, "going to bring in the grain")
        if harvest_only:
            return None
        season = obs["world"].get("season")
        if fields and season != "winter":
            best = min(fields, key=lambda p: (mind.grid.path_distance(pos, p), p))
            if mind.grid.path_distance(pos, best) <= 1:
                return Action("tend", {}, reason="working the field")
            return self._step_toward(obs, mind, best, "going out to the field")
        if "field" in me["known_recipes"] and me["inventory"].get("wood", 0) >= 2:
            t = (obs.get("visible_tiles") or [{}])[0]
            here = next((x for x in obs["visible_tiles"] if tuple(x["pos"]) == pos), {})
            if not here.get("building") and here.get("terrain") in ("grass", "grassland", "meadow", "scrub", "steppe"):
                return Action("build", {"type": "field"}, reason="breaking a new field")
            del t
        if me["inventory"].get("grain", 0) < 6 and room:
            return self._get_resource(obs, mind, {"grain": None}, "gathering wild grain")
        return None

    def _cook(self, obs, mind):
        me, inv = obs["self"], obs["self"]["inventory"]
        known = set(me["known_recipes"])
        for item, need, station in (("bread", {"flour": 2}, "oven"), ("flour", {"grain": 3}, "quern"),
                                    ("smoked_fish", {"fish": 3}, "fire"), ("stew", {"meat": 1, "roots": 1}, "fire"),
                                    ("dried_meat", {"meat": 2}, "fire")):
            if item not in known or any(inv.get(k, 0) < n for k, n in need.items()):
                continue
            near = self._building_near(obs, mind, station, 12)
            if near is None:
                continue
            if mind.grid.path_distance(tuple(me["pos"]), near) <= 2:
                return Action("craft", {"item": item}, reason=f"making {item.replace('_', ' ')}")
            return self._step_toward(obs, mind, near, f"taking food to the {station}")
        return None

    def _routine(self, obs, mind):
        """C6: what the day is for. Night: go home (if it's close) and sleep. Mealtime: eat once, if there's food.
        Work, learning and leisure fall through to the usual choices (M1 gives work its hours)."""
        me, r = obs["self"], obs["self"]["routine"]
        if me.get("underground"):
            return None                                 # below, the cave decides (T7)
        if any(a.get("danger") and a["distance"] <= 1 for a in obs.get("animals_nearby", [])):
            return None                                 # a wolf at hand first (one further off doesn't keep a camp up)
        pos = tuple(me["pos"])
        if r["now"] != "sleep" and me["satiety"] <= 5:      # keep a few meals in hand: work waits on food
            food = self._food(obs, mind)
            if sum(food[f] * n for f, n in me["inventory"].items() if f in food) < 8:
                act = self._hunger(obs, mind)
                if act is not None:
                    return self._task(mind, "hunger", act)
        if r["now"] == "sleep" and obs["world"].get("watch") and not mind.__dict__.get("watched_day") == obs["world"]["day"]:
            near = [p for p in obs.get("people_nearby", []) if p["distance"] <= 3]
            wolves = [a for a in obs.get("animals_nearby", []) if a.get("danger") and a["distance"] <= 8]
            if wolves and near and not any((p.get("doing") or {}).get("action") == "watch" for p in near):
                awake = [p for p in near if (p.get("doing") or {}).get("action") != "sleep"]
                if all(me["id"] < p["id"] for p in awake):     # one of the camp stays up (the first, by name)
                    mind.__dict__["watched_day"] = obs["world"]["day"]
                    return self._task(mind, "safety", Action("watch", {"hours": 3}, reason="keeping watch: wolves about"))
        if r["now"] == "sleep":
            home = tuple(me["home"]) if me.get("home") else None
            if home and 0 < mind.grid.distance(pos, home) <= 12:
                return self._task(mind, "resting", Action("travel", {"to": list(home)}, reason="going home to sleep"))
            return self._task(mind, "resting", Action("sleep", reason="it's late"))
        if r["now"] in ("work", "learn") and me["satiety"] >= 3:
            work = self._workday(obs, mind)              # M1: a working day in one's trade
            if work is not None:
                return self._task(mind, "working", work)
        if r["now"] == "eat":
            key = (obs["world"]["day"], r["until"])
            if mind.__dict__.get("meal") != key:
                food = self._food(obs, mind)
                edible = sorted((f for f in me["inventory"] if f in food), key=lambda f: (-food[f], f))
                if edible and (me["satiety"] < me["max_satiety"]):
                    mind.__dict__["meal"] = key
                    return self._task(mind, "hunger", Action("eat", {"item": edible[0]}, reason="mealtime"))
                home = tuple(me["home"]) if me.get("home") else None     # nothing to eat: eat with the household
                if not edible and not obs["world"].get("hunger", True) and home and 1 < mind.grid.distance(pos, home) <= 12:
                    mind.__dict__["meal"] = key
                    return self._task(mind, "kin", Action("travel", {"to": list(home)}, reason="home for the meal"))
        return None

    def _drive_order(self, obs, mind):
        """Drives, most urgent first (a goal-directed mind reorders them by what it values)."""
        return mind.drives.ranked()

    @staticmethod
    def _task(mind, name: str, action: Action) -> Action:
        mind.current_task = name
        return action

    # ------------------------------------------------------------ drive handlers

    @staticmethod
    def _see_walls(obs, mind):
        """Edges with a wall (not a door) on the ground storey, from the tiles in view (build-grid worlds)."""
        walls = set()
        for t in obs["visible_tiles"]:
            for slot, what in (t.get("parts") or {}).items():
                if slot.startswith("wall_") and slot.endswith("@0") and " door" not in what:
                    d, pos = slot[5:-2], tuple(t["pos"])
                    walls.add((pos, d))
                    walls.add((mind.grid.step(pos, d), mind.grid.opposite[d]))
        mind.__dict__["walls"] = walls

    def _warmth(self, obs, mind):
        """On a cold winter night, get to shelter close by: a hut or a fire. (Walking 12 tiles every winter
        night cost so much foraging that populations fell by a fifth; 4 tiles keeps it a short detour.)"""
        me = obs["self"]
        if not obs["world"].get("cold_night") or me.get("shelter") or me["energy"] <= LOW_ENERGY:
            return None
        pos = tuple(me["pos"])
        spots = [p for p, t in mind.seen.items() if (t.get("building") or {}).get("type") in ("hut", "fire")
                 and mind.grid.path_distance(pos, p) <= WARM_DETOUR]
        if not spots:
            return None
        goal = min(spots, key=lambda p: (mind.grid.path_distance(pos, p), p))
        return self._step_toward(obs, mind, goal, reason="getting out of the cold")

    def _fire(self, obs, mind):
        """Remember which materials burned; put out fires next to you, run to ones close by."""
        burned = mind.__dict__.setdefault("burned_materials", set())
        for e in obs.get("last_events", []):
            if e["kind"] in ("ignited", "burned") and e["data"].get("material"):
                burned.add(e["data"]["material"])
        pos = tuple(obs["self"]["pos"])
        fires = sorted((mind.grid.distance(pos, tuple(t["pos"])), tuple(t["pos"]))
                       for t in obs["visible_tiles"] if (t.get("building") or {}).get("burning")
                       or any(v.endswith("(burning)") for v in (t.get("parts") or {}).values()))
        if not fires:
            return None
        dist, where = fires[0]
        if dist <= 1:
            return Action("douse", reason="putting out the fire")
        if dist <= 3:
            return self._step_toward(obs, mind, where, reason="running to the fire")
        return None

    STATION_ALIASES = {"fire": ("fire", "hearth")}

    def _station_step(self, obs, mind, station: str):
        """None if a station is within reach; an Action toward having one; or a material to gather for it."""
        names = self.STATION_ALIASES.get(station, (station,))
        pos = tuple(obs["self"]["pos"])
        for t in obs["visible_tiles"]:
            if mind.grid.distance(pos, tuple(t["pos"])) > 2:
                continue
            if (t.get("building") or {}).get("type") in names:
                return None
            if any(slot.startswith("centre@") and what.split(" ")[-1] in names
                   for slot, what in (t.get("parts") or {}).items()):
                return None
        shapes = obs["catalog"].get("shapes") or {}
        shape = next((n for n in names if n in shapes), None)
        if shape is None:
            return None                                  # nothing we can make stands in for it
        inv = obs["self"]["inventory"]
        item = next((f"{m}_{shape}" for m in shapes[shape]["from"] if inv.get(f"{m}_{shape}")), None)
        if item:
            here = next((t for t in obs["visible_tiles"] if tuple(t["pos"]) == pos), {})
            if not here.get("building") and "centre@0" not in (here.get("parts") or {}) and here.get("walkable", True):
                return Action("place", {"part": item, "slot": "centre", "level": 0}, reason=f"setting up a {shape}")
            return self._explore(obs, mind, reason=f"looking for a spot for a {shape}")
        for m, n in sorted(shapes[shape]["from"].items(), key=lambda kv: (kv[1] - inv.get(kv[0], 0), kv[0])):
            if inv.get(m, 0) >= n:
                return Action("shape", {"shape": shape, "material": m}, reason=f"making a {shape}")
        return min(shapes[shape]["from"], key=lambda m: (shapes[shape]["from"][m] - inv.get(m, 0), m))

    @staticmethod
    def _cost_with(recipe: dict, material: str) -> dict:
        slot, cost = recipe.get("material_slot"), dict(recipe["cost"])
        if material != slot:
            n = cost.pop(slot, 0)
            cost[material] = cost.get(material, 0) + n
        return cost

    @staticmethod
    def _preferred_material(mind, recipe: dict) -> str | None:
        """Once a person has seen the usual material burn, the first offered one they haven't."""
        burned = getattr(mind, "burned_materials", set())
        slot = recipe.get("material_slot")
        if not recipe.get("materials") or slot not in burned:
            return None
        return next((m for m in recipe["materials"] if m not in burned and m != slot), None)

    def _material_for(self, obs, mind, name: str, recipe: dict) -> str | None:
        """Build from a material nobody has seen burn, if the recipe offers one and we carry enough."""
        opts = recipe.get("materials") or []
        burned = getattr(mind, "burned_materials", set())
        if not opts or not burned:
            return None
        inv, cost, slot = obs["self"]["inventory"], recipe["cost"], recipe.get("material_slot")
        for m in opts:
            if m in burned or m == slot:
                continue
            need = {k: v for k, v in cost.items() if k != slot}
            need[m] = need.get(m, 0) + cost.get(slot, 0)
            if all(inv.get(k, 0) >= v for k, v in need.items()):
                return m
        return None

    def _hunger(self, obs, mind):
        me, inv, food = obs["self"], obs["self"]["inventory"], self._food(obs, mind)
        edible = sorted((f for f in inv if f in food), key=lambda f: -food[f])
        if edible and me["satiety"] < me["max_satiety"] - 1:
            fire = self._building_near(obs, mind, "fire", FIRE_DETOUR)
            if fire and mind.drives.values["hunger"] < 0.7 and mind.grid.path_distance(tuple(me["pos"]), fire) > 1:
                step = self._step_toward(obs, mind, fire, reason="going to cook by the fire")
                if step:
                    return step
            return Action("eat", {"item": edible[0]}, reason="hungry")
        hunt = self._hunt(obs, mind, armed_only=mind.drives.values["hunger"] < 0.6)
        if hunt:
            return hunt
        if mind.drives.values["hunger"] > 0.5 and not any(
                t.get("resources", {}).get("berries") for t in obs["visible_tiles"]):
            grow = self._cast(obs, mind, "growth")
            if grow:
                return grow
        return self._get_resource(obs, mind, self._food_sources(obs, mind), "looking for food") \
            or self._trade_for(obs, mind, {f: 1 for f in food}) \
            or self._explore(obs, mind, reason="searching for food")

    def _rest(self, obs, mind):
        me = obs["self"]
        if me["energy"] > LOW_ENERGY + 1:
            hut = self._building_near(obs, mind, "hut", HUT_DETOUR)
            if hut and mind.grid.path_distance(tuple(me["pos"]), hut) > 1:
                step = self._step_toward(obs, mind, hut, reason="heading to shelter")
                if step:
                    return step
        return Action("rest", reason="tired")

    def _building_near(self, obs, mind, btype: str, within: int):
        pos = tuple(obs["self"]["pos"])
        spots = [p for p, t in mind.seen.items()
                 if (t.get("building") or {}).get("type") == btype and mind.grid.path_distance(pos, p) <= within]
        return min(spots, key=lambda p: (mind.grid.path_distance(pos, p), p)) if spots else None

    def _flee(self, obs, mind):
        """Step away from dangerous animals within FLEE_DIST tiles."""
        danger = [tuple(a["pos"]) for a in obs.get("animals_nearby", [])
                  if a.get("danger") and a["distance"] <= self._flee_dist(mind)]
        if not danger:
            return None
        pos = tuple(obs["self"]["pos"])
        options = [(min(mind.grid.path_distance(mind.grid.step(pos, d), x) for x in danger), self.rng.random(), d)
                   for d in mind.grid.dirs if self._open(mind, pos, d)]
        if not options:
            return None
        best = max(options)
        return Action("move", {"dir": best[2]}, reason="getting away from a dangerous animal")

    def _flee_dist(self, mind) -> int:
        return self.FLEE_DIST

    def _hunt(self, obs, mind, armed_only: bool = True):
        """Go after a harmless animal nearby; with a weapon, or when hungry enough to try bare-handed."""
        me = obs["self"]
        has_weapon = any(me["inventory"].get(k) for k in ("spear", "bow", "copper_axe"))
        if armed_only and not has_weapon:
            return None
        if me["energy"] < 4 or sum(me["inventory"].values()) >= me["inventory_cap"] - 2:
            return None
        prey = [a for a in obs.get("animals_nearby", []) if not a.get("danger")
                and (has_weapon or (a["distance"] <= 1 and not a.get("fights_back")))]
        if not prey:
            return None
        target = prey[0]
        if target["distance"] <= 1:
            return self.armed(obs) or Action("hunt", {"animal": target["id"]}, reason=f"hunting a {target['species']}")
        return self._step_toward(obs, mind, tuple(target["pos"]), reason=f"stalking a {target['species']}")

    def _party(self, obs, mind):
        """H2: followers keep near the leader; a leader with no quest takes one (the nearest place heard of and not
        yet seen), goes there, and closes it on arrival with what they found."""
        me, P = obs["self"], obs["self"]["party"]
        pos = tuple(me["pos"])
        if not P["you_lead"]:
            lead = next((c for c in P["companions"] if c["id"] == P["leader"]), None)
            if lead and lead["distance"] > PARTY_NEAR and me["energy"] >= 3:
                return self._step_toward(obs, mind, tuple(lead["pos"]), reason=f"keeping up with {lead['name']}")
            return None
        at = mind.__dict__.get("quest_at")
        if P["quest"] and at is not None:
            if mind.grid.distance(pos, tuple(at[0])) <= 1:
                mind.__dict__.pop("quest_at")
                return Action("quest", {"done": True, "outcome": f"We reached {at[1]}."}, reason="the quest is done")
            if me["energy"] < 4 or me["satiety"] < me["max_satiety"] * 0.4 or me["health"] <= me["max_health"] // 2:
                return None                                # feed and mend first; the quest waits
            behind = [c for c in P["companions"] if c["distance"] > PARTY_NEAR * 2]
            if behind and self.rng.random() < 0.5:        # wait for the slow ones now and then
                return Action("rest", reason="waiting for the others")
            return self._step_toward(obs, mind, tuple(at[0]), reason=f"leading the way to {at[1]}")
        fed = me["satiety"] >= me["max_satiety"] * 0.6 and me["health"] >= me["max_health"] - 1
        if P["quest"] is None and me["energy"] >= 6 and fed:          # (a quest is for when the party is well)
            props = obs["catalog"].get("properties", {})
            warm = any(n and "warm" in props.get(k, ()) for k, n in me["inventory"].items())
            unseen = sorted(((mind.grid.distance(pos, tuple(p["pos"])), lid, p) for lid, p in (me.get("places") or {}).items()
                             if not p.get("visited") and 3 < mind.grid.distance(pos, tuple(p["pos"])) <= TRIP * 2
                             and (warm or p["kind"] not in ("peak", "glacier"))),       # the high cold needs something warm
                            key=lambda t: (t[0], t[1]))
            if unseen:
                _, lid, p = unseen[0]
                name = p.get("name") or p.get("about") or p["kind"]
                mind.__dict__["quest_at"] = (list(p["pos"]), name)
                return Action("quest", {"text": f"Reach {name}"}, reason="we need a quest")
        return None

    @staticmethod
    def armed(obs):
        """B2 (worlds where things are held): take my best weapon in hand first, if it isn't already."""
        me = obs["self"]
        w = me.get("weapon")
        if w and (me.get("held") or {}).get("main") != w:
            return Action("equip", {"item": w, "hand": "main"}, reason=f"taking my {w.replace('_', ' ')} in hand")
        return None

    def _cast(self, obs, mind, effect: str, **params):
        """Cast a known spell with this effect if the materials are at hand."""
        for name, r in sorted(obs["catalog"]["recipes"].items()):
            if r["kind"] != "spell" or effect not in r.get("effects", {}):
                continue
            inv = obs["self"]["inventory"]
            if all(inv.get(k, 0) >= v for k, v in r["cost"].items()) and obs["self"]["energy"] >= 4:
                return Action("cast", {"spell": name, **params}, reason=f"casting {name}")
        return None

    def _safety(self, obs, mind):
        if any(a.get("danger") and a["distance"] <= 2 for a in obs.get("animals_nearby", [])):
            calm = self._cast(obs, mind, "calm")
            if calm:
                return calm
        flee = self._flee(obs, mind)
        if flee:
            return flee
        me = obs["self"]
        if me["health"] <= me["max_health"] - 2:
            heal = self._cast(obs, mind, "heal")
            if heal:
                return heal
        # Health comes back only when fed, so safety means: eat if you can, otherwise rest.
        me, inv, food = obs["self"], obs["self"]["inventory"], self._food(obs, mind)
        edible = [f for f in inv if f in food]
        if edible and me["satiety"] < me["max_satiety"]:
            return Action("eat", {"item": sorted(edible, key=lambda f: -food[f])[0]}, reason="recovering")
        if me["satiety"] < me["max_satiety"] // 2:
            return self._hunger(obs, mind)
        if "routine" in me:                            # C2: the fed heal by the hour whatever they do; rest only when low
            return Action("rest", {"hours": 2}, reason="recovering") if me["health"] <= 2 else None
        return Action("rest", reason="recovering")

    @staticmethod
    def _name_a_place(obs, mind):
        from civsim.mind import naming
        for lid, place in sorted((obs["self"].get("places") or {}).items()):
            if place["seen"] and not place["name"]:
                name = naming.place_name(obs["self"].get("band", 0), lid, place["kind"])
                return Action("name_place", {"landmark": lid, "name": name}, reason=f"naming the {place['kind']}")
        return None

    def _journey(self, obs, mind):
        """R5: now and then, a curious, rested person sets out for another people's home they've seen or heard of,
        and keeps going until they get there (or give up after JOURNEY_TURNS)."""
        me = obs["self"]
        j = mind.__dict__.get("journey")
        pos = tuple(me["pos"])
        if j is not None:
            lid, at, since = j
            if mind.grid.distance(pos, at) <= 1 or obs["turn"] - since > JOURNEY_TURNS or me["energy"] < 3:
                mind.__dict__.pop("journey")
                if mind.grid.distance(pos, at) <= 1:
                    mind.__dict__["visiting"] = (at, obs["turn"])      # L7: stay a while and trade
                return None
            return self._step_toward(obs, mind, at, reason="on the road to a far people")
        if me["energy"] < 7 or mind.drives.values["curiosity"] < THRESHOLD["curiosity"]:
            return None
        mine = me.get("band")
        far = [(lid, p) for lid, p in (me.get("places") or {}).items() if p["kind"] == "settlement"
               and p.get("built_by") not in (None, mine) and not p.get("visited")
               and mind.grid.distance(pos, tuple(p["pos"])) <= 220]
        if not far or self.rng.random() > JOURNEY:      # (roll only when there's somewhere to go: old worlds unchanged)
            return None
        lid, p = min(far, key=lambda kv: (mind.grid.distance(pos, tuple(kv[1]["pos"])), kv[0]))
        mind.__dict__["journey"] = (lid, tuple(p["pos"]), obs["turn"])
        return self._step_toward(obs, mind, tuple(p["pos"]), reason=f"setting out for {p['name'] or p['about']}")

    def _voyage(self, obs, mind):
        """L7: now and then a curious, rested person with a boat sets out from the coast in the direction with the
        most open water and keeps on until they reach land at least VOYAGE_MIN tiles from where they set out (or
        give up after VOYAGE_TURNS); then they settle there for a while."""
        me = obs["self"]
        pos, grid = tuple(me["pos"]), mind.grid
        v = mind.__dict__.get("voyage")
        seas = set(me.get("can_cross", [])) & {"ocean", "open sea"}
        if v is None:
            packing = mind.__dict__.get("packing")       # (turn begun, the coast I meant to sail from, heading)
            if packing is not None and (not seas or obs["turn"] - packing[0] > 3 * obs["world"].get("day_length", 10)):
                mind.__dict__.pop("packing")             # gave up (lost the boat, or took too long)
                return None
            if packing is None and (not seas or me["energy"] < 7
                                    or mind.drives.values["curiosity"] < THRESHOLD["curiosity"]):
                return None
            if packing is not None and me["energy"] < 4:
                return None                              # rest first; the errand keeps
            hut = (obs["catalog"].get("recipes") or {}).get("hut") if "hut" in me["known_recipes"] else None
            missing = {k: n for k, n in (hut or {}).get("cost", {}).items() if me["inventory"].get(k, 0) < n}
            if packing is not None:
                coast, heading = packing[1], packing[2]
                if missing:                              # a settler sets out with what a hut takes
                    where = {k: v for k in missing if (v := self._resource_tiles(mind, k))}
                    return self._get_resource(obs, mind, where, reason="packing for a voyage") if where \
                        else self._explore(obs, mind, reason="looking for what a new home takes")
                if pos != coast:                         # packed: back to the shore I chose
                    return self._step_toward(obs, mind, coast, reason="heading back to the coast to sail")
                mind.__dict__.pop("packing")
                best = heading
            else:
                ahead = {}
                for d in grid.dirs:                      # how much open water lies each way (as far as I can see)
                    q, n = pos, 0
                    for _ in range(3):
                        q = grid.step(q, d)
                        if (mind.seen.get(q) or {}).get("terrain") in seas:
                            n += 1
                    ahead[d] = n
                best = max(sorted(ahead), key=lambda d: ahead[d])
                if ahead[best] < 2 or self.rng.random() > VOYAGE:   # (roll only at a coast, with a boat)
                    return None
                if missing:
                    mind.__dict__["packing"] = (obs["turn"], pos, best)   # gather what a hut takes, then come back
                    return self._voyage(obs, mind)
            v = mind.__dict__["voyage"] = (best, pos, obs["turn"])
        d, start, since = v
        if obs["turn"] - since > VOYAGE_TURNS:
            mind.__dict__.pop("voyage")
            return None
        order = list(grid.dirs)
        for turn in sorted(range(len(order)), key=lambda k: (min(k, len(order) - k), k)):   # ahead first, then aside
            dd = order[(order.index(d) + turn) % len(order)]
            nxt = grid.step(pos, dd)
            t = mind.seen.get(nxt) or {}
            land = t.get("walkable", False) and t.get("terrain") not in seas
            if land and grid.distance(nxt, start) >= VOYAGE_MIN:
                mind.__dict__.pop("voyage")
                mind.__dict__["settling"] = (nxt, obs["turn"])
                return Action("move", {"dir": dd}, reason="making landfall on a far shore")
            if t.get("terrain") in seas:                 # (land near where we set out: sail on past it)
                if turn:
                    mind.__dict__["voyage"] = (dd, start, since)
                return Action("move", {"dir": dd}, reason="sailing for a far shore")
        mind.__dict__.pop("voyage")
        return None

    def _settle(self, obs, mind):
        """L7: newly ashore, build a hut here if I can (gathering for it nearby), for a few days."""
        s = mind.__dict__.get("settling")
        if s is None:
            return None
        at, since = s[0], s[1]
        village = s[2:] == ("village",)                   # a daughter village's first hut: built in the village
        me = obs["self"]
        if obs["turn"] - since > 5 * obs["world"].get("day_length", 10) or "hut" not in me["known_recipes"]:
            mind.__dict__.pop("settling")
            return None
        cost = obs["catalog"]["recipes"].get("hut", {}).get("cost", {}) if isinstance(obs["catalog"].get("recipes"), dict) else {}
        missing = sorted(k for k, n in cost.items() if me["inventory"].get(k, 0) < n)
        if not missing:
            pos = tuple(me["pos"])
            here = mind.seen.get(pos) or {}
            if village and (mind.grid.distance(pos, tuple(at)) > 1 or here.get("building_id")
                            or here.get("terrain") not in BUILDABLE_GROUND):
                spot = self._nearest(mind, tuple(at), lambda t: t.get("terrain") in BUILDABLE_GROUND
                                     and not t.get("building_id") and not t.get("parts")
                                     and mind.grid.distance(tuple(t["pos"]), tuple(at)) <= 2)
                step = self._step_toward(obs, mind, spot, reason="going home to build a hut") if spot else None
                if step is not None:
                    return step
                if not spot:
                    mind.__dict__.pop("settling")
                    return None
            mind.__dict__.pop("settling")
            return Action("build", {"type": "hut"}, reason="building a hut in the new village" if village
                          else "building on the new shore")
        near = {k: [p for p in self._resource_tiles(mind, k) if mind.grid.distance(p, at) <= 12] for k in missing}
        near = {k: v for k, v in near.items() if v}        # only what's here: not the old home across the water
        if near:
            return self._get_resource(obs, mind, near, reason="gathering for a hut" if village
                                      else "gathering to build on the new shore")
        if village:
            mind.__dict__.pop("settling")                 # nothing for it near the village: another day
            return None
        return self._explore(obs, mind, reason="looking over the new shore")

    # ------------------------------------------------------------ M32: houses built from plans, piece by piece

    @staticmethod
    def plan_pieces(plan: str, dirs) -> list[tuple[str, str]]:
        out = []
        for slot, shape in PLANS[plan]:
            if slot == "walls":
                out += [(f"wall_{d}@0", shape) for d in dirs[1:]]
            else:
                out.append((slot.replace("{door}", dirs[0]), shape))
        return out

    def _slot_filled(self, mind, at, slot) -> bool:
        if slot in ((mind.seen.get(at) or {}).get("parts") or {}):
            return True
        if slot.startswith("wall_"):                      # a wall on an edge may be kept under the tile across it
            d, lv = slot[5:].split("@")
            return f"wall_{OPPOSITE_DIR.get(d, d)}@{lv}" in ((mind.seen.get(mind.grid.step(at, d)) or {}).get("parts") or {})
        return False

    def _builder(self, obs, mind):
        """Start a house near home now and then (a hut, or a store when carrying a lot, or a workshop for makers);
        then work through its pieces: shape a part from what I carry, or gather what it needs, and place it."""
        me = obs["self"]
        shapes = obs["catalog"].get("shapes") or {}
        if not shapes.get("wall") or not obs["catalog"].get("levels") or "home" not in me:
            return None
        b = mind.__dict__.get("building")
        if b is None:
            if me["energy"] < 6 or self.rng.random() > BUILDER:
                return None
            home = tuple(me["home"])
            houses = sum(1 for p, t in mind.seen.items() if mind.grid.distance(p, home) <= 4 and "roof@0" in (t.get("parts") or {}))
            unfinished = [p for p, t in mind.seen.items() if mind.grid.distance(p, home) <= 4 and self._half_built(t)
                          and p not in mind.blocked]
            if unfinished:                                # finish a house someone left before starting another
                at = min(unfinished, key=lambda p: (mind.grid.distance(p, home), p))
            else:
                if houses >= 3:
                    return None                           # enough houses here already
                sites = [p for p, t in mind.seen.items() if mind.grid.distance(p, home) <= 4 and t.get("walkable", True)
                         and t.get("terrain") in BUILDABLE_GROUND and not t.get("building_id") and not t.get("parts")
                         and p not in mind.blocked]
                if not sites:
                    return None
                at = min(sites, key=lambda p: (mind.grid.distance(p, home), p))
            plan = "store" if sum(me["inventory"].values()) > 0.7 * me.get("capacity", 20) else \
                "workshop" if "making things" in " ".join(mind.traits).lower() and "workbench" in shapes else "hut"
            b = mind.__dict__["building"] = {"plan": plan, "at": at, "since": obs["turn"]}
        return self._build_step(obs, mind, b)

    def _village(self, obs, mind):
        """When home is crowded: now and then an ambitious or curious person sets out for a good site and founds a
        village there; others move to one of their people's villages. Whoever arrives to found and finds a
        village already there moves into it."""
        me = obs["self"]
        v = me.get("villages")
        if not v:
            return None
        pos, g = tuple(me["pos"]), mind.grid
        mine = next((x for x in v["villages"] if x["mine"]), None)
        day = obs["turn"] // obs["world"].get("day_length", 10)
        if mine and "hut" in me["known_recipes"] and "settling" not in mind.__dict__ \
                and mind.__dict__.get("hut_check") != day and g.distance(pos, tuple(mine["pos"])) <= 6:
            mind.__dict__["hut_check"] = day              # a village needs a hut (to rest, and to raise children in)
            if not any((t.get("building") or {}).get("type") == "hut" and g.distance(p, tuple(mine["pos"])) <= 2
                       for p, t in mind.seen.items()):
                mind.__dict__["settling"] = (tuple(mine["pos"]), obs["turn"], "village")
        if (mind.__dict__.get("settling") or ())[2:] == ("village",):
            settle = self._settle(obs, mind)
            if settle is not None:
                return settle
        errand = mind.__dict__.get("village_errand")
        if errand is not None:
            to = tuple(errand["to"])
            if obs["turn"] - errand["since"] > VILLAGE_DAYS * obs["world"].get("day_length", 10):
                mind.__dict__.pop("village_errand")
                return None
            if g.distance(pos, to) <= 1:
                mind.__dict__.pop("village_errand")
                there = next((x for x in v["villages"] if g.distance(to, tuple(x["pos"])) <= 2 and not x["mine"]), None)
                if there is not None:
                    return Action("move_to", {"village": there["id"]}, reason=f"making {there['name']} my home")
                if errand["do"] == "found" and v.get("can_found"):
                    return Action("found_village", {}, reason="founding a new village: home is crowded")
                return None
            step = self._step_toward(obs, mind, to, reason=errand["why"])
            if step is None:
                mind.__dict__.pop("village_errand")
            return step
        if me["energy"] < 5:
            return None
        kin = [x for x in v["villages"] if not x["mine"] and x["family"]]
        if kin and not mine and v["home_people"] > v["crowd"] // 2 \
                and self.rng.random() < VILLAGE_KIN:      # family went: follow them, while home keeps half a crowd
            x = max(kin, key=lambda x: (x["family"], -x["distance"], x["id"]))
            mind.__dict__["village_errand"] = {"do": "move", "to": x["pos"], "since": obs["turn"],
                                               "why": f"following my family to {x['name']}"}
            return self._village(obs, mind)
        if not v["crowded"]:
            return None
        dv = mind.drives.values
        bold = max(dv.get("ambition", 0), dv.get("curiosity", 0))
        if v.get("can_found") and v.get("sites") and bold >= THRESHOLD["ambition"] \
                and self.rng.random() < VILLAGE_FOUND * (0.5 + bold):
            site = min(v["sites"], key=lambda s: (s["distance"], s["pos"]))
            mind.__dict__["village_errand"] = {"do": "found", "to": site["pos"], "since": obs["turn"],
                                               "why": "setting out to found a village: home is crowded"}
            return self._village(obs, mind)
        open_ = [x for x in v["villages"] if not x["mine"] and x["people"] < v["crowd"]]
        if open_ and self.rng.random() < VILLAGE_MOVE:
            x = min(open_, key=lambda x: (x["people"], x["distance"], x["id"]))
            mind.__dict__["village_errand"] = {"do": "move", "to": x["pos"], "since": obs["turn"],
                                               "why": f"moving to {x['name']}: home is crowded"}
            return self._village(obs, mind)
        return None

    @staticmethod
    def _half_built(t: dict) -> bool:
        """A tile with walls on the ground and no roof or building: a house someone started and left."""
        ps = t.get("parts") or {}
        return (t.get("walkable", True) and t.get("terrain") in BUILDABLE_GROUND and not t.get("building_id")
                and "roof@0" not in ps and any(k.startswith("wall_") and k.endswith("@0") for k in ps))

    def _build_step(self, obs, mind, b):
        me, shapes = obs["self"], obs["catalog"].get("shapes") or {}
        at, pos, inv = tuple(b["at"]), tuple(me["pos"]), me["inventory"]
        refused = sum(1 for e in obs.get("last_events", []) if e.get("kind") == "action_rejected" and e.get("actor") == me["id"]
                      and (e.get("data") or {}).get("action", {}).get("type") in ("place", "shape"))
        b["refused"] = b.get("refused", 0) + refused
        if obs["turn"] - b["since"] > BUILD_DAYS * obs["world"].get("day_length", 10) or b["refused"] >= 2 \
                or (mind.seen.get(at) or {}).get("building_id"):     # too long, refused, or someone built there
            mind.__dict__.pop("building", None)
            mind.__dict__["building_end"] = "gave up"
            return None
        todo = [(slot, shape) for slot, shape in self.plan_pieces(b["plan"], mind.grid.dirs)
                if shape in shapes and not self._slot_filled(mind, at, slot)]
        if not todo:
            mind.__dict__.pop("building", None)
            mind.__dict__["building_end"] = "done"
            return None
        slot, shape = todo[0]
        held = next((k for k in sorted(inv) if inv[k] > 0 and k.endswith(f"_{shape}") and k[:-len(shape) - 1] in shapes[shape]["from"]), None)
        if held:
            if pos != at:
                step = self._step_toward(obs, mind, at, reason=f"carrying a {shape} to the {b['plan']}")
                if step is None:
                    mind.__dict__.pop("building", None)
                    mind.__dict__["building_end"] = "no way there"
                return step
            name, lv = slot.split("@")
            return Action("place", {"part": held, "slot": name, "level": int(lv)}, reason=f"building a {b['plan']}: the {shape}")
        options = sorted(shapes[shape]["from"].items(), key=lambda kv: (max(0, kv[1] - inv.get(kv[0], 0)), kv[0]))
        for m, n in options:
            if inv.get(m, 0) >= n:
                return Action("shape", {"shape": shape, "material": m}, reason=f"making a {shape} for the {b['plan']}")
        where = {m: tiles for m, _ in options if (tiles := [p for p in self._resource_tiles(mind, m) if mind.grid.distance(p, at) <= 15])}
        if where:
            return self._get_resource(obs, mind, where, reason=f"gathering for the {b['plan']}")
        mind.__dict__.pop("building", None)               # nothing for it nearby: maybe another time
        mind.__dict__["building_end"] = "nothing to build it with nearby"
        return None

    def _stronghold(self, obs, mind):
        """Now and then a curious, rested person sets out for an old stronghold they know of: to claim it for their
        people if nobody holds it (or, if ambitious, one another people holds), or to search a dungeon's rooms."""
        me = obs["self"]
        holds = me.get("strongholds")
        if not holds:
            return None
        pos = tuple(me["pos"])
        errand = mind.__dict__.get("stronghold")
        if errand is not None:
            sid, what, since = errand
            h = next((x for x in holds if x["id"] == sid), None)
            if h is None or obs["turn"] - since > STRONGHOLD_DAYS * obs["world"].get("day_length", 10) \
                    or (what == "claim" and h["ours"]) or (what == "delve" and (not h.get("rooms_left") or me["energy"] < 4)):
                mind.__dict__.pop("stronghold")
                return None
            if mind.grid.distance(pos, tuple(h["pos"])) <= 1:
                if what == "claim":
                    mind.__dict__.pop("stronghold")
                    return Action("claim", {"stronghold": sid}, reason=f"taking {h['name']} for my people")
                if any(e.get("kind") == "delve_driven_back" and e.get("actor") == me["id"] for e in obs.get("last_events", [])):
                    mind.__dict__.pop("stronghold")              # driven back: not alone, and not unarmed, next time
                    return None
                return self.armed(obs) or Action("delve", {"stronghold": sid}, reason=f"searching the halls under {h['name']}")
            step = self._step_toward(obs, mind, tuple(h["pos"]), reason=f"going to {h['name']}")
            if step is None:
                mind.__dict__.pop("stronghold")
            return step
        seat = next((h for h in holds if h.get("seat")), None)
        if seat and me["energy"] <= 4 and 2 < mind.grid.distance(pos, tuple(seat["pos"])) <= 15:
            step = self._step_toward(obs, mind, tuple(seat["pos"]), reason=f"going home to {seat['name']} to rest")
            if step is not None:                         # (resting by its walls is restful; it keeps the claim too)
                return step
        if me["energy"] < 6 or mind.drives.values["curiosity"] < THRESHOLD["curiosity"]:
            return None
        bold = mind.drives.values.get("ambition", 0) >= 0.6
        claim = lambda h: not h["ours"] and (h["held_by"] is None or bold)
        cands = [h for h in holds if h["distance"] <= STRONGHOLD_FAR
                 and (claim(h) or (h["kind"] == "dungeon" and h.get("rooms_left")))]
        if not cands or self.rng.random() > STRONGHOLD:
            return None
        h = min(cands, key=lambda h: (h["distance"], h["id"]))
        mind.__dict__["stronghold"] = (h["id"], "claim" if claim(h) else "delve", obs["turn"])
        return self._stronghold(obs, mind)

    def _visit(self, obs, mind):
        """L7: arrived at another people's home, stay two days as a trader: offer my spare goods to the hosts
        for things they carry that I lack (the trades build ties between the peoples and teach the world what
        things are worth)."""
        v = mind.__dict__.get("visiting")
        if v is None:
            return None
        at, since = v
        me = obs["self"]
        if obs["turn"] - since > 2 * obs["world"].get("day_length", 10):
            mind.__dict__.pop("visiting")
            return None
        hosts = [p for p in obs["people_nearby"] if p.get("band") not in (None, me.get("band"))]
        if not hosts:
            return self._step_toward(obs, mind, at, reason="looking for the hosts") \
                if mind.grid.distance(tuple(me["pos"]), at) > 2 else None
        wants = {k for p in hosts for k, n in p.get("carrying", {}).items() if n > 0 and not me["inventory"].get(k)
                 and k in obs["catalog"]["resources"]}
        deal = self._trade_for(obs, mind, wants) if wants else None
        if deal is not None:
            deal.reason = "trading with the hosts"
        return deal

    def _decide_without(self, obs, mind, res):
        """B2: what to do instead of taking more of `res` from a commons today (its tiles are spared)."""
        food = self._food(obs, mind)
        sources = {f: None for f in food if f != res}
        act = self._get_resource(obs, mind, sources, "finding food elsewhere") if res in food else None
        if act is None:
            act = Action("rest", reason=f"leaving the {res} for tomorrow")
        return act

    def _commons_limit(self, obs, mind):
        """B2: a commons near us is thinning and we have no limit on it: put one to my people. The share is what it
        grows back in a day, split among us (GovSim's sustainable share)."""
        me, so = obs["self"], obs["self"].get("society") or {}
        day = obs["turn"] // obs["world"]["day_length"]
        if mind.__dict__.get("limit_asked", -99) > day - 3:
            return None
        pending = {(pr.get("limit") or {}).get("resource") for pr in (so.get("proposals") or {}).values()}
        for c in me.get("commons") or ():
            if c["health"] in ("thinning", "low", "failing") and "limit" not in c and c["resource"] not in pending:
                us = 1 + sum(1 for p in obs["people_nearby"] if p.get("band", me.get("band")) == me.get("band"))
                share = max(1, int(max(1.0, c["regrows"]) // us))
                mind.limit_asked = day
                return Action("propose_custom", {"text": f"Take no more than {share} {c['resource']} a day from "
                                                         f"{c['name']}", "limit": {"resource": c["resource"], "per_day": share}},
                              reason=f"the {c['resource']} is {c['health']}")
        return None

    def _civic(self, obs, mind):
        """L5: back a custom my leader, or someone I trust, has put to us; as leader, now and then put one."""
        me, so = obs["self"], obs["self"]["society"]
        lead = (so.get("leader") or {}).get("id")
        if "commons" in me:
            ask = self._commons_limit(obs, mind)
            if ask is not None:
                return ask
            if me.get("board") is not None:                # B3: warn others on the board of a commons in trouble
                day = obs["turn"] // obs["world"]["day_length"]
                bad = next((c for c in me["commons"] if c["health"] in ("failing", "collapsed")), None)
                if bad and mind.__dict__.get("warned", {}).get(bad["id"], -99) < day - 3:
                    mind.__dict__.setdefault("warned", {})[bad["id"]] = day
                    return Action("post", {"text": f'{bad["name"].capitalize()} is {bad["health"]}: take none until '
                                                   f'it grows back.'}, reason="warning the others")
        for cid, pr in sorted((so.get("proposals") or {}).items()):
            if pr["mine"]:
                continue
            lim = pr.get("limit")
            if lim and any(c["resource"] == lim["resource"] and c["health"] != "thriving"
                           for c in me.get("commons") or ()):   # B2: a limit on a thinning commons makes sense
                return Action("support_custom", {"custom": cid}, reason=f'backing "{pr["text"]}"')
            by = next((pid for pid, n in mind.names.items() if n == pr["by"]), None)
            trust = mind.relations.people[by].trust if by in mind.relations.people else 0.0
            if by == lead or trust >= 0.5:
                return Action("support_custom", {"custom": cid}, reason=f'backing "{pr["text"]}"')
        if lead == me["id"] and len(so.get("customs", [])) < 6 and not so.get("proposals") and self.rng.random() < 0.005:
            options = [c for c in RULE_CUSTOMS if c not in so.get("customs", [])]
            if options:
                return Action("propose_custom", {"text": self.rng.choice(options)}, reason="putting a custom to my people")
        return None

    def _study(self, obs, mind):
        """T2: keep at one idea until it's understood: the cheapest of what's next (ideas my people already hold
        first: someone can help), at a place of learning when one is within reach."""
        t = obs["tech"]
        nxt = {n["idea"]: n for n in t.get("next", [])}
        if not nxt:
            return None
        curious = mind.drives.values.get("curiosity", 0.5)
        focus = mind.__dict__.get("study_focus")
        if focus not in nxt:
            if self.rng.random() >= STUDY * (0.5 + curious):
                return None
            shared = t.get("people_focus")                       # R5: what my people are working toward, first
            focus = shared if shared in nxt else min(nxt, key=lambda n: (nxt[n]["left"], n))
            mind.__dict__["study_focus"] = focus
        elif self.rng.random() >= STUDY * (0.5 + curious) * 2:      # once begun, they come back to it more often
            return None
        pos = tuple(obs["self"]["pos"])
        places = [p for p, tile in mind.seen.items()
                  if (tile.get("building") or {}).get("type") in STUDY_PLACES]
        if places and nxt[focus]["left"] > 8:
            best = min(places, key=lambda p: (mind.grid.distance(pos, p), p))
            d = mind.grid.distance(pos, best)
            if 1 < d <= STUDY_WALK:
                return self._step_toward(obs, mind, best, f"going to study {focus.replace('_', ' ')}")
        return Action("study", {"idea": focus}, reason=f"working out {focus.replace('_', ' ')}")

    def _scribe(self, obs, mind):
        """Read a manual on the shelves that teaches me something; take the books I carry to a library; now and then
        write down how to make something I know (a manual), so it outlasts me."""
        me, bk, pos = obs["self"], obs["self"]["books"], tuple(obs["self"]["pos"])
        known = set(me["known_recipes"])
        tried = mind.__dict__.setdefault("read_tried", {})   # book -> how much I knew when I last read it
        for bid, b in sorted((bk.get("library") or {}).items()):
            if b.get("teaches") and b["teaches"] not in known and tried.get(bid) != len(known):
                tried[bid] = len(known)            # an idea's manual teaches nothing until I know what it builds on:
                return Action("read", {"book": bid}, reason=f"reading how to make a {b['teaches']}")   # retry on learning
        libs = [p for p, t in mind.seen.items() if (t.get("building") or {}).get("type") == "library"]
        if bk.get("carried") and libs:
            lib = min(libs, key=lambda p: (mind.grid.distance(pos, p), p))
            if mind.grid.distance(pos, lib) <= 1:
                return Action("shelve", {"book": sorted(bk["carried"])[0]}, reason="leaving my book in the library")
            if mind.grid.distance(pos, lib) <= 15:
                return self._step_toward(obs, mind, lib, "taking my book to the library")
        inv = me["inventory"]
        paper = any(inv.get(p, 0) >= 2 for p in ("reeds", "fiber"))
        ink = any(inv.get(i, 0) >= 1 for i in ("berries", "ochre", "charcoal"))
        written = mind.__dict__.setdefault("written", set())
        ideas = set((obs["self"].get("tech") or obs.get("tech") or {}).get("ideas", ()))   # T3: ideas outlast us in books
        todo = sorted(r for r in known if r not in written and (r in obs["catalog"]["recipes"] or r in ideas))
        if "tech" in obs and "writing" not in known:
            return None                                # T1: no writing yet (reading and shelving are above)
        if todo and not (paper and ink) and self.rng.random() < SCRIBE:      # gather what writing needs, close by
            want = [r for r in (("reeds", "fiber") if not paper else ()) + (("berries", "ochre") if not ink else ())]
            best = None
            for t in obs["visible_tiles"]:
                for r in want:
                    if t.get("resources", {}).get(r, 0) > 0:
                        d = mind.grid.distance(pos, tuple(t["pos"]))
                        if d <= 4 and (best is None or (d, r) < best[:2]):
                            best = (d, r, tuple(t["pos"]))
            if best and best[0] == 0:
                return self._make_room(obs, best[1]) or Action("gather", {"resource": best[1]}, reason=f"gathering {best[1]} to write with")
            if best:
                return self._step_toward(obs, mind, best[2], f"going for {best[1]} to write with")
        places = me.get("places") or {}
        seen = sum(1 for p in places.values() if p.get("seen"))
        if paper and ink and seen >= 4 and seen > mind.__dict__.get("mapped", 0) + 3 and self.rng.random() < SCRIBE * 2:
            mind.__dict__["mapped"] = seen                # a map of where I've been, for whoever reads it
            return Action("write", {"title": f"{me['name']}'s map", "kind": "map",
                                    "text": f"The places {me['name']} has seen, with the names they go by."},
                          reason="drawing a map of the places I've seen")
        if paper and ink and todo and self.rng.random() < SCRIBE * 3:
            recipes = obs["catalog"]["recipes"]          # ideas aren't in the catalog: they go first (they're what's lost)
            r = max(todo, key=lambda n: (n in ideas, sum(recipes[n].get("cost", {}).values()) if n in recipes else 0, n))
            written.add(r)
            return Action("write", {"title": f"How to make a {r.replace('_', ' ')}", "kind": "manual", "teaches": r,
                                    "text": f"{me['name']} set down how to make a {r.replace('_', ' ')}, for whoever comes after."},
                          reason=f"writing down how to make a {r}")
        return None

    def _go_see(self, obs, mind):
        """T6: a place I've seen from afar or been told of, and haven't been to: go and look."""
        me = obs["self"]
        if me["satiety"] < me["max_satiety"] * 0.7 or me["energy"] < 7:
            return None                                   # a trip is for when you're fed and rested
        pos = tuple(me["pos"])
        props = obs["catalog"].get("properties", {})
        warm = any(n and "warm" in props.get(k, ()) for k, n in me["inventory"].items())
        geared = me["inventory"].get("climbing_gear", 0) > 0          # climbers go further for a summit
        heard = [(lid, p) for lid, p in (me.get("places") or {}).items() if not p.get("visited")
                 and mind.grid.distance(pos, tuple(p["pos"])) <= (TRIP * 2 if geared and p["kind"] == "peak" else TRIP)
                 and (warm or p["kind"] not in ("peak", "glacier"))]   # the high cold needs something warm
        if not heard:
            return None
        lid, place = min(heard, key=lambda kv: (mind.grid.distance(pos, tuple(kv[1]["pos"])), kv[0]))
        return self._step_toward(obs, mind, tuple(place["pos"]), reason=f"going to see {place['name'] or 'the ' + place['kind']}")

    # ------------------------------------------------------------ K5: changing the land near home

    def _landwork(self, obs, mind):
        me = obs["self"]
        home = me.get("home")
        if home is None or "art" not in me or me["energy"] < 4 or self.rng.random() >= LANDWORK:
            return None
        g, pos, home = mind.grid, tuple(me["pos"]), tuple(home)
        if g.distance(pos, home) > 5:
            return None
        terr = lambda p: (mind.seen.get(p) or {}).get("terrain")                       # noqa: E731
        near_home = [p for p, t in mind.seen.items() if g.distance(p, home) <= 5]
        water = {"river", "lake", "ocean", "ford"}
        for d in g.dirs:
            n = g.step(pos, d)
            if (mind.seen.get(n) or {}).get("building_id"):
                continue
            t = terr(n)
            if t in ("forest", "old forest", "taiga") and g.distance(n, home) <= 2:
                return Action("shape_land", {"work": "clear", "dir": d}, reason="clearing ground by home")
            if t in ("grass", "scrub") and me["inventory"].get("wood", 0) >= 2 and g.distance(n, home) >= 3 \
                    and not any(terr(p) in ("forest", "old forest") for p in near_home):
                return Action("shape_land", {"work": "plant", "dir": d}, reason="planting a grove near home")
            if t in ("grass", "scrub") and any(terr(q) in water for q in g.neighbors(n)) \
                    and g.distance(n, home) < g.distance(pos, home) + 1 and not any(terr(p) in water for p in near_home):
                return Action("shape_land", {"work": "dig", "dir": d}, reason="digging a channel toward home")
        if terr(pos) in ("grass", "scrub") and me["inventory"].get("stone", 0) >= 2 and g.distance(pos, home) <= 2 \
                and self.rng.random() < 0.3:
            return Action("shape_land", {"work": "pave", "dir": g.dirs[0]}, reason="paving the way home")
        return None

    # ------------------------------------------------------------ K3: art

    VALUE_SAYINGS = {"kin": "Family is everything", "generosity": "What we share comes back to us",
                     "knowledge": "There is always more to learn", "survival": "The cold remembers the careless",
                     "freedom": "No one should be held", "tradition": "The old ways keep us",
                     "comfort": "A warm hearth is enough", "fairness": "Each should get their due"}

    def _art(self, obs, mind, scale: float = 1.0):
        me = obs["self"]
        art = me.get("art")
        if art is None or me["energy"] < 3:
            return None
        near = [p for p in obs["people_nearby"] if p["distance"] <= 2]
        songs = [aid for aid, w in art["works"].items() if w["kind"] in ("song", "story")]
        if songs and near and self.rng.random() < 0.15 * scale:
            return Action("perform", {"work": songs[self.rng.randrange(len(songs))]}, reason="singing for the others")
        values = getattr(mind, "values", None) or {}
        creative = any(w in " ".join(mind.traits).lower() for w in ("curious", "making things", "social")) \
            or values.get("knowledge", 0.5) >= 0.6
        if self.rng.random() >= (ART_CREATIVE if creative else ART_OTHERS) * scale:
            return None
        props, inv = obs["catalog"].get("properties", {}), me["inventory"]
        has = lambda qs: next((k for k in sorted(inv) if inv[k] and not k.startswith(("d:", "a:"))   # noqa: E731
                               and any(q in props.get(k, ()) for q in qs)), None)
        motif = art["motifs"][self.rng.randrange(len(art["motifs"]))]
        friends = sorted(mind.names.values())
        friend = friends[self.rng.randrange(len(friends))] if friends else "the band"
        top = max(sorted(values), key=lambda v: values[v]) if values else None
        params = {"motif": motif, "title": f"The {motif.capitalize()} of {friend}",
                  "about": f"a {motif} for {friend}", **({"belief": self.VALUE_SAYINGS[top]} if top in self.VALUE_SAYINGS else {})}
        here = mind.seen.get(tuple(me["pos"]), {})
        for kind, qs in (("painting", ("pigment",)), ("carving", ("hard", "sturdy")), ("jewellery", ("glassy", "metal"))):
            m = has(qs)
            if m and (kind == "jewellery" or not here.get("building_id")):
                return Action("art", {**params, "kind": kind, "materials": {m: 1}}, reason=f"making a {kind}")
        return Action("art", {**params, "kind": "song"}, reason="making up a song")

    # ------------------------------------------------------------ K4: monuments

    def _powers(self, obs, mind):
        """Which powers to burn: tin in the dark below, copper near danger, silver when hurt, iron for heavy work,
        ember up in the cold, moonstone when exploring. A power stays on for a while once lit (no flicker)."""
        me = obs["self"]
        ar = me.get("arcana")
        if not ar or not ar.get("talent"):
            return None
        talent, lit, res = set(ar["talent"]), set(ar["burning"]), ar["reserves"]
        lodes, inv = obs["catalog"].get("lodes", {}), me["inventory"]
        mine = {lodes.get(l, {}).get("item", l) for l in talent}
        seen = mind.__dict__.setdefault("lode_seen", {})   # where I last saw my lode
        for t in obs["visible_tiles"]:
            for r, n in t.get("resources", {}).items():
                if n > 0 and r in mine:
                    seen[r] = tuple(t["pos"])
        if me["energy"] >= 2:
            for l in sorted(talent):                      # take in a lode I carry, when my reserve runs low
                masters = ar.get("mastery", {}).get(l, 0) >= 2  # (a master keeps 2 back to bind into something)
                if inv.get(lodes.get(l, {}).get("item", l), 0) > (2 if masters else 0) and res.get(l, 0) <= 3:
                    return Action("attune", {"lode": l}, reason=f"taking the {l} in")
        pos = tuple(me["pos"])
        for r in ar.get("rituals", []):                   # a ritual under way calls everyone with a talent nearby
            if mind.__dict__.get("ritual_at") == (tuple(r["pos"]), r["kind"]) or me.get("underground"):
                continue
            d = mind.grid.distance(pos, tuple(r["pos"]))
            if d <= 1:
                mind.__dict__["ritual_at"] = (tuple(r["pos"]), r["kind"])
                return Action("ritual", {"kind": r["kind"]}, reason=f"joining the {r['kind']}")
            if d <= 30 and me["energy"] >= 3:
                step = self._step_toward(obs, mind, tuple(r["pos"]), f"going to the {r['kind']}")
                if step is not None:
                    return step
        want = set()
        if me.get("underground") and me.get("light") == "dark":
            want.add("tin")
        if any(a.get("danger") and a["distance"] <= 3 for a in obs.get("animals_nearby", [])):
            want.add("copper")
            mind.__dict__["last_danger"] = obs["turn"]
        if me["health"] <= me["max_health"] - 2:
            want.add("silver")
        if getattr(mind, "current_task", None) == "building" or sum(me["inventory"].values()) >= me["inventory_cap"] - 1:
            want.add("iron")
        if (me.get("altitude_m") or 0) >= 1800:
            want.add("ember")
        if getattr(mind, "current_task", None) in ("exploring", "curiosity"):
            want.add("moonstone")
        since = mind.__dict__.get("power_changed", -100)
        for l in sorted(want & talent - lit):
            if res.get(l, 0) > 0:
                mind.__dict__["power_changed"] = obs["turn"]
                return Action("burn", {"lode": l, "on": True}, reason=f"burning {l}")
        if obs["turn"] - since >= 8:
            for l in sorted(lit - want):
                mind.__dict__["power_changed"] = obs["turn"]
                return Action("burn", {"lode": l, "on": False}, reason=f"letting the {l} rest")
        return None

    def _arcana(self, obs, mind):
        """With a talent and a quiet hour: attune what you carry, look for your lode, join or start a ritual at a
        place of power, and, as a master, bind a lode into something you made."""
        me, ar, pos = obs["self"], obs["self"]["arcana"], tuple(obs["self"]["pos"])
        lodes, inv = obs["catalog"].get("lodes", {}), me["inventory"]
        for r in ar.get("rituals", []):                   # others are waiting at a place of power
            if mind.grid.distance(pos, tuple(r["pos"])) <= 1:
                if mind.__dict__.get("ritual_at") != (tuple(r["pos"]), r["kind"]):
                    mind.__dict__["ritual_at"] = (tuple(r["pos"]), r["kind"])
                    return Action("ritual", {"kind": r["kind"]}, reason=f"joining the {r['kind']}")
            elif mind.grid.distance(pos, tuple(r["pos"])) <= 30:
                return self._step_toward(obs, mind, tuple(r["pos"]), f"going to the {r['kind']}")
        mastered = [l for l, m in ar.get("mastery", {}).items() if m >= 1]
        node = ar["nodes"][0] if ar.get("nodes") else None
        if node and mastered and node["dist"] <= 12 and self.rng.random() < 0.03:
            if node["dist"] <= 1:
                kind = "ward" if mind.__dict__.get("last_danger", -999) > obs["turn"] - 200 else "bless"
                mind.__dict__["ritual_at"] = (tuple(node["pos"]), kind)
                return Action("ritual", {"kind": kind}, reason=f"beginning a {kind} at the {node['kind']}")
            return self._step_toward(obs, mind, tuple(node["pos"]), f"going to the {node['kind']}")
        masters = [l for l, m in ar.get("mastery", {}).items() if m >= 2]
        made = sorted(k for k, n in inv.items() if n and k.startswith("d:"))
        if masters and made and node and node["dist"] <= 25:
            l = masters[0]
            if inv.get(lodes.get(l, {}).get("item", l), 0) >= 2:
                if node["dist"] <= 1:
                    return Action("enchant", {"item": made[0], "lode": l}, reason=f"binding {l} into what I made")
                return self._step_toward(obs, mind, tuple(node["pos"]), f"taking what I made to the {node['kind']}")
        if self.rng.random() < 0.25:                      # look for my lode where I can see it
            want = {lodes.get(l, {}).get("item", l) for l in ar["talent"] if ar["reserves"].get(l, 0) <= 3}
            best = None
            for t in obs["visible_tiles"]:
                hit = sorted(r for r, n in t.get("resources", {}).items() if n > 0 and r in want)
                if hit:
                    d = mind.grid.distance(pos, tuple(t["pos"]))
                    if best is None or d < best[0]:
                        best = (d, tuple(t["pos"]), hit[0])
            if best and best[0] == 0:
                return self._make_room(obs, best[2]) or Action("gather", {"resource": best[2]}, reason=f"mining {best[2]}")
            if best and best[0] <= 8:
                return self._step_toward(obs, mind, best[1], f"going for the {best[2]}")
            for item, at in sorted(mind.__dict__.get("lode_seen", {}).items()):   # back to where I saw it
                if item in want and mind.grid.distance(pos, at) <= 40:
                    return self._step_toward(obs, mind, at, f"going back for the {item}")
        return None

    def _monument(self, obs, mind):
        me = obs["self"]
        if "sites" not in me or me["energy"] < 3:
            return None
        pos = tuple(me["pos"])
        if me["sites"]:
            s = me["sites"][0]
            site = tuple(s["pos"])
            if mind.grid.distance(pos, site) > MONUMENT_RANGE or self.rng.random() > MONUMENT_WORK:
                return None
            needs = s["needs"]
            inv = me["inventory"]
            bring = {k: min(v, inv[k]) for k, v in needs.items() if k != "labour" and inv.get(k)}
            if mind.grid.distance(pos, site) <= 2 and (bring or needs.get("labour")):
                return Action("contribute", {"site": s["site"], "items": bring}, reason=f"working on the {s['blueprint']}")
            lacking = [k for k in needs if k != "labour" and k in obs["catalog"]["resources"] and not inv.get(k)]
            space = me["inventory_cap"] - sum(inv.values())
            if lacking and space <= 2 and not bring:          # full hands: put down what the site doesn't need
                spare = [(n, k) for k, n in inv.items() if n > 1 and k not in needs and not k.startswith("d:")]
                if spare:
                    n, k = max(spare)
                    return Action("drop", {"items": {k: n // 2}}, reason=f"making room to carry for the {s['blueprint']}")
            if lacking and space > 2 and not bring:
                sources = {k: self._resource_tiles(mind, k) for k in lacking}
                sources = {k: t for k, t in sources.items() if t}
                if sources:
                    return self._get_resource(obs, mind, sources, f"gathering for the {s['blueprint']}")
                return self._explore(obs, mind, reason=f"looking for {lacking[0]} for the {s['blueprint']}")
            return self._step_toward(obs, mind, site, reason=f"going to the {s['blueprint']}")
        if self.rng.random() > MONUMENT_FOUND:
            return None
        built = {(t.get("building") or {}).get("type") for t in mind.seen.values()}
        here = mind.seen.get(pos, {})
        if here.get("terrain") not in BUILDABLE_GROUND or here.get("building_id"):
            return None
        home = me.get("home")
        if home and mind.grid.distance(pos, tuple(home)) > 6:
            return None
        coast = any((mind.seen.get(q) or {}).get("terrain") in ("ocean", "open sea")
                    for q in mind.grid.within(pos, 1, obs["world"]["width"], obs["world"]["height"]))
        node = ((me.get("arcana") or {}).get("nodes") or [None])[0]
        for bp in ("statue", "stone_circle", "tower", "great_hall", "town_wall", "castle", "mage_tower", "lighthouse",
                   "citadel"):
            info = me.get("blueprints", {}).get(bp) or obs["catalog"].get("blueprints", {}).get(bp)
            info = info or (me.get("blueprints") or {}).get(bp)
            if not info or not info["open"] or bp in built:
                continue
            if (bp == "lighthouse" and not coast) or (bp == "mage_tower" and not (node and node["dist"] <= 3)):
                continue
            friends = sorted(mind.names.values())
            params = {"blueprint": bp, "dedication": f"{friends[0]} and all who came before" if friends else "those who came before",
                      "inscription": f"{me['name']} began this, and we finished it together"}
            if "materials" in info:
                params["material"] = "stone"
            return Action("found", params, reason=f"founding a {bp.replace('_', ' ')}")
        return None

    # ------------------------------------------------------------ K2: tinkering

    def _tinker(self, obs, mind, scale: float = 1.0):
        """Idle hands make things: pick something wanted, find materials with the right qualities, try it."""
        me = obs["self"]
        traits = obs["catalog"].get("traits")
        if traits is None or "designs" not in me or me["energy"] < 3:
            return None
        values = getattr(mind, "values", None) or {}
        creative = any(w in " ".join(mind.traits).lower() for w in ("curious", "making things", "ambitious")) \
            or values.get("knowledge", 0.5) >= 0.6
        if self.rng.random() >= (TINKER_CREATIVE if creative else TINKER_OTHERS) * scale:
            return None
        want = self._want(obs, mind, traits)
        props = obs["catalog"].get("properties", {})
        inv = {k: n for k, n in me["inventory"].items() if n and not k.startswith("d:")}
        known = me.get("designs") or {}
        for did, d in sorted(known.items()):              # a design I know and don't carry: make one
            if not me["inventory"].get(did) and all(inv.get(k, 0) >= v for k, v in d["materials"].items()):
                return Action("make", {"design": did}, reason=f"making a {d['name']}")
        mine = sorted(did for did, d in known.items() if d["by"] == me["id"])
        if mine and self.rng.random() < 0.3:              # rework one of my own with more of its main material, if at hand
            did = mine[self.rng.randrange(len(mine))]
            d = known[did]
            main = max(d["materials"], key=lambda k: (d["materials"][k], k))
            better = {**d["materials"], main: d["materials"][main] + 2}
            if sum(better.values()) <= 8:
                if all(inv.get(k, 0) >= v for k, v in better.items()):
                    name = d["name"] if d["name"].endswith(" II") else d["name"] + " II"
                    return Action("design", {"materials": better, "form": d["form"], "base": did, "name": name},
                                  reason=f"improving my {d['name']}")

        mats = {}
        for group in traits[want]["qualities"]:
            have = sorted((k for k in inv if any(q in props.get(k, ()) for q in group) and k not in mats),
                          key=lambda k: (-inv[k], k))
            if have:
                mats[have[0]] = min(3, inv[have[0]])
                continue
            # missing a quality: go and get something that has it
            res = sorted(r for r in obs["catalog"]["resources"] if any(q in props.get(r, ()) for q in group))
            sources = {r: self._resource_tiles(mind, r) for r in res}
            sources = {r: t for r, t in sources.items() if t}
            if sources and me["inventory_cap"] - sum(me["inventory"].values()) > 0:
                return self._get_resource(obs, mind, sources, f"looking for something {'/'.join(group)} to make with")
            return None
        from civsim.mind import naming
        form = traits[want]["forms"][0]
        name = naming.thing_name(me.get("band", 0), want, form, obs["turn"])
        return Action("tinker", {"materials": mats, "want": want, "form": form, "name": name},
                      reason=f"making something that {want.replace('_', ' ')}")

    def _want(self, obs, mind, traits):
        """What would help: tools for the work they do, a way across water, warmth, light; else something lovely."""
        me = obs["self"]
        have = {t for d in (me.get("designs") or {}).values() for t in d["traits"]}
        handled = getattr(mind, "handled", set())
        wants = []
        if "wood" in handled and "cuts" not in have:
            wants.append("cuts")
        if handled & {"stone", "flint", "clay"} and "digs" not in have:
            wants.append("digs")
        if any(t.get("terrain") in ("river", "lake") for t in mind.seen.values()) and "floats" not in have:
            wants.append("floats")
        if (me.get("altitude_m") or 0) > 1200 and "warms" not in have:
            wants.append("warms")
        if any(t.get("cave_mouth") for t in mind.seen.values()) and "lights" not in have:
            wants.append("lights")
        if not wants:
            wants = sorted(t for t in ("decorates", "makes_music", "carries", "catches", "protects") if t not in have) \
                or sorted(traits)
        return wants[self.rng.randrange(len(wants))]

    # ------------------------------------------------------------ T7: caves

    def _mouths(self, mind, obs=None) -> list:
        """Cave mouths I know: seen up close, or seen from afar or heard of as a landmark."""
        known = {p for p, t in mind.seen.items() if t.get("cave_mouth")}
        if obs is not None:
            known |= {tuple(p["pos"]) for p in (obs["self"].get("places") or {}).values() if p["kind"] == "cave mouth"}
        return sorted(known)

    def _to_mouth(self, obs, mind, within: int, reason: str):
        pos = tuple(obs["self"]["pos"])
        near = [m for m in self._mouths(mind, obs) if mind.grid.distance(pos, m) <= within]
        if not near:
            return None
        m = min(near, key=lambda q: (mind.grid.distance(pos, q), q))
        if m == pos:
            return Action("descend", reason=reason)
        return self._step_toward(obs, mind, m, reason=reason)

    def _cave_shelter(self, obs, mind):
        me = obs["self"]
        if not obs["world"].get("cold_night") or me.get("shelter") or me["energy"] <= 2:
            return None
        return self._to_mouth(obs, mind, CAVE_SHELTER, "sheltering in the cave from the cold")

    def _go_below(self, obs, mind):
        me = obs["self"]
        if me["satiety"] < me["max_satiety"] * 0.6 or me["energy"] < 6 or not self._mouths(mind, obs):
            return None
        if obs["turn"] - mind.__dict__.get("last_cave_trip", -10 ** 9) < CAVE_TRIP_EVERY:
            return None
        recipes = obs["catalog"]["recipes"]
        if "torch" in recipes and not me["inventory"].get("torch"):
            cost = recipes["torch"]["cost"]
            if all(me["inventory"].get(k, 0) >= v for k, v in cost.items()):
                return Action("craft", {"item": "torch"}, reason="making torches for the cave")
        act = self._to_mouth(obs, mind, CAVE_TRIP, "going down to see the cave")
        if act is not None and act.type == "descend":
            mind.__dict__["last_cave_trip"] = obs["turn"]
        return act

    def _below(self, obs, mind):
        """Underground: mine what's here, paint now and then, look around by torchlight, and always find the
        way out in time (hunger, tiredness, or CAVE_STAY turns)."""
        me, pos = obs["self"], tuple(obs["self"]["pos"])
        cave = mind.__dict__.setdefault("cave_seen", {})
        since = mind.__dict__.setdefault("below_since", obs["turn"])
        leave = (me["satiety"] < me["max_satiety"] * 0.45 or me["energy"] <= 3 or obs["turn"] - since > CAVE_STAY
                 or (me.get("light") == "dark" and obs["turn"] - since > CAVE_STAY // 3))
        here = cave.get(pos, {})
        if leave:
            if here.get("cave_mouth"):
                mind.__dict__.pop("below_since", None)
                return Action("ascend", reason="coming back up")
            step = self._cave_path(mind, pos, lambda p: cave.get(p, {}).get("cave_mouth"))
            return step or Action("rest", reason="lost in the dark, resting")
        if me["energy"] <= 4:
            return Action("rest", reason="resting in the cave")
        space = me["inventory_cap"] - sum(me["inventory"].values())
        for res in ("crystal", "tin", "ochre", "fish"):
            if here.get("resources", {}).get(res) and space > 0 and me["inventory"].get(res, 0) < 4:
                return Action("gather", {"resource": res}, reason=f"taking {res} from the cave")
        if me["inventory"].get("ochre") and not here.get("painting") and self.rng.random() < 0.08:
            return Action("paint", {"message": f"{me['name']} was here"}, reason="painting the cave wall")
        visited = mind.__dict__.setdefault("cave_visited", set())
        visited.add(pos)
        step = self._cave_path(mind, pos, lambda p: p not in visited)
        return step or self._cave_path(mind, pos, lambda p: cave.get(p, {}).get("cave_mouth")) or Action("rest")

    def _cave_path(self, mind, start, goal):
        """The first step of the shortest known way through the cave to a cell where goal(cell) holds."""
        cave = mind.__dict__.get("cave_seen", {})
        g = mind.grid
        frontier, came = [start], {start: None}
        while frontier:
            nxt = []
            for p in frontier:
                if p != start and goal(p):
                    while came[p] != start:
                        p = came[p]
                    d = next(d for d in g.dirs if g.step(start, d) == p)
                    return Action("move", {"dir": d}, reason="finding the way in the cave")
                for d in g.dirs:
                    q = g.step(p, d)
                    if q in cave and q not in came:
                        came[q] = p
                        nxt.append(q)
            frontier = nxt
        return None

    def _curiosity(self, obs, mind):
        """Pick up a little of anything never handled before (that's how odd materials end up in
        experiments), then explore."""
        me = obs["self"]
        here = next((t for t in obs["visible_tiles"] if tuple(t["pos"]) == tuple(me["pos"])), {})
        food = obs["catalog"]["food"]
        novel = [r for r, n in sorted(here.get("resources", {}).items()) if n > 0 and r not in getattr(mind, "handled", set())
                 and r not in food and me["inventory"].get(r, 0) < 2 and r in obs["catalog"].get("properties", {})]
        if novel and sum(me["inventory"].values()) < me["inventory_cap"] - 2 and me["energy"] > 2:
            return Action("gather", {"resource": novel[0]}, reason=f"curious about the {novel[0]}")
        return self._go_see(obs, mind) or self._go_below(obs, mind) or self._explore(obs, mind, reason="curious")

    def _social(self, obs, mind, other=None):
        me = obs["self"]
        people = [other] if other else sorted(obs["people_nearby"],
                        key=lambda p: (p["id"] not in mind.children, p["distance"], p["id"]))   # own children first
        if not people:
            # Go to where we last saw someone, if it wasn't too long ago.
            pos = tuple(me["pos"])
            recent = [(pid, p, t) for pid, (p, t) in mind.people_seen.items()
                      if obs["turn"] - t <= MEMORY_OF_PEOPLE and p != pos]
            if not recent:
                return None
            pid, target, _ = min(recent, key=lambda r: (-r[2], mind.grid.path_distance(pos, r[1]), r[0]))
            return self._step_toward(obs, mind, target, reason=f"looking for {pid}")
        other = people[0]
        if other["distance"] <= 1:
            # Teach something new; else share where a useful resource is; else just chat.
            told = mind.taught.setdefault(other["id"], set())
            new = [r for r in me["known_recipes"] if r not in told] + sorted(d for d in (me.get("designs") or {})
                                                                             if d not in told)   # K1: designs too
            if new:                                    # marked as taught when the talk actually happens
                return Action("talk", {"to": other["id"], "topic": new[0],
                                       "message": f"Let me show you how to make a {new[0]}."}, reason="sharing know-how")
            tip = self._location_to_share(obs, mind, other["id"])
            if tip:
                res, pos = tip
                return Action("talk", {"to": other["id"], "share": {"resource": res, "pos": list(pos)},
                                       "message": f"There's {res} over at {list(pos)}."}, reason="sharing what I know")
            if "society" in me and mind.values and (obs["turn"] // obs["world"].get("day_length", 10) + sum(map(ord, me["id"]))) % 3 == 0:
                                                         # P6: some days a chat carries what I hold most important
                top = max(sorted(mind.values), key=lambda v: mind.values[v])
                return Action("talk", {"to": other["id"], "message": "Good to see you.", "value": top}, reason="wants company")
            return Action("talk", {"to": other["id"], "message": "Good to see you."}, reason="wants company")
        if "bargain" in " ".join(mind.traits).lower():
            deal = self._trade_any(obs, mind)
            if deal:
                return deal
        return self._step_toward(obs, mind, tuple(other["pos"]), reason=f"going to see {other['name']}")

    SHARE_PRIORITY = ("stone", "fish", "wood", "berries")

    def _location_to_share(self, obs, mind, pid: str):
        pos = tuple(obs["self"]["pos"])
        for res in self.SHARE_PRIORITY:
            if (pid, res) in mind.shared:
                continue
            tiles = [p for p, t in mind.seen.items()
                     if t.get("resources", {}).get(res, 0) > 0 and not t.get("hearsay")]
            if tiles:
                return res, min(tiles, key=lambda p: (mind.grid.path_distance(pos, p), p))
        return None

    def _answer_proposal(self, obs, mind):
        """Someone I trust has asked me to start a family, and I want one too: say yes."""
        me = obs["self"]
        if not me.get("fertile") or mind.drives.values["kin"] < KIN_CONSENT:
            return None
        for p in obs["people_nearby"]:
            if (p["id"] in me.get("proposals", []) and p["distance"] <= 1 and p.get("fertile") and not p.get("kin")
                    and mind.relations.get(p["id"]).trust >= FAMILY_TRUST):
                return Action("start_family", {"with": p["id"]}, reason="agreeing to start a family")
        return None

    def _kin(self, obs, mind):
        """Start a family with someone trusted: agree if asked, else go to a hut and ask."""
        me = obs["self"]
        if not me.get("ready"):
            return None
        if not me.get("fertile"):                      # not fed enough yet: eat up first
            food = self._food(obs, mind)
            edible = sorted((f for f in me["inventory"] if f in food), key=lambda f: -food[f])
            return Action("eat", {"item": edible[0]}, reason="eating well before starting a family") \
                if edible else self._hunger(obs, mind)
        now = obs["turn"]
        trusted = [p for p in obs["people_nearby"] if p.get("fertile") and not p.get("kin")
                   and p["id"] not in me.get("parents", []) and p["id"] not in mind.children
                   and mind.relations.get(p["id"]).trust >= FAMILY_TRUST]
        if not me.get("near_hut"):
            hut = self._building_near(obs, mind, "hut", 12)
            return self._step_toward(obs, mind, hut, reason="heading to a hut to start a family") if hut else None
        asked = [p for p in trusted if p["id"] in me.get("proposals", []) and p["distance"] <= 1]
        if asked:
            return Action("start_family", {"with": asked[0]["id"]}, reason="agreeing to start a family")
        if not trusted:
            if "society" in me:                        # court: get to know someone I could start a family with,
                court = [p for p in obs["people_nearby"]   # not whoever is nearest (often my own children)
                         if p.get("fertile") and not p.get("kin") and p["id"] not in me.get("parents", [])
                         and p["id"] not in mind.children]
                if court:
                    other = max(court, key=lambda p: (mind.relations.get(p["id"]).trust, -p["distance"], p["id"]))
                    return self._social(obs, mind, other)
            return self._social(obs, mind)             # get to know people first
        best = max(trusted, key=lambda p: (mind.relations.get(p["id"]).trust, -p["distance"], p["id"]))
        if best["distance"] > 1:
            return self._step_toward(obs, mind, tuple(best["pos"]), reason=f"going to {best['name']}")
        if mind.last_proposal[0] == best["id"] and now - mind.last_proposal[1] < 12:
            return None                                # asked recently; give them time
        mind.last_proposal = (best["id"], now)
        return Action("start_family", {"with": best["id"]}, reason="hoping to start a family")

    def _invent(self, obs, mind):
        """Experiment: combine carried materials (up to 6 things), favouring qualities earlier attempts
        lacked and never repeating a failed combination. If a hint names a quality nothing carried
        has, go and gather a material that has it first."""
        props = obs["catalog"].get("properties", {})
        inv = {k: v for k, v in obs["self"]["inventory"].items() if k in props and v > 0}
        if obs["self"]["energy"] < 3:
            return None
        hints = getattr(mind, "invention_hints", [])
        missing = [h for h in hints if not any(h in props[k] for k in inv)]
        if missing:
            sources = {r: None for r, ps in props.items() if missing[0] in ps and r in obs["catalog"]["resources"]}
            fetch = self._get_resource(obs, mind, sources, f"looking for something {missing[0]}") if sources else None
            if fetch:
                return fetch
        if not inv:
            return None
        kinds = sorted(inv, key=lambda k: (-sum(h in props[k] for h in hints), -len(props[k]), self.rng.random()))
        tried = getattr(mind, "tried_inventions", set())

        def amounts(combo):
            out, room = {}, 6
            for k in combo:
                n = min(inv[k], 3, room - (len(combo) - len(out) - 1))
                if n <= 0:
                    return None
                out[k] = n
                room -= n
            return out

        candidates = [tuple(sorted(kinds[:n])) for n in (3, 2, 1) if len(kinds) >= n]
        pool = sorted(inv)
        candidates += [tuple(sorted(self.rng.sample(pool, min(len(pool), self.rng.choice((1, 2, 3))))))
                       for _ in range(6)]
        for combo in candidates:
            mats = amounts(combo)
            key = tuple(sorted(combo))
            if mats and (key not in tried or sum(mats.values()) > 4 and self.rng.random() < 0.2):
                return Action("invent", {"materials": mats}, reason="trying something new")
        return None

    def _ambition(self, obs, mind):
        goal = self._pick_goal(obs, mind)
        if goal is None or (mind.drives.values["ambition"] > 0.8 and self.rng.random() < 0.05):
            # Experimenting is occasional: most of the time a person with nothing left to make lets
            # other wishes (company, family, exploring) lead.
            return self._invent(obs, mind) if self.rng.random() < INVENT_CHANCE else None
        name, recipe, missing = goal
        me = obs["self"]
        material = self._preferred_material(mind, recipe)
        if material:                       # seen this kind of building burn: gather for a safer one
            cost = self._cost_with(recipe, material)
            missing = sorted(k for k, v in cost.items() if me["inventory"].get(k, 0) < v)
        if not missing and recipe.get("station"):      # M31: it's made at a station; is there one?
            need = self._station_step(obs, mind, recipe["station"])
            if isinstance(need, Action):
                return need
            if need:
                missing = [need]
        if not missing:
            if recipe["kind"] == "item":
                return Action("craft", {"item": name}, reason=f"making a {name}")
            if "home" in me or name in SITED:                 # B1-B3 (geo worlds): where it goes
                return self._build_sited(obs, mind, name, material)
            here = mind.seen.get(tuple(me["pos"]), {})
            if here.get("terrain") == "grass" and not here.get("building_id"):
                material = material or self._material_for(obs, mind, name, recipe)
                params = {"type": name, **({"material": material} if material else {})}
                return Action("build", params, reason=f"building a {name}"
                              + (f" from {material}" if material else ""))
            spot = self._nearest(mind, tuple(me["pos"]),
                                 lambda t: t.get("terrain") == "grass" and not t.get("building_id"))
            return self._step_toward(obs, mind, spot, reason=f"finding a spot for a {name}") if spot else None

        if me["inventory_cap"] - sum(me["inventory"].values()) <= 0:
            return None
        trade = self._trade_for(obs, mind, missing)
        if trade:
            return trade
        sources = {r: self._resource_tiles(mind, r) for r in missing}
        sources = {r: tiles for r, tiles in sources.items() if tiles}
        if not sources:
            return self._explore(obs, mind, reason=f"looking for {', '.join(missing)}")
        return self._get_resource(obs, mind, sources, f"collecting for a {name}")

    def _build_sited(self, obs, mind, name, material):
        """B1-B3: bridges onto a river with land across, docks on a shore, shrines by standing stones, and
        everything else near the band's other buildings, so camps grow into villages."""
        me, pos = obs["self"], tuple(obs["self"]["pos"])
        g = mind.grid
        terr = lambda p: (mind.seen.get(p) or {}).get("terrain")              # noqa: E731
        if name == "bridge":
            def crossing(p):                             # water ahead (up to 3 tiles: a great bridge over a lake), land beyond
                for d in g.dirs:
                    n = g.step(p, d)
                    if terr(n) not in ("river", "ford", "lake") or (mind.seen.get(n) or {}).get("building_id"):
                        continue
                    q = n
                    for _ in range(3):
                        q = g.step(q, d)
                        t = mind.seen.get(q) or {}
                        if t.get("terrain") in ("river", "ford", "lake"):
                            continue                         # more water: keep looking for the far bank
                        if t.get("walkable"):
                            return d
                        break
                return None
            d = crossing(pos)
            if d:
                return Action("build", {"type": "bridge", "dir": d}, reason="bridging the river")
            spot = self._nearest(mind, pos, lambda t: t.get("walkable", True) and t.get("terrain") not in (None, "river")
                                 and crossing(tuple(t["pos"])) is not None)
            return self._step_toward(obs, mind, spot, reason="looking for a place to bridge the river") if spot else None
        near = SITED.get(name)
        home = tuple(me["home"]) if "home" in me else None

        def ok(t):
            p = tuple(t["pos"])
            if t.get("terrain") not in BUILDABLE_GROUND or t.get("building_id"):
                return False
            if near and not any(terr(q) in near for q in g.within(p, 1 if name in SITED_CLOSE else 2,
                                                                     obs["world"]["width"], obs["world"]["height"])):
                return False
            return home is None or g.distance(p, home) <= 8 or near is not None
        here = mind.seen.get(pos)
        if here and ok(here) and (home is None or near or g.distance(pos, home) <= 3):
            params = {"type": name, **({"material": material} if material else {})}
            return Action("build", params, reason=f"building a {name}" + (" near home" if home else ""))
        cands = [p for p, t in mind.seen.items() if ok(t) and p not in mind.blocked]
        if not cands:
            return None
        anchor = home if home is not None and not near else pos
        spot = min(cands, key=lambda p: (g.distance(p, anchor), g.distance(p, pos), p))
        return self._step_toward(obs, mind, spot, reason=f"finding a spot for a {name}")

    # ------------------------------------------------------------ trading

    def _respond(self, offer, obs, mind) -> Action:
        """Accept when what I get is worth at least what I give, judged by my needs (trust softens it)."""
        inv = obs["self"]["inventory"]
        has = all(inv.get(k, 0) >= v for k, v in offer["want"].items())
        gain = bundle_value(offer["give"], obs, mind, +1)
        cost = bundle_value(offer["want"], obs, mind, -1)
        trust = mind.relations.get(offer["from"]).trust
        now = obs["turn"]
        reverses = any(mind.relations.recently_traded(k, "got", now) for k in offer["want"]) or \
            any(mind.relations.recently_traded(k, "gave", now) for k in offer["give"])
        accept = has and not reverses and gain >= cost * (ACCEPT_MARGIN - TRUST_GENEROSITY * trust)
        return Action("respond_trade", {"offer_id": offer["id"], "accept": accept},
                      reason=f"worth it ({gain:.1f} for {cost:.1f})" if accept else f"not worth it ({gain:.1f} for {cost:.1f})")

    def _trade_for(self, obs, mind, wants, recipe=None):
        """Offer my cheapest spare goods to someone nearby who is visibly carrying what I want."""
        if obs["my_open_offers"]:
            return None
        inv = obs["self"]["inventory"]
        resources = set(obs["catalog"]["resources"])
        now = obs["turn"]
        for want in sorted(wants):
            if mind.relations.recently_traded(want, "gave", now):
                continue                        # don't buy back what I just sold
            partners = [p for p in obs["people_nearby"]
                        if p["distance"] <= 2 and p.get("carrying", {}).get(want, 0) > 0
                        and obs["turn"] - mind.relations.get(p["id"]).last_declined > DECLINE_COOLDOWN]
            if not partners:
                continue
            spares = sorted((value_of(k, obs, mind, -1), k) for k, v in inv.items()
                            if v > 0 and k in resources and k != want
                            and not mind.relations.recently_traded(k, "got", now))
            if not spares:
                return None
            unit, give = spares[0]
            want_value = value_of(want, obs, mind, +1)
            if unit > want_value:
                return None                     # nothing I'd rather part with
            # Sweeten the deal with more of a cheap surplus when I really need the thing.
            spare_units = inv[give] - (1 if unit >= 1.0 else 0)
            qty = max(1, min(spare_units, 3, round(want_value / max(unit, 0.4) / 2)))
            partner = max(partners, key=lambda p: (mind.relations.get(p["id"]).trust, -p["distance"], p["id"]))
            return Action("offer_trade", {"to": partner["id"], "give": {give: qty}, "want": {want: 1}},
                          reason=f"need {want}")
        return None

    def _trade_any(self, obs, mind):
        goal = self._pick_goal(obs, mind)
        wants = dict(goal[2]) if goal and goal[2] else {}
        if mind.drives.values["hunger"] > 0.4:
            wants.update({f: 1 for f in obs["catalog"]["food"]})
        return self._trade_for(obs, mind, wants) if wants else None

    # ------------------------------------------------------------ goals

    def _pick_goal(self, obs, mind):
        return mind.goal(obs)

    # ------------------------------------------------------------ movement

    @staticmethod
    def _food(obs, mind) -> dict[str, int]:
        """Food this person is willing to eat: everything edible except what has made them sick."""
        bad = getattr(mind, "bad_foods", set())
        return {f: n for f, n in obs["catalog"]["food"].items() if f not in bad}

    def _food_sources(self, obs, mind=None) -> dict[str, list[Pos]]:
        inv = obs["self"]["inventory"]
        out = {}
        for food in (self._food(obs, mind) if mind is not None else obs["catalog"]["food"]):
            if food == "fish" and inv.get("fishing_rod", 0) == 0:
                continue
            out[food] = None   # resolved lazily against the remembered map
        return out

    def _resource_tiles(self, mind, resource: str) -> list[Pos]:
        spare = (mind.__dict__.get("spare") or {}).get(resource, ())
        return [p for p, t in mind.seen.items() if t.get("resources", {}).get(resource, 0) > 0 and p not in spare]

    def _get_resource(self, obs, mind, sources: dict, reason: str):
        me = obs["self"]
        pos = tuple(me["pos"])
        best = None
        spare = mind.__dict__.get("spare") or {}
        for res in sorted(sources):
            tiles = sources[res] if sources[res] is not None else self._resource_tiles(mind, res)
            if res in spare:                               # B2: a commons whose limit I've reached today
                tiles = [t for t in tiles if t not in spare[res]]
            for t in tiles:
                adjacent = res == "fish"
                d = mind.grid.path_distance(pos, t) - (1 if adjacent else 0)
                if best is None or (d, t) < (best[0], best[2]):
                    best = (d, res, t)
        if best is None:
            return None
        d, res, tile = best
        if d <= 0:
            return self._make_room(obs, res) or Action("gather", {"resource": res}, reason=reason)
        return self._step_toward(obs, mind, tile, reason=reason)

    @staticmethod
    def _make_room(obs, res: str):
        """Hands full at the food: put down half the biggest pile of raw material that isn't food, rather than
        trying to gather into a full pack until starving (seen live: Lelu died holding 10 fiber and 8 wood)."""
        me, food = obs["self"], obs["catalog"]["food"]
        inv = me["inventory"]
        if res not in food or sum(inv.values()) < me["inventory_cap"]:
            return None
        junk = [(n, k) for k, n in inv.items() if n > 0 and k in obs["catalog"]["resources"] and k not in food]
        if not junk:
            return None
        n, k = max(junk)
        return Action("drop", {"items": {k: max(1, n // 2)}}, reason="making room for food")

    def _nearest(self, mind, pos: Pos, pred) -> Pos | None:
        cands = [p for p, t in mind.seen.items() if p not in mind.blocked and pred(t)]
        return min(cands, key=lambda p: (mind.grid.path_distance(pos, p), p)) if cands else None

    def _open(self, mind, pos: Pos, d: str) -> bool:
        """Can we step from pos in direction d: walkable ground, and no wall on that edge (build grid)."""
        return self._walkable(mind, mind.grid.step(pos, d)) and (pos, d) not in getattr(mind, "walls", ())

    def _walkable(self, mind, p: Pos) -> bool:
        t = mind.seen.get(p)
        crossing = t is not None and t.get("terrain") in getattr(mind, "can_cross", ())
        if p in mind.blocked and not crossing:
            return False
        return t is not None and (t.get("walkable", True) or crossing)

    def _step_toward(self, obs, mind, target: Pos, reason: str):
        pos = tuple(obs["self"]["pos"])
        if "routine" in obs["self"] and mind.grid.path_distance(pos, target) > 2:
            return Action("travel", {"to": list(target)}, reason=reason)   # M1: one decision for the walk
        options = []
        for d in mind.grid.dirs:
            nxt = mind.grid.step(pos, d)
            if self._open(mind, pos, d):
                options.append((mind.grid.path_distance(nxt, target), self.rng.random(), d))
        if not options:
            return None
        options.sort()
        return Action("move", {"dir": options[0][2]}, reason=reason)

    def _explore(self, obs, mind, reason: str = "exploring"):
        """Head toward the frontier: walkable tiles next to places we've never seen."""
        pos = tuple(obs["self"]["pos"])
        w, h = obs["world"]["width"], obs["world"]["height"]
        options = []
        for d in mind.grid.dirs:
            nxt = mind.grid.step(pos, d)
            if not self._open(mind, pos, d):
                continue
            unseen = sum(1 for p in mind.grid.within(nxt, 3, w, h) if p not in mind.seen)
            unvisited = 0 if nxt in mind.visited else 1
            options.append((-(unseen + 2 * unvisited), self.rng.random(), d))
        if not options:
            return None
        options.sort()
        return Action("move", {"dir": options[0][2]}, reason=reason)
