"""B1 of docs/research-ideas.md: prices at market from a pool per good (stock x reserve = k)."""
from civsim.mind.backends.planner_bot import Plan, PlannerBackend
from civsim.mind.llm.plan_prompt import day_lines, plan_system
from civsim.mind.mind import Mind
from civsim.protocol.actions import Action
from civsim.world import market, work
from tests.test_day import world


def _at_market():
    w = world()
    a, b = (w.people[x] for x in sorted(w.living_ids())[:2])
    w.__dict__.setdefault("settlements", {})["0"] = {"pos": list(a.pos), "name": "Ford Market"}
    b.pos = a.pos
    w.turn = work.MARKET_ON * w.day_length + 30
    for p in (a, b):
        p.inventory.clear()
    return w, a, b


def test_selling_pays_tallies_and_buying_moves_the_price():
    w, a, b = _at_market()
    assert w.spec["day"]["market_pool"] and market.enabled(w)
    a.add("wood", 6)
    assert w.validate(a, Action("market", {"sell": {"wood": 7}})) == "you have only 6 wood"
    assert w.validate(b, Action("market", {"buy": {"wood": 1}})).startswith("the market has 0")
    market.apply(w, a, {"sell": {"wood": 6}})
    pool = market.pools(w)[f"{a.pos[0]},{a.pos[1]}"]["wood"]
    assert pool["stock"] == 10 and a.count("wood") == 0
    paid = a.tallies
    assert 0 < paid < 6 * market.value(w, "wood")                          # selling lots drives the price down
    before = market.price(pool)
    cost = market.quote(pool, 2, buy=True)
    assert "costs" in w.validate(b, Action("market", {"buy": {"wood": 2}}))   # b has no tallies
    b.tallies = 10.0
    market.apply(w, b, {"buy": {"wood": 2}})
    assert b.count("wood") == 2 and b.tallies == round(10.0 - cost, 1) and market.price(pool) > before


def test_away_from_market_or_on_another_day_there_is_no_trading():
    w, a, b = _at_market()
    a.add("wood", 3)
    w.turn = 2 * w.day_length
    assert w.validate(a, Action("market", {"sell": {"wood": 1}})) == "you aren't at a market on market day"
    assert "market_prices" not in w.observe(a.id)["self"]
    w.spec["day"]["market_pool"] = False
    w.turn = work.MARKET_ON * w.day_length
    assert "no market prices" in w.validate(a, Action("market", {"sell": {"wood": 1}}))


def test_prices_relax_toward_worth_each_market_day_and_things_made_are_worth_more():
    w, a, b = _at_market()
    a.add("wood", 10)
    market.apply(w, a, {"sell": {"wood": 10}})
    pool = market.pools(w)[f"{a.pos[0]},{a.pos[1]}"]["wood"]
    low = market.price(pool)
    market.dawn(w)
    assert low < market.price(pool) < market.value(w, "wood")
    made = next(n for n, r in sorted(w.recipes.items()) if r.kind == "item" and r.cost)
    assert market.value(w, made) > 1.0


def test_the_observation_and_the_plan_prompt_show_prices():
    w, a, b = _at_market()
    a.add("wood", 4)
    market.apply(w, a, {"sell": {"wood": 4}})
    obs = w.observe(a.id)
    mp = obs["self"]["market_prices"]
    assert mp["tallies"] == a.tallies and mp["prices"]["wood"]["stock"] == 7 and "buy_2" in mp["prices"]["wood"]
    assert any("market day at the market" in x and "wood" in x for x in day_lines(obs))
    assert '"do": "market"' in plan_system(obs)


def test_rule_bots_sell_surplus_and_buy_food_at_market():
    from civsim.mind.backends.rule_bot import RuleBackend
    w, a, b = _at_market()
    a.add("stone", 9)
    bot = RuleBackend(1)
    mind = Mind(person_id=a.id, backend=bot, traits=a.traits)
    act = bot._market_pool(w.observe(a.id), mind)
    assert act.type == "market" and act.params == {"sell": {"stone": 6}}
    market.apply(w, a, act.params)
    food = next(f for f, r in sorted(w.resource_types.items()) if r.food)
    b.add(food, 6)
    market.apply(w, b, {"sell": {food: 6}})
    a.satiety = 1
    act = bot._market_pool(w.observe(a.id), mind)
    assert act.type == "market" and list(act.params["buy"]) == [food]


def test_the_planner_goes_to_market_and_trades():
    w, a, b = _at_market()
    a.add("wood", 3)
    be = PlannerBackend(seed=1, client=None)
    mind = Mind(person_id=a.id, backend=be, traits=a.traits)
    be.plan = Plan("sell", "", [{"do": "market", "sell": "3 wood"}], 0, "")
    kind, act = be._do_market(be.plan.steps[0], w.observe(a.id), mind, {})
    assert kind == "act" and act.type == "market" and act.params == {"sell": {"wood": 3}}
    w.turn = 2 * w.day_length
    assert be._do_market({"do": "market", "sell": "3 wood"}, w.observe(a.id), mind, {})[0] == "fail"
