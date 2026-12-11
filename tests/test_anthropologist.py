"""B4 of docs/research-ideas.md: the anthropologist's report on a run log."""
import json

from civsim.sim import anthropologist as A


def _log(tmp_path):
    def ev(kind, actor, **data):
        inv = [data["to"]] if "to" in data else []
        return {"kind": kind, "actor": actor, "data": data, "involves": inv}
    people = [{"id": f"p{i}", "name": n, "band": i // 3} for i, n in enumerate("Ada Bo Cy Di Ed Fa".split())]
    turns = []
    for t in range(1, 21):
        es = [ev("talked", "p0", to="p1"), ev("gave", "p1", to="p2"), ev("talked", "p3", to="p4"),
              ev("trade_completed", "p4", to="p5")]
        if t == 5:
            es.append(ev("wrote", "p0", id="b1", title="On fishing", text="the fish come to the reeds at dawn when the water is still"))
        if t == 9:
            es.append(ev("wrote", "p2", id="b2", title="More on fishing", text="the fish come to the reeds at dawn and leave by noon"))
        if t == 12:
            es.append(ev("wrote", "p3", id="b3", title="Stars", text="seven bright stars hang over the eastern hills in winter"))
        turns.append({"type": "turn", "turn": t, "events": es})
    turns[-1]["state"] = {"people": [{"id": p["id"], "name": p["name"], "alive": True,
                                      "inventory": {"wood": 10 if i == 0 else 1}, "skills": {"fishing": 30.0 if i == 0 else i}}
                                     for i, p in enumerate(people)]}
    path = tmp_path / "run.jsonl"
    path.write_text("\n".join(json.dumps(x) for x in [{"type": "header", "world": {"people": people, "day_length": 10}}, *turns]))
    return path


def test_communities_follow_who_deals_with_whom(tmp_path):
    rep = A.analyse(_log(tmp_path))
    groups = sorted(sorted(c["members"]) for c in rep["communities"])
    assert groups == [["Ada", "Bo", "Cy"], ["Di", "Ed", "Fa"]]
    c = next(c for c in rep["communities"] if "Ada" in c["members"])
    assert c["inside"] == 1.0 and c["bands"] == {0: 3} and c["per_member_day"]["talk"] > 0
    assert "trader" in rep["lives"]["p4"]["tags"] and "talker" in rep["lives"]["p0"]["tags"]


def test_works_get_novelty_and_lineage_and_wealth_its_measures(tmp_path):
    rep = A.analyse(_log(tmp_path))
    w = rep["works"]
    assert w["count"] == 3 and w["with_parent"] == 1 and w["max_depth"] == 1
    assert w["hubs"][0]["title"] == "On fishing"
    assert rep["wealth"]["skill_goods_rho"] > 0.5 and rep["wealth"]["gini_goods"] > 0.3
    out = A.text(rep)
    assert "Communities (2 of 2+)" in out and "deepest lineage 1" in out


def test_label_propagation_is_deterministic_and_measures_are_sane():
    g = {("a", "b"): 3.0, ("b", "c"): 3.0, ("c", "d"): 0.5, ("d", "e"): 3.0, ("e", "f"): 3.0, ("a", "f"): -1.0}
    first = A.communities(list("fedcba"), g)
    assert first == A.communities(list("abcdef"), g)
    assert first["a"] == first["b"] == first["c"] != first["d"] == first["e"] == first["f"]
    assert A.gini([1, 1, 1, 1]) == 0.0 and A.gini([0, 0, 0, 10]) == 0.75
    assert A.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == 1.0 and A.spearman([1, 2], [2, 1]) is None


def test_portraits_come_from_a_model_when_asked(tmp_path):
    class Fake:
        def complete_json(self, system, user, schema=None, max_tokens=0):
            return {"portrait": "Talked a lot.", "role": "village voice"}
    rep = A.analyse(_log(tmp_path), Fake())
    assert rep["lives"]["p0"]["role"] == "village voice" and "village voice" in A.text(rep)
