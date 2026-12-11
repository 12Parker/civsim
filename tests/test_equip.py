"""B2: holding things ready (spec `equip`): a held weapon hunts better; a shield in the off hand guards."""
import pytest

from civsim.protocol.actions import Action
from civsim.protocol.legal import legal_actions
from civsim.world import animals, equip
from civsim.world.world import World
from tests.conftest import PROTO


def world(on=True):
    w = World.from_file(PROTO, seed=1)
    if on:
        w.spec["equip"] = True
    from civsim.body.items import ItemType
    w.items["sword"] = ItemType(name="sword", hunt_bonus=0.4, properties=("sharp",))
    w.items["shield"] = ItemType(name="shield", guards=2)
    return w


def test_off_by_default_nobody_holds_anything():
    w = world(on=False)
    me = w.people["ada"]
    me.add("sword", 1)
    assert "nobody holds" in w.validate(me, Action("equip", {"item": "sword", "hand": "main"}))
    assert "held" not in w.observe("ada")["self"]


def test_a_held_weapon_counts_for_more_and_drops_out_of_hand_when_gone():
    w = world()
    me = w.people["ada"]
    me.add("sword", 1)
    carried = animals.hunt_bonus(w, me)
    assert carried == pytest.approx(0.4)
    assert w.validate(me, Action("equip", {"item": "sword", "hand": "main"})) is None
    equip.apply_equip(w, me, {"item": "sword", "hand": "main"})
    assert equip.held(me) == {"main": "sword"} and me.to_dict()["held"] == {"main": "sword"}
    assert animals.hunt_bonus(w, me) == pytest.approx(0.4 * equip.HELD)
    assert "already hold" in w.validate(me, Action("equip", {"item": "sword", "hand": "main"}))
    me.remove("sword", 1)
    assert equip.held(me) == {} and animals.hunt_bonus(w, me) == 0.0 and "held" not in me.to_dict()


def test_bad_equips_are_refused():
    w = world()
    me = w.people["ada"]
    assert "don't carry" in w.validate(me, Action("equip", {"item": "sword", "hand": "main"}))
    me.add("sword", 1)
    assert "hand must be" in w.validate(me, Action("equip", {"item": "sword", "hand": "foot"}))
    assert "already empty" in w.validate(me, Action("equip", {"item": "", "hand": "off"}))


def test_a_shield_in_the_off_hand_takes_wounds_off():
    w = world()
    me = w.people["ada"]
    me.add("shield", 1)
    assert equip.guard(w, me) == 0
    equip.apply_equip(w, me, {"item": "shield", "hand": "off"})
    assert equip.guard(w, me) == 2


def test_options_and_rule_minds_take_the_best_weapon_in_hand():
    from civsim.mind.backends.rule_bot import RuleBackend
    w = world()
    me = w.people["ada"]
    me.add("sword", 1)
    me.add("shield", 1)
    keys = {o.key for o in legal_actions(w, "ada")}
    assert {"equip_sword", "equip_off_shield"} <= keys
    obs = w.observe("ada")
    assert obs["self"]["weapon"] == "sword" and obs["self"]["held"] == {}
    a = RuleBackend.armed(obs)
    assert a.type == "equip" and a.params == {"item": "sword", "hand": "main"}
    equip.apply_equip(w, me, a.params)
    assert RuleBackend.armed(w.observe("ada")) is None


def test_the_ages_bring_swords_and_a_shield():
    from civsim.world import gen
    assert {"bronze_sword", "iron_sword", "shield"} <= set(gen.AGES_RECIPES)
    assert gen.AGES_ITEMS["iron_sword"]["hunt_bonus"] > gen.AGES_ITEMS["bronze_sword"]["hunt_bonus"] > 0.4
    assert gen.AGES_ITEMS["shield"]["guards"] == 2


def test_the_viewer_has_an_inventory_and_shows_what_is_held():
    from civsim.sim.replay import VIEWER_3D
    page = VIEWER_3D.read_text()
    assert 'id="inv"' in page and "function drawInv" in page and "play: { act: { type, params } }" in page
    assert "function sword(" in page and "KIT.props.t_shield" in page and "p.held.main" in page
