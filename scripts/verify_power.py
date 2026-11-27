#!/usr/bin/env python3
"""夜间临时供电场景核验（仅用标准库，对运行中的服务执行）。

用法：
  python scripts/verify_power.py [BASE_URL]
默认 BASE_URL=http://127.0.0.1:8010

覆盖：
  1. 算例比较数值（独立 9kW/台、集中 18>16、错峰 10/14/10）
  2. 独立方案可并行启动；集中方案须错峰
  3. 两机并发申请启动：瞬时峰值 / 启动顺序核验
  4. 切换电源：旧源断开回执 → 新连接验收；断开回执丢失不得双接
  5. 照明支路故障 → 主任务供电受限 + 恢复前必须重新确认支路
  6. 启动中取消释放峰值占用
  7. 旧事务回执晚到判 stale、重复回执幂等；一条支路最多一个已确认电源
"""
import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8010"
PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  \033[32m✓\033[0m {name}")
    else:
        FAIL += 1
        print(f"  \033[31m✗ {name} {detail}\033[0m")


def req(method, path, token=None, body=None):
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    r.add_header("Content-Type", "application/json")
    if token:
        r.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}


def login(u):
    st, d = req("POST", "/api/auth/login", body={"username": u, "password": "test1234"})
    assert st == 200, (u, st, d)
    return d["token"]


def overview(tok):
    st, d = req("GET", "/api/power/overview", tok)
    assert st == 200, d
    return d


def plan_of(ov, strategy):
    return next(p for p in ov["plans"] if p["strategy"] == strategy)


def task_of(plan, seq=None, kind=None):
    return next(
        t for t in plan["tasks"]
        if (seq is None or t["seq"] == seq) and (kind is None or t["kind"] == kind)
    )


def main():
    td = login("dispatcher")
    te = login("electrician")
    tf = login("field")
    tc = login("crew")

    print("== 0. 重置演示数据 ==")
    check("重置成功", req("POST", "/api/admin/reset-demo", td)[0] == 200)
    td, te, tf, tc = login("dispatcher"), login("electrician"), login("field"), login("crew")

    print("== 1. 题目算例：独立 vs 集中 ==")
    ex = req("GET", "/api/power/comparison", td)[1]
    ind, cen = ex["independent"], ex["centralized"]
    check("独立每台峰值 9kW（8 启动 + 1 照明）", ind["per_source_peak_kw"] == 9.0)
    check("独立每台稳态 5kW（4 + 1）", ind["per_source_stable_kw"] == 5.0)
    check("独立可并行启动、在役 2 台", ind["parallel_start"] is True and ind["sources_in_service"] == 2)
    check("集中同时启动 18kW 超过 16kW", cen["simultaneous_peak_kw"] == 18.0 and cen["simultaneous_allowed"] is False)
    check("集中先启峰值 10kW、次台峰值 14kW、稳态 10kW",
          cen["first_start_peak_kw"] == 10.0 and cen["second_start_peak_kw"] == 14.0 and cen["stable_total_kw"] == 10.0)
    check("集中在役 1 台 + 备用 1 台，需等待 60s",
          cen["sources_in_service"] == 1 and cen["spare_sources"] == 1 and cen["startup_wait_seconds"] == 60)

    print("== 2. 种子态势：独立并行、集中已错峰起步 ==")
    ov = overview(td)
    ind = plan_of(ov, "independent")
    check("独立方案已送电且两台机均在启动",
          ind["status"] == "active" and all(t["status"] == "starting" for t in ind["tasks"] if t["kind"] == "machine"))
    loads = {s["code"]: s["load_kw"] for s in ov["sources"]}
    check("GEN-01/02 各带 9kW 瞬时", loads["GEN-01"] == 9.0 and loads["GEN-02"] == 9.0)
    cen = plan_of(ov, "centralized")
    check("集中先启机稳态、第二台待启动",
          task_of(cen, seq=1)["status"] == "running" and task_of(cen, seq=2)["status"] == "queued")

    print("== 3. 集中错峰启动：先启稳定后再启，瞬时峰值核验 ==")
    m2 = task_of(cen, seq=2)
    st, d = req("POST", f"/api/power/tasks/{m2['id']}/startup", te)
    check("启动许可同时核对当前连接与瞬时功率（6+8=14≤16）",
          st == 200 and d.get("peak_kw") == 14.0 and d.get("rated_kw") == 16.0, str(d))
    req("POST", "/api/power/advance", te, {"seconds": 90})
    ov = overview(td)
    cen = plan_of(ov, "centralized")
    g3 = next(s for s in ov["sources"] if s["code"] == "GEN-03")
    check("错峰结束后两台机稳态，主电源负载 10kW",
          task_of(cen, seq=2)["status"] == "running" and g3["load_kw"] == 10.0, str(g3["load_kw"]))

    print("== 4. 切换电源：旧源断开→新连接验收，断开丢失不得双接 ==")
    ov = overview(td)
    ind = plan_of(ov, "independent")
    for t in ind["tasks"]:
        if t["kind"] == "machine" and t["status"] in ("starting", "running"):
            req("POST", f"/api/power/tasks/{t['id']}/stop", te, {"reason": "切换前停机"})
    ov = overview(td)
    ind = plan_of(ov, "independent")
    branch = task_of(ind, kind="machine")["branches"][0]
    gen4 = next(s for s in ov["sources"] if s["code"] == "GEN-04")
    st, d = req("POST", f"/api/power/branches/{branch['branch_id']}/switch", te, {"new_source_id": gen4["id"]})
    check("切换生成旧源断开 + 新连接两张工单", st == 200 and d.get("disconnect_order") and d.get("connect_order"))
    d_no, c_no = d["disconnect_order"], d["connect_order"]
    orders = req("GET", "/api/power/orders", te)[1]["orders"]
    disc = next(o for o in orders if o["order_no"] == d_no)
    conn = next(o for o in orders if o["order_no"] == c_no)
    st, d = req("POST", f"/api/power/orders/{conn['id']}/confirm", te, {})
    check("旧源断开回执未取得时，拒绝确认新连接", st == 409, str(d))
    st, d = req("POST", f"/api/power/orders/{disc['id']}/respond", te, {"result": "loss"})
    check("模拟断开回执丢失 → loss", st == 200 and d.get("disposition") == "loss", str(d))
    st, d = req("POST", f"/api/power/orders/{conn['id']}/confirm", te, {})
    check("断开未知时仍拒绝新连接（不双接电源）", st == 409 and "未知" in d.get("detail", {}).get("message", ""), str(d))
    req("POST", f"/api/power/branches/{branch['branch_id']}/resolve-unknown", te, {"old_source_confirmed_off": True})
    st, d = req("POST", f"/api/power/orders/{conn['id']}/confirm", te, {})
    check("复核旧源已断后才可确认新连接", st == 200, str(d))
    ov = overview(td)
    br = next(b for b in ov["branches"] if b["id"] == branch["branch_id"])
    check("支路已切换到 GEN-04 且只有一个已确认电源", br["connected"] and br["source_id"] == gen4["id"])
    check("全部已接通支路均只有一个 source_id",
          all(b["source_id"] is not None for b in ov["branches"] if b["connected"]))

    print("== 5. 照明支路故障 → 主任务供电受限；恢复须重新确认支路 ==")
    ov = overview(td)
    ind = plan_of(ov, "independent")
    light = task_of(ind, kind="lighting")
    lid = light["id"]
    bid = light["branches"][0]["branch_id"]
    permit = next(p for p in req("GET", "/api/board", td)[1]["permits"] if p["code"] == "YG-2026-101")
    check("故障前主任务不受供电限制", permit["power"]["power_hold"] is False)
    st, d = req("POST", f"/api/power/branches/{bid}/fault", te, {"note": "照明支路熔断器熔断"})
    check("照明支路故障登记并识别照明影响", st == 200 and d.get("lighting_impact") is True, str(d))
    permit = next(p for p in req("GET", "/api/board", td)[1]["permits"] if p["id"] == permit["id"])
    check("主任务进入供电无法确认（power_hold）", permit["power"]["power_hold"] is True and permit["can_check_in"] is False)
    st, d = req("POST", f"/api/crew/permits/{permit['id']}/check-in", tc, {})
    check("供电受限时签到被 409 拒绝并标注 power_hold", st == 409 and d.get("detail", {}).get("power_hold") is True, str(d))

    faults = overview(td)["faults"]
    active = next(f for f in faults if f["status"] == "active")
    st, d = req("POST", f"/api/power/faults/{active['id']}/clear", te)
    check("故障排除要求重新接线送电", st == 200 and d.get("requires_reconnect") is True)
    st, _ = req("POST", f"/api/power/tasks/{lid}/resume", te)
    check("仅“电源恢复”不足以恢复停工任务（支路仍隔离）", st == 409)
    permit = next(p for p in req("GET", "/api/board", td)[1]["permits"] if p["id"] == permit["id"])
    check("主任务仍处于供电受限", permit["power"]["power_hold"] is True)
    orders = req("GET", "/api/power/orders", te)[1]["orders"]
    pending = [o for o in orders if o["branch_id"] == bid and o["kind"] == "connect" and o["status"] == "pending"]
    check("故障排除后生成重新接线送电工单", bool(pending))
    if pending:
        st, _ = req("POST", f"/api/power/orders/{pending[-1]['id']}/confirm", te, {})
        check("电工重新接线送电成功", st == 200)
    st, d = req("POST", f"/api/power/tasks/{lid}/resume", te)
    check("重新确认支路后照明任务恢复运行", st == 200 and d.get("status") == "running", str(d))
    st, d = req("POST", f"/api/power/permits/{permit['id']}/confirm-power-ready", tf)
    check("重新确认供电后解除主任务限制", st == 200)
    permit = next(p for p in req("GET", "/api/board", td)[1]["permits"] if p["id"] == permit["id"])
    check("主任务 power_hold 归零", permit["power"]["power_hold"] is False)

    print("== 6. 启动中取消释放峰值占用 ==")
    req("POST", "/api/admin/reset-demo", td)
    td, te = login("dispatcher"), login("electrician")
    cen = plan_of(overview(td), "centralized")
    m2 = task_of(cen, seq=2)
    req("POST", f"/api/power/tasks/{m2['id']}/startup", te)
    st, d = req("POST", f"/api/power/tasks/{m2['id']}/cancel-startup", te, {"reason": "现场取消启动"})
    check("启动中取消成功", st == 200)
    ov = overview(td)
    g3 = next(s for s in ov["sources"] if s["code"] == "GEN-03")
    check("取消后启动峰值占用释放（主电源回到 6kW）", g3["load_kw"] == 6.0, str(g3["load_kw"]))
    st, d = req("POST", f"/api/power/tasks/{m2['id']}/resume", te)
    check("恢复任务须重新确认支路后进入待启动", st == 200 and d.get("status") == "queued")

    print("== 7. 旧事务回执晚到 stale / 重传 duplicate ==")
    ov = overview(td)
    plan = ov["plans"][0]
    orders = req("GET", "/api/power/orders", te)[1]["orders"]
    done = [o for o in orders if o["plan_id"] == plan["id"] and o["status"] == "done"]
    rcpt = next(r for r in overview(td)["receipts"] if r["order_id"] == done[0]["id"])
    st, d = req("POST", f"/api/power/receipts/{rcpt['id']}/retransmit", te)
    check("同一回执重传判 duplicate", d.get("disposition") == "duplicate", str(d))
    before = next(b for b in overview(td)["branches"] if b["id"] == rcpt["branch_id"])
    st, d = req("POST", "/api/power/receipts", te,
                {"order_id": done[0]["id"], "action": "connect", "result": "confirmed",
                 "receipt_no": "SW-LATE-OLD-001", "note": "旧事务回执晚到"})
    check("旧事务回执判 stale", d.get("disposition") == "stale", str(d))
    after = next(b for b in overview(td)["branches"] if b["id"] == rcpt["branch_id"])
    check("旧回执不改变支路状态/电源",
          after["status"] == before["status"] and after["source_id"] == before["source_id"])

    print(f"\n结果：{PASS} 通过，{FAIL} 失败")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
