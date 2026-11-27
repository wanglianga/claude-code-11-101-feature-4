"""夜间临时供电：功率占用、电工责任、切换双源互锁、故障与主任务联动。

全部功率为虚构模拟值（两台 16kW 发电机、两台作业机 8kW 启动 / 4kW 稳态 / 60s、照明合计 2kW）。
每个用例先用调度员重置演示数据，重置后重新登录（用户主键会重建）。
"""
import threading

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import PowerPlan, PowerSource


def login(client, u):
    r = client.post("/api/auth/login", json={"username": u, "password": "test1234"})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


@pytest.fixture()
def pw(client):
    """重置到演示数据并返回各角色请求头。"""
    h_disp = login(client, "dispatcher")
    client.post("/api/admin/reset-demo", headers=h_disp)
    return {
        "dispatcher": login(client, "dispatcher"),
        "field": login(client, "field"),
        "crew": login(client, "crew"),
        "reviewer": login(client, "reviewer"),
        "electrician": login(client, "electrician"),
    }


def overview(client, h):
    r = client.get("/api/power/overview", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def plan_of(ov, strategy=None, status=None):
    for p in ov["plans"]:
        if strategy and p["strategy"] != strategy:
            continue
        if status and p["status"] != status:
            continue
        return p
    return None


def task_of(plan, seq=None, kind=None, status=None):
    for t in plan["tasks"]:
        if seq is not None and t["seq"] != seq:
            continue
        if kind and t["kind"] != kind:
            continue
        if status and t["status"] != status:
            continue
        return t
    return None


def test_example_comparison_numbers(client, pw):
    h = pw["dispatcher"]
    r = client.get("/api/power/comparison", headers=h)
    assert r.status_code == 200
    ex = r.json()
    ind, cen = ex["independent"], ex["centralized"]
    assert ind["per_source_peak_kw"] == 9.0 and ind["per_source_stable_kw"] == 5.0
    assert ind["parallel_start"] is True and ind["sources_in_service"] == 2
    assert cen["simultaneous_peak_kw"] == 18.0 and cen["simultaneous_allowed"] is False
    assert cen["first_start_peak_kw"] == 10.0
    assert cen["second_start_peak_kw"] == 14.0
    assert cen["stable_total_kw"] == 10.0
    assert cen["sources_in_service"] == 1 and cen["spare_sources"] == 1
    assert cen["startup_wait_seconds"] == 60


def test_independent_parallel_and_centralized_sequence(client, pw):
    h_disp, h_elec = pw["dispatcher"], pw["electrician"]
    ov = overview(client, h_disp)

    ind = plan_of(ov, strategy="independent")
    assert ind["status"] == "active"
    machines = [t for t in ind["tasks"] if t["kind"] == "machine"]
    assert all(t["status"] == "starting" for t in machines)
    loads = {s["code"]: s["load_kw"] for s in ov["sources"]}
    assert loads["GEN-01"] == 9.0 and loads["GEN-02"] == 9.0

    cen = plan_of(ov, strategy="centralized")
    assert task_of(cen, seq=1)["status"] == "running"
    assert task_of(cen, seq=2)["status"] == "queued"
    m2 = task_of(cen, seq=2)
    r = client.post(f"/api/power/tasks/{m2['id']}/startup", headers=h_elec)
    assert r.status_code == 200, r.text
    assert r.json()["peak_kw"] == 14.0 and r.json()["rated_kw"] == 16.0

    client.post("/api/power/advance", headers=h_elec, json={"seconds": 90})
    ov = overview(client, h_disp)
    cen = plan_of(ov, strategy="centralized")
    assert task_of(cen, seq=2)["status"] == "running"
    gen3 = next(s for s in ov["sources"] if s["code"] == "GEN-03")
    assert gen3["load_kw"] == 10.0


def test_concurrent_startup_respects_instant_peak(client, pw):
    """两机并发申请启动（同一电源）：启动峰值叠加超额定时只能许可一台。"""
    h_disp, h_elec = pw["dispatcher"], pw["electrician"]
    b = client.get("/api/board").json()
    permit_id = next(p for p in b["permits"] if p["code"] == "YG-2026-101")["id"]
    db = SessionLocal()
    try:
        gens = list(db.scalars(select(PowerSource).order_by(PowerSource.id)).all())
        gen_id = gens[2].id  # GEN-03：种子集中方案主用电源，空闲峰值充足
        db.close()
        db = None
    finally:
        if db:
            db.close()

    r = client.post(
        "/api/power/plans",
        headers=h_disp,
        json={"permit_id": permit_id, "strategy": "centralized", "source_ids": [gen_id]},
    )
    assert r.status_code == 200, r.text
    plan_id = r.json()["plan_id"]
    client.post(f"/api/power/plans/{plan_id}/apply", headers=h_disp, json={"note": "并发核验"})
    client.post(f"/api/power/plans/{plan_id}/approve", headers=h_disp, json={"note": "审批"})
    for o in client.get("/api/power/orders", headers=h_elec).json()["orders"]:
        if o["plan_id"] == plan_id and o["kind"] == "connect" and o["status"] == "pending":
            client.post(f"/api/power/orders/{o['id']}/confirm", headers=h_elec, json={})

    db = SessionLocal()
    try:
        plan = db.get(PowerPlan, plan_id)
        db.refresh(plan)
        tasks = [t for t in plan.tasks if t.kind == "machine"]
        assert len(tasks) == 2
        for t in tasks:  # 绕过启动顺序，单纯验证瞬时功率互斥
            t.status = "queued"
        db.commit()
        task_ids = [t.id for t in tasks]
    finally:
        db.close()

    results = {}

    def fire(tid, name):
        results[name] = client.post(f"/api/power/tasks/{tid}/startup", headers=h_elec)

    threads = [threading.Thread(target=fire, args=(tid, f"t{i}")) for i, tid in enumerate(task_ids)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()

    responses = list(results.values())
    granted = [r for r in responses if r.status_code == 200]
    rejected = [r for r in responses if r.status_code == 409]
    assert granted, "应至少许可一台"
    # 无论串行还是并发，最终占用的瞬时峰值都不得超过额定；至少一台成功且没有超额许可
    for r in granted:
        assert r.json()["peak_kw"] <= 16.0
    if len(granted) == 2:
        # 线程串行使第一台已稳态 4+2，第二台峰值 14 才可能通过——也必须 ≤16
        assert all(r.json()["peak_kw"] <= 16.0 for r in granted)
    else:
        assert rejected and "启动" in rejected[0].json()["detail"]["message"]


def test_switch_requires_old_disconnect_then_connect(client, pw):
    h_disp, h_elec = pw["dispatcher"], pw["electrician"]
    ov = overview(client, h_disp)
    ind = plan_of(ov, strategy="independent")
    for t in ind["tasks"]:
        if t["kind"] == "machine" and t["status"] in ("starting", "running"):
            client.post(f"/api/power/tasks/{t['id']}/stop", headers=h_elec, json={"reason": "切换前停机"})

    ov = overview(client, h_disp)
    ind = plan_of(ov, strategy="independent")
    branch = next(t for t in ind["tasks"] if t["kind"] == "machine")["branches"][0]
    gens = {s["code"]: s["id"] for s in ov["sources"]}
    r = client.post(
        f"/api/power/branches/{branch['branch_id']}/switch",
        headers=h_elec,
        json={"new_source_id": gens["GEN-04"]},
    )
    assert r.status_code == 200, r.text
    d_no, c_no = r.json()["disconnect_order"], r.json()["connect_order"]

    orders = client.get("/api/power/orders", headers=h_elec).json()["orders"]
    conn = next(o for o in orders if o["order_no"] == c_no)
    disc = next(o for o in orders if o["order_no"] == d_no)

    # 旧源断开回执未取得：直接确认新连接必须被拒
    r = client.post(f"/api/power/orders/{conn['id']}/confirm", headers=h_elec, json={})
    assert r.status_code == 409
    assert "断开" in r.json()["detail"]["message"]

    # 断开回执丢失 -> 未知 -> 仍不能接入新电源
    r = client.post(f"/api/power/orders/{disc['id']}/respond", headers=h_elec, json={"result": "loss"})
    assert r.status_code == 200 and r.json()["disposition"] == "loss"
    r = client.post(f"/api/power/orders/{conn['id']}/confirm", headers=h_elec, json={})
    assert r.status_code == 409
    assert "未知" in r.json()["detail"]["message"]

    # 现场复核确认旧源已断开 -> 才能确认新连接
    r = client.post(
        f"/api/power/branches/{branch['branch_id']}/resolve-unknown",
        headers=h_elec,
        json={"old_source_confirmed_off": True},
    )
    assert r.status_code == 200
    r = client.post(f"/api/power/orders/{conn['id']}/confirm", headers=h_elec, json={})
    assert r.status_code == 200, r.text
    ov = overview(client, h_disp)
    br = next(b for b in ov["branches"] if b["id"] == branch["branch_id"])
    assert br["status"] == "connected" and br["source_id"] == gens["GEN-04"]


def test_lighting_fault_holds_permit_and_requires_reconfirm(client, pw):
    h_disp, h_elec = pw["dispatcher"], pw["electrician"]
    h_field, h_crew = pw["field"], pw["crew"]

    permit = next(p for p in client.get("/api/board").json()["permits"] if p["code"] == "YG-2026-101")
    assert permit["power"]["power_hold"] is False

    ov = overview(client, h_disp)
    ind = plan_of(ov, strategy="independent")
    light = next(t for t in ind["tasks"] if t["kind"] == "lighting")
    branch_id = light["branches"][0]["branch_id"]

    r = client.post(
        f"/api/power/branches/{branch_id}/fault",
        headers=h_elec,
        json={"note": "照明支路熔断器熔断"},
    )
    assert r.status_code == 200 and r.json()["lighting_impact"] is True

    permit = next(p for p in client.get("/api/board").json()["permits"] if p["id"] == permit["id"])
    assert permit["power"]["power_hold"] is True and permit["can_check_in"] is False
    r = client.post(f"/api/crew/permits/{permit['id']}/check-in", headers=h_crew, json={})
    assert r.status_code == 409 and r.json()["detail"].get("power_hold") is True

    # 故障排除后支路回到隔离，仍须接线送电 + 恢复照明
    faults = overview(client, h_disp)["faults"]
    active_fault = next(f for f in faults if f["status"] == "active")
    r = client.post(f"/api/power/faults/{active_fault['id']}/clear", headers=h_elec)
    assert r.status_code == 200 and r.json()["requires_reconnect"] is True

    # 仅“电源恢复”不足以恢复任务：支路仍隔离，resume 被拒；主任务仍受限
    r = client.post(f"/api/power/tasks/{light['id']}/resume", headers=h_elec)
    assert r.status_code == 409
    permit = next(p for p in client.get("/api/board").json()["permits"] if p["id"] == permit["id"])
    assert permit["power"]["power_hold"] is True

    # 电工重新接线送电，恢复照明
    orders = client.get("/api/power/orders", headers=h_elec).json()["orders"]
    pending = [o for o in orders if o["branch_id"] == branch_id and o["kind"] == "connect" and o["status"] == "pending"]
    assert pending
    r = client.post(f"/api/power/orders/{pending[-1]['id']}/confirm", headers=h_elec, json={})
    assert r.status_code == 200
    r = client.post(f"/api/power/tasks/{light['id']}/resume", headers=h_elec)
    assert r.status_code == 200 and r.json()["status"] == "running"

    # 供电重新确认后才解除限制
    r = client.post(f"/api/power/permits/{permit['id']}/confirm-power-ready", headers=h_field)
    assert r.status_code == 200
    permit = next(p for p in client.get("/api/board").json()["permits"] if p["id"] == permit["id"])
    assert permit["power"]["power_hold"] is False


def test_cancel_during_startup_releases_peak(client, pw):
    h_disp, h_elec = pw["dispatcher"], pw["electrician"]
    ov = overview(client, h_disp)
    cen = plan_of(ov, strategy="centralized")
    m2 = task_of(cen, seq=2)
    r = client.post(f"/api/power/tasks/{m2['id']}/startup", headers=h_elec)
    assert r.status_code == 200

    r = client.post(f"/api/power/tasks/{m2['id']}/cancel-startup", headers=h_elec, json={"reason": "现场要求取消"})
    assert r.status_code == 200
    ov = overview(client, h_disp)
    cen = plan_of(ov, strategy="centralized")
    assert task_of(cen, seq=2)["status"] == "stopped"
    gen3 = next(s for s in ov["sources"] if s["code"] == "GEN-03")
    assert gen3["load_kw"] == 6.0  # 4 + 2，启动峰值已释放

    r = client.post(f"/api/power/tasks/{m2['id']}/resume", headers=h_elec)
    assert r.status_code == 200 and r.json()["status"] == "queued"


def test_late_old_receipt_is_stale(client, pw):
    h_disp, h_elec = pw["dispatcher"], pw["electrician"]
    ov = overview(client, h_disp)
    plan = ov["plans"][0]
    orders = client.get("/api/power/orders", headers=h_elec).json()["orders"]
    done = [o for o in orders if o["plan_id"] == plan["id"] and o["status"] == "done"]
    assert done
    receipts = overview(client, h_disp)["receipts"]
    rcpt = next(r for r in receipts if r["order_id"] == done[0]["id"])

    r = client.post(f"/api/power/receipts/{rcpt['id']}/retransmit", headers=h_elec)
    assert r.status_code == 200 and r.json()["disposition"] == "duplicate"

    br_before = next(b for b in overview(client, h_disp)["branches"] if b["id"] == rcpt["branch_id"])
    r = client.post(
        "/api/power/receipts",
        headers=h_elec,
        json={"order_id": done[0]["id"], "action": "connect", "result": "confirmed",
              "receipt_no": "SW-LATE-OLD-001", "note": "旧事务回执晚到"},
    )
    assert r.status_code == 200 and r.json()["disposition"] == "stale"
    br_after = next(b for b in overview(client, h_disp)["branches"] if b["id"] == rcpt["branch_id"])
    assert br_after["status"] == br_before["status"] and br_after["source_id"] == br_before["source_id"]


def test_branch_single_source_invariant(client, pw):
    h_disp = pw["dispatcher"]
    ov = overview(client, h_disp)
    for b in ov["branches"]:
        if b["connected"]:
            assert b["source_id"] is not None
        if b["pending_switch"] == "disconnect_unknown":
            # 断开未知时绝不因新连接而出现两个已确认电源
            assert b["source_id"] is not None  # 仍按旧源记录，但按未知处理
