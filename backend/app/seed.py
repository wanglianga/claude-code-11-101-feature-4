"""初始化虚构模拟资料：账号、道路、入口、班组、A/B/C 申请。

用法：
  python -m app.seed          # 幂等初始化（已有账号则跳过）
  python -m app.seed --reset  # 清空并重建全部数据
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta

from sqlalchemy import select

from .db import Base, SessionLocal, engine
from .models import Entrance, Permit, PowerSource, Road, Team, User, Worker
from .security import hash_password

PASSWORD = "test1234"


def seed_baseline(db) -> dict:
    # ---------------- 用户
    users_spec = [
        ("dispatcher", "调度员·周敏", "dispatcher", None),
        ("field", "现场员·石磊", "field", None),
        ("crew", "班组长·王强", "crew", 1),   # team 一班 id 通常为 1
        ("crew3", "班组长·陈丽", "crew", 2),
        ("reviewer", "复核员·郑衡", "reviewer", None),
        ("electrician", "现场电工·罗成", "electrician", None),
    ]

    # ---------------- 道路
    road = Road(
        code="G99-XN",
        name="云岭高速（虚构模拟路段）",
        direction="云州 → 北岭（东行单向）",
        length_m=6000,
        lane_count=3,
    )
    db.add(road)
    db.flush()

    entrances_spec = [
        ("E01", "青溪互通入口", 800),
        ("E02", "石门坳入口", 1820),   # 题眼：精确策略不纳入、百米外包纳入
        ("E03", "长坡停车区入口", 2100),
        ("E04", "大桥匝道入口", 2500),  # A/B 共享防护段内
        ("E05", "松林村入口", 2750),
        ("E06", "回龙入口", 3020),
        ("E07", "竹箐入口", 4050),
    ]
    for code, name, m in entrances_spec:
        db.add(Entrance(road_id=road.id, code=code, name=name, chainage_m=m, kind="入口"))

    # ---------------- 班组与人员
    t1 = Team(name="云岭养护路桥一班", leader_name="王强", phone="13800000001")
    t2 = Team(name="云岭养护路桥三班", leader_name="陈丽", phone="13800000003")
    db.add_all([t1, t2])
    db.flush()

    workers_1 = ["张建国", "李铁柱", "赵海", "孙磊", "周涛", "吴鹏飞"]
    for i, name in enumerate(workers_1, 1):
        db.add(Worker(team_id=t1.id, name=name, badge_no=f"YQ10{i}", role_title="养护工"))
    workers_3 = ["林晓峰", "黄勇", "徐静", "马超"]
    for i, name in enumerate(workers_3, 1):
        db.add(Worker(team_id=t2.id, name=name, badge_no=f"YQ30{i}", role_title="养护工"))

    db.flush()

    for username, display, role, team_ref in users_spec:
        team_id = None
        if team_ref == 1:
            team_id = t1.id
        elif team_ref == 2:
            team_id = t2.id
        db.add(
            User(
                username=username,
                password_hash=hash_password(PASSWORD),
                display_name=display,
                role=role,
                team_id=team_id,
            )
        )

    now = datetime.now()
    start_today = now.replace(hour=8, minute=0, second=0, microsecond=0)
    end_today = now.replace(hour=19, minute=0, second=0, microsecond=0)
    tomorrow_start = start_today + timedelta(days=1)
    tomorrow_end = end_today + timedelta(days=1)

    permits_spec = [
        ("YG-2026-001", "K2+000–K2+400 第一车道路面病害处治（A）", 1, 2000, 2400,
         start_today, end_today, "precise", t1.id, "王强", "13800000001",
         "铣刨罩面，占用第一车道；按作业区前后各150m防护"),
        ("YG-2026-002", "K2+600–K2+900 第一车道标线补划（B）", 1, 2600, 2900,
         start_today, end_today, "precise", t1.id, "王强", "13800000001",
         "与 A 同车道相邻作业，防护区间重叠，需明确共享控制引用"),
        ("YG-2026-003", "K3+800–K4+200 第三车道护栏更换（C）", 3, 3800, 4200,
         start_today, end_today, "precise", t2.id, "陈丽", "13800000003",
         "并行的第三车道任务，位置与 A/B 不重叠，演示多任务同时占路"),
        ("YG-2026-004", "K1+900–K2+200 第三车道绿化修剪（D·冲突样例）", 3, 1900, 2200,
         tomorrow_start, tomorrow_end, "unit100", t2.id, "陈丽", "13800000003",
         "与 A 作业区间重叠且位于不同车道，批准时必须因“同一位置最多封闭一条”被拦截"),
    ]
    dispatcher = db.scalar(select(User).where(User.username == "dispatcher"))
    for code, title, lane, ws, we, ws_at, we_at, strategy, team_id, contact, phone, note in permits_spec:
        db.add(
            Permit(
                code=code,
                title=title,
                road_id=road.id,
                lane_no=lane,
                work_start_m=ws,
                work_end_m=we,
                work_start_at=ws_at,
                work_end_at=we_at,
                strategy=strategy,
                padding_m=150,
                team_id=team_id,
                contact_name=contact,
                contact_phone=phone,
                status="submitted",
                submit_note=note,
                created_by=dispatcher.id if dispatcher else None,
            )
        )

    db.commit()
    return {"road_id": road.id}


def seed_power(db) -> None:
    """虚构电源：4 台 16kW 发电机（两台用于独立，两台用于集中/备用）。"""
    specs = [
        ("GEN-01", "发电机 01（16kW 虚构）", 16.0),
        ("GEN-02", "发电机 02（16kW 虚构）", 16.0),
        ("GEN-03", "发电机 03（16kW 虚构）", 16.0),
        ("GEN-04", "发电机 04（16kW 备用·虚构）", 16.0),
    ]
    for code, name, kw in specs:
        db.add(PowerSource(code=code, name=name, kind="generator", rated_kw=kw, status="available"))
    db.commit()


def stage_demo_power(db) -> None:
    """夜间临时供电演示：独立双电源与集中供电两套方案，均推进到“已送电”。

    使用两份专用夜间许可（不与 A/B/C/D 的审批状态耦合），
    独立方案两台机并发启动；集中方案先启一台稳态、第二台待启动，供现场演示错峰。
    """
    from .services.workflow import approve_permit
    from .services.power import approve_plan, build_plan, confirm_connect, request_startup

    dispatcher = db.scalar(select(User).where(User.username == "dispatcher"))
    electrician = db.scalar(select(User).where(User.username == "electrician"))
    t1 = db.scalar(select(Team).order_by(Team.id))
    road = db.scalar(select(Road).order_by(Road.id))
    gens = list(db.scalars(select(PowerSource).order_by(PowerSource.id)).all())
    if not (dispatcher and electrician and t1 and road and len(gens) >= 4):
        return

    now = datetime.now()
    tonight_start = now.replace(hour=20, minute=0, second=0, microsecond=0)
    tonight_end = tonight_start + timedelta(hours=5)
    night_specs = [
        ("YG-2026-101", "K4+500–K4+650 第二车道夜间坑槽修补（独立双电源）", 2, 4500, 4650),
        ("YG-2026-102", "K5+200–K5+450 第二车道夜间标线恢复（集中供电）", 2, 5200, 5450),
    ]
    permits = {}
    for code, title, lane, ws, we in night_specs:
        p = db.scalar(select(Permit).where(Permit.code == code))
        if p is None:
            p = Permit(
                code=code, title=title, road_id=road.id, lane_no=lane,
                work_start_m=ws, work_end_m=we,
                work_start_at=tonight_start, work_end_at=tonight_end,
                strategy="precise", padding_m=150, team_id=t1.id,
                contact_name=t1.leader_name, contact_phone=t1.phone,
                status="submitted", submit_note="夜间养护临时用电任务（虚构）",
                created_by=dispatcher.id,
            )
            db.add(p)
            db.flush()
        if p.status == "submitted":
            approve_permit(db, p, dispatcher)
        permits[code] = p
    a = permits["YG-2026-101"]
    b = permits["YG-2026-102"]

    # —— 独立方案：GEN-01 / GEN-02 各带一台作业机 + 1kW 照明
    plan_a = build_plan(
        db, permit=a, strategy="independent",
        name=f"{a.code} 独立双电源（夜间坑槽修补）",
        source_ids=[gens[0].id, gens[1].id],
    )
    approve_plan(db, plan_a, dispatcher, "独立方式：两台发电机各带一台作业机")
    for order in list(plan_a.worker_orders):
        confirm_connect(db, order, electrician)
    db.refresh(plan_a)
    for task in plan_a.tasks:
        if task.kind == "machine":
            request_startup(db, task, electrician)  # 两台独立并发启动，均应许可

    # —— 集中方案：GEN-03 主用，GEN-04 备用
    plan_b = build_plan(
        db, permit=b, strategy="centralized",
        name=f"{b.code} 集中供电（一台在役·一台备用）",
        source_ids=[gens[2].id, gens[3].id],
    )
    approve_plan(db, plan_b, dispatcher, "集中方式：主用一台，另一台备用，须错峰启动")
    for order in list(plan_b.worker_orders):
        confirm_connect(db, order, electrician)
    db.refresh(plan_b)
    first = next(t for t in sorted(plan_b.tasks, key=lambda x: x.seq) if t.kind == "machine")
    request_startup(db, first, electrician)
    # 演示起点：先启的一台已稳定，作业机 2 处于待启动（用于现场错峰启动）
    first.status = "running"
    first.startup_at = None
    for su in first.startups:
        if su.status == "granted":
            su.status = "running"
    db.commit()


def stage_demo_c(db) -> None:
    """把 C 申请推进到“第三车道正在施工”，让首屏即可见实际封闭与在场人员。"""
    from .services.receipts import apply_receipt
    from .services.workflow import approve_permit, check_in

    dispatcher = db.scalar(select(User).where(User.username == "dispatcher"))
    crew3 = db.scalar(select(User).where(User.username == "crew3"))
    c = db.scalar(select(Permit).where(Permit.code == "YG-2026-003"))
    if c is None or c.status != "submitted":
        return
    approve_permit(db, c, dispatcher)
    db.refresh(c)
    rev = next(r for r in c.revisions if r.revision_no == c.current_revision)
    for item in rev.items:
        apply_receipt(
            db,
            permit_id=c.id,
            revision_no=c.current_revision,
            action="deploy",
            result="confirmed",
            receipt_no=f"SEED-C-{item.id}",
            item_id=item.id,
            device_id=item.device_id,
            source="seed",
            note="种子数据：布控已确认",
        )
    check_in(db, c, crew3, None)


def init_db(reset: bool = False, with_demo: bool = True) -> None:
    if reset:
        Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        exists = db.scalar(select(User).limit(1))
        if exists and not reset:
            print("seed skipped: data already exists")
            return
        seed_baseline(db)
        seed_power(db)
        if with_demo:
            stage_demo_c(db)
            stage_demo_power(db)
        print("seed done")
    finally:
        db.close()


if __name__ == "__main__":
    init_db(reset="--reset" in sys.argv)
