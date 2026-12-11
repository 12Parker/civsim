"""Render an observation + the mind's inner state as a compact, readable situation report.

Kept short on purpose (~300-600 tokens): the free tier allows 50K tokens/minute.
"""
from __future__ import annotations

from civsim.protocol.geometry import grid_of

FEELING_WORDS = {"hunger": "hunger", "rest": "tiredness", "safety": "feeling unwell",
                 "curiosity": "curiosity", "social": "loneliness", "ambition": "ambition",
                 "kin": "longing for a family"}
MAX_PLACES = 8


def _level(v: float) -> str:
    return "desperate" if v >= 0.85 else "strong" if v >= 0.6 else "moderate" if v >= 0.3 else "low"


def _qty(d: dict) -> str:
    return ", ".join(f"{v} {k}" for k, v in sorted(d.items())) or "nothing"


def god_text(e: dict, me: str, names: dict[str, str]) -> str:
    """How people experience a god-mode intervention: something strange happening, not a command."""
    k, d = e["kind"], e["data"]
    at = f" at {d['pos'][0]},{d['pos'][1]}" if d.get("pos") else ""
    if k in ("god_move", "god_bless"):
        pid = d.get("person")
        who = "You" if pid == me else str(names.get(pid, pid))
        return (f"{who} vanished and appeared somewhere else." if k == "god_move"
                else f"{who} suddenly felt full, rested and well.")
    return {
        "god_rain": "Rain fell out of a clear sky.",
        "god_clear": "The rain stopped all at once, as if cut off.",
        "god_ignite": f"The {d.get('type')}{at} burst into flames with no fire near it.",
        "god_douse": f"The fire in the {d.get('type')}{at} went out by itself.",
        "god_food": f"Berries appeared{at} where there were none.",
    }.get(k, "Something strange happened.")


TONE_VERBS = {"joking": "joked", "teasing": "teased", "arguing": "argued", "comforting": "said gently",
              "teaching": "explained", "serious": "said seriously", "apologizing": "apologized", "sad": "said sadly"}


def describe_event(e: dict, me: str, names: dict[str, str]) -> str | None:
    k, d = e["kind"], e["data"]
    who = "You" if e["actor"] == me else names.get(e["actor"], e["actor"])
    if k == "gathered":
        return f"{who} gathered {d['amount']} {d['resource']}."
    if k == "stronghold_claimed":                       # strongholds of an older age
        took = "seized" if d.get("from_band") is not None else "claimed"
        return f"{who} {took} {d.get('name')}, an old {d.get('kind')}, for {'your' if e['actor'] == me else 'their'} people."
    if k == "stronghold_abandoned":
        return f"{d.get('name')} stands empty again."
    if k == "delved":
        if not d.get("cleared"):
            return f"{who} worked at room {d.get('room')} of {d.get('name')}" + (f" ({d['hazard']})." if d.get("hazard") else ".")
        found = ", ".join(f"{n} {i}" for i, n in (d.get("found") or {}).items())
        return (f"{who} searched room {d.get('room')} of {d.get('of')} in {d.get('name')} (a {d.get('kind')})"
                + (f" and found {found}" if found else "") + (f"; old carvings there showed how to make {d['learned']}" if d.get("learned") else "")
                + (f"; and brought up {d['hoard']}" if d.get("hoard") else "") + ".")
    if k == "lightning":
        return "Lightning struck" + (f" a {d['struck']}, setting it alight" if d.get("struck") else " nearby") + "."
    if k in ("storm_began", "god_storm"):
        return "A storm broke: wind, rain and lightning."
    if k == "delve_driven_back":
        return f"{who} went into room {d.get('room')} of {d.get('name')} and {d.get('beast')} drove {'you' if e['actor'] == me else 'them'} back, hurt: go armed, or with others."
    if k == "dungeon_cleared":
        return f"{who} reached the deepest room of {d.get('name')}."
    if k == "read" and d.get("charted"):
        return f"{who} read {d.get('title')} and learned of {len(d['charted'])} places they had never seen."
    if k == "festival":
        return f"The {d.get('season')} festival at {d.get('place')}: {d.get('came')} came." + (
            f" A harvest home: the fields brought in {d['harvest']} grain this year." if d.get("harvest") else "")
    if k == "gather_failed":
        return f"{who} found no {d['resource']} left; someone else took it."
    if k == "ate":
        return f"{who} ate {d['item']} (fullness {d['satiety_before']} -> {d['satiety_after']})."
    if k in ("crafted", "built"):
        return f"{who} {k} a {d.get('item') or d.get('type')}."
    if k == "designed":                                 # K1
        what = ", ".join(f"{t} {s}" for t, s in d["traits"].items()) or "nothing much"
        cut = f" (the world wouldn't allow: {'; '.join(f'{t}: {why}' for t, why in d['trimmed'].items())})" if d.get("trimmed") else ""
        return f"{who} made something new: {d['name']}, a {d['form']} ({what}){cut}."
    if k == "land_changed":                             # K5
        verb = {"dig": "dug a channel", "pond": "dug a pond", "clear": "cleared the forest", "plant": "planted a grove",
                "dam": "dammed the river", "pave": "paved the way"}.get(d["work"], d["work"])
        return f"{who} {verb} at {d['pos'][0]},{d['pos'][1]} ({d['was']} is now {d['now']})."
    if k == "art_made":                                 # K3
        where = " here" if d.get("pos") else ""
        held = f' It says: "{d["belief"]}".' if d.get("belief") else ""
        return f'{who} made a {d["kind"]}{where}, "{d["title"]}" ({d["about"]}, with a {d["motif"]} motif).{held}'
    if k == "performed":
        return f'{who} performed the {d["kind"]} "{d["title"]}".'
    if k == "art_seen":
        new = f" and took up its {d['motif']} motif" if d.get("new_motif") else ""
        return f'{who} came upon {names.get(d["by"], d["by"])}\'s {d["kind"]} "{d["title"]}"{new}.'
    if k == "site_founded":                             # K4
        to = f", dedicated to {d['dedication']}" if d.get("dedication") else ""
        return f"{who} founded a {d['blueprint'].replace('_', ' ')}{to}; it needs " + _qty(d["needs"]) + "."
    if k == "contributed":
        brought = f" and brought {_qty(d['items'])}" if d.get("items") else ""
        return f"{who} worked on the {d['blueprint'].replace('_', ' ')}{brought}."
    if k == "site_stage":
        return f"The {d['blueprint'].replace('_', ' ')} reached stage {d['stage'] + 1}."
    if k == "monument_finished":
        words = f' It reads: "{d["inscription"]}".' if d.get("inscription") else ""
        return (f"The {d['blueprint'].replace('_', ' ')} is finished after {d['turns']} turns, "
                f"by {d['workers']} people.{words}")
    if k == "wrote":                                     # writing
        return f'{who} wrote a {d["kind"]}, "{d["title"]}"' + (f" (it teaches how to make a {d['teaches']})" if d.get("teaches") else "") + "."
    if k == "read":
        return f'{who} read "{d["title"]}": "{d["text"][:160]}"' + (f" and learned to make a {d['learned']}" if d.get("learned") else "") + "."
    if k == "shelved":
        return f'{who} put "{d["title"]}" in the library ({d["books"]} books there).'
    if k == "summit":
        return f"{who} stood on the summit, {d['metres']} m up" + (" — the first ever to do so" if d.get("first") else "") + "."
    if k == "hoard_found":                               # R3
        return f"{who} found {d['name']} in a barrow: whoever carries it has {d['power']}."
    if k == "wild_magic_felt":                           # A6
        return f"{who} felt the {d['kind']} awake: glowcaps everywhere, animals bold and strange."
    if k == "node_woke":
        return f"The {d['kind']} at {d['pos'][0]},{d['pos'][1]} has woken."
    if k == "attuned":                                   # A1-A5: magic
        return f"{who} took {d['lode']} in" + (f" and found a talent for {d['power']}." if d.get("first") else ".")
    if k == "burning":
        return f"{who} began burning {d['lode']} ({d['power']})."
    if k == "stopped_burning":
        return f"{who} let the {d['lode']} rest."
    if k == "burned_out":
        return f"{who}'s {d['lode']} ran out; the {d['power']} faded."
    if k == "mastery":
        return f"{who}'s {d['power']} grew stronger (level {d['level']})."
    if k == "ritual_joined":
        return f"{who} joined a {d['kind']} ritual ({d['people']} of {d['needs']})."
    if k == "ritual_done":
        return f"A {d['kind']} ritual was worked by {len(d['people'])}: {d['does']}."
    if k == "ritual_faded":
        return f"A {d['kind']} ritual faded, unfinished."
    if k == "enchanted":
        return f"{who} bound {d['lode']} into {d['name']}: whoever carries it has {d['power']}."
    if k == "heirloom_grip":
        return f"{who} feels the pull of {d['name']}."
    if k == "heirloom_passed":
        return f"{d['name']} passed to {who}."
    if k == "mended":
        return f"{who} mended a wound with silver."
    if k == "tinker_failed":
        return f"{who} tinkered with {_qty(d['materials'])} but {d['hint']}."
    if k == "made":
        return f"{who} made a {d['name']}."
    if k == "improved":
        return f"{who} improved on a design: {d['name']}."
    if k == "learned_design":
        return f"{who} learned to make {d['design']} from {names.get(d['from'], d['from'])}."
    if k == "god_hunger":                               # K0
        return "Hunger came back: people need to eat again." if d["on"] else "Hunger stopped: no one needs to eat."
    if k == "landmark_seen":                            # T6-T7, B3
        called = f", {d['name']}" if d.get("name") else ""
        return f"{who} saw {d['about']}{called}" + (" for the first time anyone has." if d.get("first") else ".")
    if k == "landmark_visited":
        return f"{who} reached {d.get('name') or d['about']}."
    if k == "named_place":
        return f"{who} named the {d['kind']} {d['name']}."
    if k == "told_places":
        to = "you" if d["to"] == me else names.get(d["to"], d["to"])
        return f"{who} told {to} of " + ", ".join(f"{p['name']} (a {p['kind']})" for p in d["places"]) + "."
    if k == "settlement_founded":
        return f"{who}'s band founded a settlement: {d['name']} ({d['size']} buildings)."
    if k == "road_worn":
        return None
    if k == "descended":
        return f"{who} went down into a cave."
    if k == "ascended":
        return f"{who} came up out of a cave."
    if k == "painted":
        return f'{who} painted on the cave wall: "{d["message"]}".'
    if k == "saw_painting":
        return f'{who} found a painting on the cave wall: "{d["message"]}".'
    if k == "torch_burned_out":
        return f"{who}'s torch burned out ({d['left']} left)."
    if k == "climbed":                                  # T4
        return f"{who} climbed {d['rise']} m (now at {d['metres']} m)."
    if k == "freezing":
        return f"{who} {'are' if who == 'You' else 'is'} freezing up at {d['metres']} m (health {d['health']})."
    if k == "talked":
        to = "you" if d["to"] == me else names.get(d["to"], d["to"])
        taught = f" They explained how to make a {d['taught']}." if d.get("taught") else ""
        asked = f" They asked for {_qty(d['request'])}." if d.get("request") else ""
        promised = f' They promised: "{d["promise"]}".' if d.get("promise") else ""
        held = f' They put it to {to}: "{d["belief"]}".' if d.get("belief") else ""     # C1
        if not d.get("message"):
            return f"{who} talked to {to}.{taught}{asked}{promised}{held}"
        verb = TONE_VERBS.get(d.get("tone"), "said")
        return f'{who} {verb} to {to}: "{d["message"]}"{taught}{asked}{promised}{held}'
    if k == "spell_cast":
        bits = []
        if "health" in d:
            bits.append(f"{'healing ' + names.get(d['target'], d['target']) if d['target'] != e['actor'] else 'healing themselves'}")
        if d.get("grown"):
            bits.append(f"{d['grown']} berries sprang up")
        if d.get("calmed"):
            bits.append(f"{d['calmed']} predators backed away")
        if d.get("seen"):
            bits.append("they saw far across the land")
        return f"{who} worked the {d['spell'].replace('_', ' ')} spell" + (f": {', '.join(bits)}." if bits else ".")
    if k == "hunted":
        got = f" and got {_qty(d['got'])}" if d.get("got") else ""
        return f"{who} brought down a {d['species']}{got}."
    if k == "hunt_failed":
        return f"{who} went after a {d['species']} but it got away."
    if k == "attacked":
        victim = "you" if d["victim"] == me else names.get(d["victim"], d["victim"])
        return f"A {d['species']} attacked {victim} (health now {d['health']})."
    if k == "animal_died":
        return None
    if k == "invented":
        called = f", which they call the {d['called']}" if d.get("called") else ""
        return f"{who} invented the {d['recipe'].replace('_', ' ')}{called}!"
    if k == "invention_failed":
        hint = f" (it seemed to need something {' and '.join(d['hint'])})" if d.get("hint") else ""
        return f"{who} tried combining {_qty(d['materials'])}, but nothing came of it{hint}."
    if k == "dropped":
        return f"{who} put down {_qty(d['items'])}."
    if k == "gave":
        to = "you" if d["to"] == me else names.get(d["to"], d["to"])
        return f"{who} gave {to} {_qty(d['items'])}."
    if k == "arrived":                                # a newcomer from outside
        return "You arrived here, a stranger." if e["actor"] == me else \
            f"A stranger called {d.get('name')} arrived from somewhere far off."
    if k == "party_arrived":                          # H1
        return f"{d.get('name', 'A band of heroes')} came into the world."
    if k == "quest_set":
        return f'{who} set the quest of {d.get("party", "the party")}: "{d.get("quest")}".'
    if k == "quest_done":
        return f'{who} closed the quest "{d.get("quest")}": {d.get("outcome")}'
    if k == "equipped":                               # B2
        return (f"{who} took the {str(d['item']).replace('_', ' ')} in {'your' if who == 'You' else 'their'} {d['hand']} hand."
                if d.get("item") else f"{who} put down what was in {'your' if who == 'You' else 'their'} {d['hand']} hand.")
    if k == "whispered":                              # B5: a dream, an omen, a rumour
        lead = {"dream": "had a dream", "omen": "saw an omen", "rumour": "heard a rumour"}.get(d.get("kind"), "had a dream")
        return f'{"You" if d.get("person") == me else names.get(d.get("person"), "someone")} {lead}: {d.get("text")}'
    if k == "read_news":                              # N2: the settlement's board
        items = [f'{i.get("by_name") or "someone"} wrote: "{i["text"]}" (notice {i["id"]})' if i.get("kind") == "notice"
                 else i["text"] for i in d.get("items") or []]           # B3: notices people wrote, quoted
        return ("On the board: " + " ".join(items)) if items else None
    if k == "learned_recipe":
        by = f" by watching {names.get(d['from'], d['from'])}" if d.get("watching") and d.get("from") else ""
        if d.get("upbringing") and d.get("from"):
            by = f", growing up with {names.get(d['from'], d['from'])}"
        return f"{who} learned how to make a {d['recipe']}{by}."
    if k == "discovered" and d.get("idea"):                # T1-T6: technology
        return f"{who} came to understand {d['recipe'].replace('_', ' ')}!"
    if k == "discovered" and d.get("from_idea"):
        return f"{who} now knows how to make a {d['recipe'].replace('_', ' ')} ({d['from_idea'].replace('_', ' ')})."
    if k == "studied":
        return (f"{who} studied {d['idea'].replace('_', ' ')} ({d['insight']:.0f} of {d['of']} insight"
                + (f", at the {d['place'].replace('_', ' ')})." if d.get("place") else ")."))
    if k == "era_reached":
        return f"Your people enter {d.get('name') or d.get('era')}." if e.get("involves") and me in e["involves"] \
            else f"A people enter {d.get('name') or d.get('era')}."
    if k == "activity_started":                         # docs/day-plan.md: real days
        return f"{who} set about {d['action'].replace('_', ' ')} for {d['hours']:g} hours (until {d['until']})."
    if k == "activity_ended":
        why = {"done": "finished", "failed": f"had to stop ({d.get('detail', '')})", "interrupted": "were interrupted",
               "hungry": "stopped, hungry", "tired": "stopped, worn out", "changed": "turned to something else"}
        return f"{who} {why.get(d['why'], d['why'])}: {d['action'].replace('_', ' ')}, {d['hours']:g} hours of it."
    if k == "meal":
        return f"{who} ate with {', '.join(names.get(x, x) for x in d['with'])}." if d.get("with") else f"{who} ate alone."
    if k == "skill_up":
        return f"{who} became {'an' if d['name'][0] in 'aeiou' else 'a'} {d['name']} at {d['skill']}."
    if k == "took_apprentice":
        return f"{who} took {names.get(d['apprentice'], d['apprentice'])} on as an apprentice in {d.get('trade') or 'their trade'}."
    if k == "apprentice_rose":
        return f"{who}'s apprentice {names.get(d['apprentice'], d['apprentice'])} is now {'an' if d['level'][0] in 'aeiou' else 'a'} {d['level']}."
    if k == "apprenticeship_done":
        return f"{who} finished their apprenticeship in {d.get('trade') or 'their trade'}."
    if k == "order_posted":
        return f"{who} asked for {d['count']} {d['item'].replace('_', ' ')}, offering {', '.join(f'{v} {k_}' for k_, v in d['pay'].items())}."
    if k == "order_filled":
        return f"{who} brought {names.get(d['for'], d['for'])} {d['count']} {d['item'].replace('_', ' ')} and was paid."
    if k == "lesson":
        return f"{who} gave a lesson on {d['topic'].replace('_', ' ')}" + (f" to {len(d['students'])}." if d.get("students") else ".")
    if k == "market_day":
        return f"Market day at {d.get('place', 'the market')}" + (f": {d['orders']} orders on the board." if d.get("orders") else ".")
    if k == "guild_formed":
        return f"The {d['trade']} guild was formed by {', '.join(names.get(q, q) for q in d['members'])}."
    if k == "guild_joined":
        return f"{who} joined the {d['trade']} guild."
    if k == "sowed":
        return f"{who} sowed a field."
    if k == "drove_off":
        return f"{who} drove off a {d['species']} that came near the camp in the night."
    if k == "routine_set":
        return f"{who} now keeps to waking at {int(d['wake'])}:{int(round(d['wake'] % 1 * 60)):02d} and {d['work']:g} hours of work."
    if k == "project_started":
        return f"{who} started making a {d['name']}."
    if k == "project_stage":
        return f"The {d['stage']} of {names.get(d['owner'], 'a')}'s {d['name']} is done; next, the {d['next']}." \
            if d.get("owner") != e.get("actor") else f"{who} finished the {d['stage']} of their {d['name']}; next, the {d['next']}."
    if k == "project_done":
        n = len(d.get("makers") or ())
        return f"{who}'s {d['name']} is finished, after {d['days']} days" + (f", made by {n} hands." if n > 1 else ".")
    if k == "project_abandoned":
        return f"{who}'s {d['name']} was given up, unfinished."
    if k == "field_grew":
        return f"A field grew {d['grain']} grain."
    if k == "spoiled":
        return f"{who} lost food to spoiling: {', '.join(f'{v} {k_}' for k_, v in d['lost'].items())}."
    if k == "habits_copied":
        return f"{who} took up {names.get(e['involves'][0], 'someone')}'s way of living." if e.get("involves") else None
    if k == "focus_chosen":
        return f"Your people turn their minds to {d['idea'].replace('_', ' ')}." if e.get("involves") and me in e["involves"] \
            else f"A people turn their minds to {d['idea'].replace('_', ' ')}."
    if k == "era_lost":
        return f"A people fall back to the {d.get('era')} age."
    if k == "idea_lost":
        return f"{d['idea'].replace('_', ' ').capitalize()} is lost to a people: nobody living knows it."
    if k == "idea_spread":
        return f"{who} is the first of their people to know {d['idea'].replace('_', ' ')}."
    if k == "discovered":
        return f"{who} figured out how to make a {d['recipe']}!"
    if k == "offer_made":
        frm = "You" if d["from"] == me else names.get(d["from"], d["from"])
        to = "you" if d["to"] == me else names.get(d["to"], d["to"])
        return f"{frm} offered {to} {_qty(d['give'])} for {_qty(d['want'])}."
    if k in ("trade_completed", "trade_declined", "offer_expired"):
        verb = {"trade_completed": "was completed", "trade_declined": "was declined", "offer_expired": "expired"}[k]
        return f"A trade ({_qty(d['give'])} for {_qty(d['want'])}) {verb}."
    if k == "action_rejected":
        return f"{who} could not {d['action']['type']}: {d['error']}."
    if k in ("hungry", "starving"):
        return f"{who} {'are' if who == 'You' else 'is'} starving and losing health." if k == "starving" else f"{who} ran out of food in the belly."
    if k == "born":
        ps = [names.get(p, p) for p in d["parents"]]
        return f"{d['name']} was born to {ps[0]} and {ps[1]}."
    if k == "died":
        cause = {"starvation": "hunger", "poison": "poisoning", "attack": "an animal attack"}.get(d.get("cause"), "old age")
        return f"{who} died of {cause}."
    if k == "sickened":
        return f"{who} fell sick after eating {d['item']}."
    if k == "family_proposed":
        return f"{who} asked {names.get(d['to'], d['to'])} to start a family."
    if k == "came_of_age":
        return f"{who} came of age."
    if k == "healed":
        return f"{who} felt better after eating {d['by']}." if d.get("by") else f"{who} healed a little."
    if k in ("ignited", "burned", "extinguished"):
        own = d.get("owner")
        whose = "your" if own == me else (f"{names.get(own, own)}'s" if own else "a")
        what = f"{d.get('material') + ' ' if d.get('material') else ''}{d['type']}"
        if k == "ignited":
            return f"Fire! {whose.capitalize()} {what} caught fire from the {d['from']}."
        if k == "burned":
            return f"{whose.capitalize()} {what} burned to the ground."
        return (f"Rain put out the fire in {whose} {d['type']}." if d.get("by_rain")
                else f"{who} put out the fire in {whose} {d['type']}.")
    if k == "douse_failed":
        return f"{who} tried to put out the burning {d['type']}, but it kept burning."
    if k.startswith("god_"):
        return god_text(e, me, names)
    if k == "shaped":
        return f"{who} made a {d['material']} {d['shape']}."
    if k == "placed":
        return f"{who} placed a {d['material']} {d['shape']} in the {d['slot'].replace('_', ' ')} slot at {d['pos'][0]},{d['pos'][1]}."
    if k == "cold":
        return f"{who} {'are' if who == 'You' else 'is'} freezing out in the winter night (health {d['health']})."
    if k == "soaked":
        return f"{who} got soaked in the rain."
    if k == "smoky":
        return f"{who} choked on the smoke of a hearth in a room with no way out for it (health {d['health']})."
    if k == "collapsed":
        return f"Part of a building collapsed at {d['pos'][0]},{d['pos'][1]}: {', '.join(d['pieces'])} fell."
    if k == "took":
        return f"{who} took back a {d['item'].replace('_', ' ')} from {d['pos'][0]},{d['pos'][1]}."
    if k in ("rain_started", "rain_stopped"):
        return "It started to rain." if k == "rain_started" else "The rain stopped."
    if k == "rested":
        return None
    if k == "moved":
        return None
    return f"{who}: {k}."


def render(obs: dict, mind, show_goal: bool = True, compact: bool = False) -> str:
    """compact (planner minds, S2 of docs/llm-scale-plan.md): parts and recipes by name, nearby resources as the
    nearest of each kind. The goal lines in the plan prompt carry the details for what they're working on."""
    me = obs["self"]
    pos = tuple(me["pos"])
    grid = grid_of(obs)
    names = {p["id"]: p["name"] for p in obs["people_nearby"]}
    names[me["id"]] = me["name"]
    lines = [
        f"You are simulating {me['name']}, one of a few people living in a small, wild world.",
        f"{me['name']}'s personality: {'; '.join(mind.traits) or 'ordinary'}.",
        f"Turn {obs['turn']}.",
        f"Body: fullness {me['satiety']}/{me['max_satiety']}, energy {me['energy']}/{me['max_energy']}, "
        f"health {me['health']}/{me['max_health']}.",
    ]
    families = obs.get("world", {}).get("families")
    feelings = ", ".join(f"{FEELING_WORDS[d]} {_level(v)}" for d, v in mind.drives.values.items()
                         if d != "kin" or families)
    if families:
        stage = "an elder" if me.get("elder") else "an adult" if me.get("adult") else "a child"
        lines.append(f"{me['name']} is {stage}. Season: {obs['world'].get('season', 'summer')}.")
    shapes = obs["catalog"].get("shapes")
    if shapes and compact:
        lines.append("Parts you can shape: " + ", ".join(
            f"{n} ({next(f'{v} {m}' for m, v in sh['from'].items())})" for n, sh in shapes.items())
            + (f". You build in storeys 0-{obs['catalog']['levels'] - 1}; pieces must rest on walls, posts or floors below."
               if obs["catalog"].get("levels") else "."))
    elif shapes:
        lines.append("Parts you can shape: " + "; ".join(
            f"{n} (from {' or '.join(f'{v} {m}' for m, v in sh['from'].items())}"
            + (f"; goes in {'/'.join(sh['fits'])} slots)" if sh["fits"] else "; used, not placed)")
            for n, sh in shapes.items()) + (
            f". You build in storeys 0-{obs['catalog']['levels'] - 1}: each tile has a floor, six walls, a centre and a "
            "roof per storey. Pieces must be held up: walls stand on the ground or on walls or a floor below; "
            "upper floors rest on walls or posts below; roofs rest on walls or a post."
            if obs["catalog"].get("levels") else ". A tile has ground, edge and top slots; a top rests on edges."))
    if "shelter" in me:
        room = me.get("room")
        where = (f"indoors (comfort {room['comfort']}, warmth {room['warmth']}{', full of smoke' if room['smoky'] else ''})"
                 if room else "by a hut" if me["shelter"] == "hut" else "by a fire" if me["shelter"] == "fire"
                 else "out in the open")
        lines.append(f"{me['name']} is {where}{', soaked through' if me.get('wet') else ''}."
                     + (" It is a freezing winter night: being out in the open hurts." if obs["world"].get("cold_night") else ""))
    weather = obs.get("world", {}).get("weather")
    if weather:
        wind = ["still air", "a breeze", "a strong wind"][min(2, weather["wind_strength"])]
        lines.append(f"Weather: {'raining' if weather['raining'] else 'dry'}, {wind}"
                     + (f" blowing {weather['wind']}" if weather["wind_strength"] else "") + ".")
    fires = [t for t in obs.get("visible_tiles", []) if (t.get("building") or {}).get("burning")]
    if fires:
        lines.append("Fire! Burning: " + ", ".join(f"a {t['building'].get('material', '')} {t['building']['type']} at "
                                                   f"{t['pos'][0]},{t['pos'][1]}" for t in fires) + ".")
    mood = "good" if mind.mood > 0.6 else "okay" if mind.mood > 0.35 else "low"
    lines.append(f"Feelings: {feelings}. Overall mood: {mood}.")
    felt = mind.feelings.describe(mind.names) if getattr(mind, "feelings", None) and mind.feelings.active else ""
    if felt:
        lines.append(f"{me['name']} feels {felt}.")          # emotions about something, with causes (P1)
    likes, dislikes = mind.interests.describe() if hasattr(mind, "interests") else ([], [])
    if likes or dislikes:
        bits = []
        if likes:
            bits.append("has come to enjoy " + ", ".join(likes))
        if dislikes:
            bits.append("has been frustrated by " + ", ".join(dislikes))
        lines.append(f"Lately {me['name']} " + " and ".join(bits) + ".")
    hab = getattr(mind, "habituation", None)
    if hab and hab.boredom >= 0.3 and hab.top:
        lines.append(f"{me['name']} is getting bored of doing the same thing ({hab.top.split(':')[0]}) over and over.")
    recalled = getattr(mind, "recalled", [])
    if recalled:
        lines.append("Memories that come to mind: " + " ".join(f"- {m.render()}" for m in recalled))
    cap = me["inventory_cap"]
    designs = me.get("designs") or {}
    shown = {(f'{designs[k]["name"]} [{k}]' if k in designs else k): v for k, v in me["inventory"].items()}
    lines.append(f"Carrying: {_qty(shown)} ({sum(me['inventory'].values())}/{cap}).")
    if designs:                                         # K1: what they know how to make, and what it does
        lines.append("Designs you know: " + "; ".join(
            f'[{k}] {d["name"]}, a {d["form"]} of {_qty(d["materials"])}: '
            + (", ".join(f"{t} {s}" for t, s in d["traits"].items()) or "does nothing much")
            for k, d in list(designs.items())[:8]) + ".")
    recipes = obs["catalog"]["recipes"]
    if compact:
        lines.append("Knows how to make: " + (", ".join(
            n.replace("_", " ")
            + (f" (the {r['material_slot']} can be swapped for " + " or ".join(m for m in r["materials"] if m != r.get("material_slot")) + ")"
               if r.get("materials") else "")                # a choice of material matters: keep it
            + (f" (has {me['inventory'][n]})" if me["inventory"].get(n) else "")
            for n, r in sorted(recipes.items())) or "nothing") + ".")
    else:
        lines.append("Knows how to make: " + ("; ".join(
            f"{n} ({r['kind']}, needs {_qty(r['cost'])}"
            + (f"; the {r['material_slot']} can be swapped for " + " or ".join(m for m in r["materials"] if m != r.get("material_slot"))
               if r.get("materials") else "")
            + (f"; made at a {r['station']} within 2 tiles" if r.get("station") else "")
            + (f"; makes {r['makes']}" if r.get("makes", 1) != 1 else "")
            + (f"; {r['description']}" if r.get("description") else "")
            + (f"; you already have {me['inventory'][n]}" if me["inventory"].get(n) else "") + ")"
            for n, r in sorted(recipes.items())) or "nothing") + ".")

    here = next((t for t in obs["visible_tiles"] if tuple(t["pos"]) == pos), None)
    if here:
        if here.get("parts"):
            lines.append("Parts on this tile: " + ", ".join(f"{v} ({k.replace('_', ' ')})" for k, v in sorted(here["parts"].items())) + ".")
        hb = here.get("building") or {}
        b = f", a {(hb.get('material', '') + ' ') if hb.get('material') else ''}{hb['type']} stands here" if hb else ""
        lines.append(f"Standing on {here['terrain']} ({_qty(here['resources'])}){b}.")

    if compact:                                    # the nearest of each resource, and any building in sight
        nearest = {}
        for t in obs["visible_tiles"]:
            tp = tuple(t["pos"])
            if tp == pos:
                continue
            d = grid.path_distance(pos, tp)
            for res, n in t["resources"].items():
                if n > 0 and (res not in nearest or d < nearest[res][0]):
                    nearest[res] = (d, f"{res} {grid.describe(pos, tp)} ({n})")
            if t.get("building"):
                key = "building:" + t["building"]["type"]
                if key not in nearest or d < nearest[key][0]:
                    nearest[key] = (d, f"a {t['building']['type']} {grid.describe(pos, tp)}")
        if nearest:
            lines.append("Nearby: " + "; ".join(v for _, v in sorted(nearest.values())[:MAX_PLACES + 2]) + ".")
    places = []
    for t in ([] if compact else obs["visible_tiles"]):
        tp = tuple(t["pos"])
        if tp == pos or not (t["resources"] or t.get("building")):
            continue
        dist = grid.path_distance(pos, tp)
        what = _qty(t["resources"]) if t["resources"] else ""
        if t.get("building"):
            what = (what + "; " if what else "") + f"a {t['building']['type']}"
        places.append((dist, f"{t['terrain']} {grid.describe(pos, tp)}: {what}"))
    if places:
        lines.append("Nearby: " + "; ".join(p for _, p in sorted(places)[:MAX_PLACES]) + ".")

    remembered = {}
    visible = {tuple(t["pos"]) for t in obs["visible_tiles"]}
    for p, t in mind.seen.items():
        if p in visible:
            continue
        for res, n in t.get("resources", {}).items():
            if n > 0:
                d = grid.path_distance(pos, p)
                if res not in remembered or d < remembered[res][0]:
                    remembered[res] = (d, p)
    if remembered:
        lines.append("Remembered further away: " + "; ".join(
            f"{res} {grid.describe(pos, p)}" for res, (_, p) in sorted(remembered.items())) + ".")

    if obs.get("animals_nearby"):
        lines.append("Animals in sight: " + "; ".join(
            f"{'a dangerous ' if a['danger'] else 'a '}{a['species']} {grid.describe(pos, tuple(a['pos']))}"
            for a in obs["animals_nearby"][:6]) + ".")
    if obs["people_nearby"]:
        people = []
        for p in obs["people_nearby"]:
            bits = [grid.describe(pos, tuple(p["pos"]))]
            if p.get("looks"):
                bits.append(f"looks {p['looks']}")
            if p.get("carrying"):
                bits.append("carrying " + _qty(p["carrying"]))
            rel = mind.relations.describe(p["id"]) if hasattr(mind, "relations") else None
            if rel:
                bits.append(rel)
            people.append(f"{p['name']} ({'; '.join(bits)})")
        lines.append("People in sight: " + "; ".join(people) + ".")
    else:
        lines.append("Nobody else is in sight.")

    for o in obs["offers_to_me"]:
        lines.append(f"{names.get(o['from'], o['from'])} offers you {_qty(o['give'])} for your {_qty(o['want'])}.")

    goal = mind.goal(obs) if show_goal and hasattr(mind, "goal") else None
    if goal:
        name, _, missing = goal
        lines.append(f"Working toward: a {name}" + (f" (still needs {_qty(missing)})." if missing else " (has everything needed)."))

    happened = [s for s in (describe_event(e, me["id"], names) for e in obs["last_events"]) if s]
    if happened:
        lines.append("Last turn: " + " ".join(happened))
    recent = getattr(mind.backend, "recent", None)
    if recent:
        lines.append("Recent choices: " + ", ".join(recent) + ".")
    return "\n".join(lines)
