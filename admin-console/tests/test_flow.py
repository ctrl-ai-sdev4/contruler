"""Decisions '데이터 흐름' 보기 (11-07 Codex 검토 A-1~A-4 → Decisions 안으로 합침)."""

from __future__ import annotations

from factory import apply, deny, escalate, row, version

from console import store

CONF = dict(held_level="CONFIDENTIAL")


def cell(flow, held, cls):
    return next(c for g in flow["grid"] if g["held"] == held for c in g["cells"] if c["cls"] == cls)


def test_outer_class_prefers_known_external_over_unknown():
    # 11-07 결정: 사내 < 등록된 외부 < 분류 모름 < 외부. 외부로 확인된 쪽을 우선
    oc = lambda *c: store.outer_class({"destination_classes": list(c)})
    assert oc("EXTERNAL", "UNKNOWN") == "EXTERNAL" and oc("INTERNAL", "TRUSTED_EXTERNAL") == "TRUSTED_EXTERNAL"
    assert oc("INTERNAL", "UNKNOWN") == "UNKNOWN" and oc() is None


def test_grid_counts_each_send_once_by_held_and_outer_class(rows):
    # 목적지가 있는 호출만, 호출마다 1번. '가진 데이터 없음' 행도 넣어 칸 합 = 보내려 한 호출 수 (11-07 결정)
    rows += [row(domains=["a.test"], classes=["EXTERNAL"], **CONF),
             deny(domains=["a.test", "b.test"], classes=["UNKNOWN", "EXTERNAL"], **CONF),
             escalate(domains=["c.test"], classes=["UNKNOWN"], held_unknown=True),
             row(domains=["in.test"], classes=["INTERNAL"], held_level="INTERNAL"),
             row(domains=["x.test"], classes=["EXTERNAL"]), deny()]   # deny() = 목적지 없음 → 안 셈
    f = store.data_flow("today")
    assert [g["held"] for g in f["grid"]] == ["sensitive", "normal", "unknown", "none"]
    assert [c["cls"] for c in f["grid"][0]["cells"]] == ["INTERNAL", "TRUSTED_EXTERNAL", "EXTERNAL", "UNKNOWN"]
    assert cell(f, "sensitive", "EXTERNAL")["counts"] == {"ALLOW": 1, "TRANSFORM": 0, "ESCALATE": 0, "DENY": 1}
    assert cell(f, "unknown", "UNKNOWN")["total"] == 1 and cell(f, "normal", "INTERNAL")["total"] == 1
    assert cell(f, "none", "EXTERNAL")["total"] == 1
    assert f["total"] == 5 == sum(c["total"] for g in f["grid"] for c in g["cells"])


def test_lead_splits_sensitive_outside_and_counts_carried(rows):
    # 기밀 이상을 가진 채 등록 안 된 외부(외부·분류 모름)로 보내려 한 호출 = Overview·Reports와 같은 기준. 등록된 외부는 빠짐
    rows += [row(domains=["a.test"], classes=["EXTERNAL"], carried_ids=["msg-1"], **CONF),
             escalate(domains=["u.test"], classes=["UNKNOWN"], **CONF), deny(domains=["a.test"], classes=["EXTERNAL"], **CONF),
             row(domains=["p.test"], classes=["TRUSTED_EXTERNAL"], **CONF), row(domains=["a.test"], classes=["EXTERNAL"])]
    assert store.data_flow("today")["lead"] == {"total": 3, "ALLOW": 1, "TRANSFORM": 0, "ESCALATE": 1, "DENY": 1, "carried": 1}


def test_destinations_compare_class_then_and_registration_now(rows, policy):
    # 판정 당시 분류(그 호출의 가장 바깥 분류)와 지금 정책 등록을 나란히. 사내로 분류된 곳은 빼고, 기밀 보유 중 허용이 많은 순
    cfg = {"destination_policy": {"status": "AVAILABLE", "value": {"allow": ["partner.test"], "deny": ["Evil.test"]}}}
    policy([version(3, "ent-3", **cfg)], [apply(1, 3, 0)])
    rows += [row(domains=["partner.test"], classes=["UNKNOWN"], **CONF), row(domains=["partner.test"], classes=["UNKNOWN"], **CONF),
             deny(domains=["evil.test"], classes=["EXTERNAL"]), deny(domains=["evil.test"], classes=["EXTERNAL"], **CONF),
             row(domains=["new.test"], classes=["EXTERNAL"]), row(domains=["in.test"], classes=["INTERNAL"])]
    d = {x["domain"]: x for x in store.data_flow("today")["destinations"]}
    assert list(d) == ["partner.test", "evil.test", "new.test"]
    assert (d["partner.test"]["was"], d["partner.test"]["now"]) == ("UNKNOWN", "allow")   # 그 뒤 등록된 외부로 등록됨
    assert (d["evil.test"]["now"], d["new.test"]["now"]) == ("deny", None)
    assert {k: d["evil.test"][k] for k in ("calls", "allowed", "stopped", "sensitive_allowed")} == {
        "calls": 2, "allowed": 0, "stopped": 2, "sensitive_allowed": 0}
    assert d["partner.test"]["sensitive_allowed"] == 2 and d["partner.test"]["last"] == rows[1]["decided_at"]


def test_dest_top_filter_matches_grid_cell_and_outside(rows):
    # 칸을 누르면 같은 기준(가장 바깥 분류)으로 거른다. outside = 외부 + 분류 모름 (맨 위 요약)
    rows += [a := deny(domains=["a.test", "b.test"], classes=["UNKNOWN", "EXTERNAL"], **CONF),
             b := escalate(domains=["u.test"], classes=["UNKNOWN"], **CONF), deny(domains=["i.test"], classes=["INTERNAL"])]
    ids = lambda **kw: sorted(r["decision_id"] for r in store.list_decisions("today", decision=None, **kw)["items"])
    assert ids(dest_top="EXTERNAL") == [a["decision_id"]] and ids(dest_top="UNKNOWN") == [b["decision_id"]]
    assert ids(dest_top="outside", held="sensitive") == sorted([a["decision_id"], b["decision_id"]])
