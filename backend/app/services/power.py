"""夜间临时供电领域规则（全部虚构功率与开关模拟器，不做真实电气设计推断）。

核心不变量：
1. 每个用电任务登记运行功率、启动功率、启动持续时间与依赖支路；
2. 支路同一时刻最多接一个“已确认”电源；计划接线 / 已隔离 / 现场已接通 / 故障 各自独立；
3. 启动命令必须同时核验“当前连接”和“瞬时功率”，不能把运行功率之和当作所有时刻负载；
4. 切换电源前必须先取得旧源断开回执与新连接验收回执；任一回执未知时不得把两个电源
   同时接在同一支路上；
5. 故障/断电后，已停工任务恢复前必须重新确认其依赖支路，不能仅凭“电源恢复”把所有工序
   改为可开；
6. 无法确认供电的照明/警示设施，对应主任务不得继续作为开工依据（permit.power_hold）。
"""
from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    DistributionBranch,
    Permit,
    PowerFault,
    PowerPlan,
    PowerSource,
    PowerStartup,
    PowerTask,
    PowerWorkOrder,
    SwitchReceipt,
    TaskBranch,
)

MACHINE = "machine"
LIGHTING = "lighting"

PLAN_STATUS_LABELS = {
    "proposed": "方案待申请",
    "applied": "临时供电申请已提交",
    "approved": "配电连接已审批·待电工接线送电",
    "active": "已送电",
    "suspended": "电力暂停",
    "completed": "已收工",
}

TASK_STATUS_LABELS = {
    "planned": "计划",
    "queued": "待启动",
    "starting": "启动中",
    "running": "稳态运行",
    "standby": "备用",
    "stopped": "已停工",
    "cancelled": "已取消",
}

BRANCH_STATUS_LABELS = {
    "planned": "计划接线",
    "isolated": "已隔离",
    "connected": "现场已接通",
    "fault": "故障",
    "offline": "停用",
}

SOURCE_STATUS_LABELS = {
    "available": "可用·未投运",
    "running": "在役运行",
    "making_safe": "拟断电",
    "offline": "已断电",
}

# 同一进程内的启动/切换串行化，避免两台机同时读到同一份剩余容量
_ASSET_LOCK = threading.RLock()

EPS = 1e-9


def now() -> datetime:
    return datetime.now()


def bad(message: str, **extra):
    raise HTTPException(status_code=409, detail={"message": message, **extra})


# ---------------------------------------------------------------- 示例算例

EXAMPLE = {
    "rated_kw": 16.0,
    "machines": [
        {"name": "作业机 1", "start_kw": 8.0, "run_kw": 4.0, "start_seconds": 60},
        {"name": "作业机 2", "start_kw": 8.0, "run_kw": 4.0, "start_seconds": 60},
    ],
    "lighting_total_kw": 2.0,
}


def example_comparison() -> dict:
    """题目算例：两台 16kW 发电机 vs 集中一台。"""
    m1, m2 = EXAMPLE["machines"]
    rated = EXAMPLE["rated_kw"]
    light_total = EXAMPLE["lighting_total_kw"]
    light_per = light_total / 2

    ind_peak_each = m1["start_kw"] + light_per
    ind_stable_each = m1["run_kw"] + light_per
    cen_both_peak = m1["start_kw"] + m2["start_kw"] + light_total
    cen_first_peak = m1["start_kw"] + light_total
    cen_second_peak = m1["run_kw"] + m2["start_kw"] + light_total
    cen_stable = m1["run_kw"] + m2["run_kw"] + light_total

    return {
        "rated_kw": rated,
        "machines": EXAMPLE["machines"],
        "lighting_total_kw": light_total,
        "independent": {
            "strategy": "independent",
            "sources_in_service": 2,
            "spare_sources": 0,
            "parallel_start": True,
            "startup_wait_seconds": 0,
            "per_source_peak_kw": ind_peak_each,
            "per_source_stable_kw": ind_stable_each,
            "peak_within_rating": ind_peak_each <= rated,
            "jobs": [
                {"machine": "作业机 1", "source": "发电机 1", "start_peak_kw": ind_peak_each,
                 "stable_kw": ind_stable_each, "start_wait_seconds": 0},
                {"machine": "作业机 2", "source": "发电机 2", "start_peak_kw": ind_peak_each,
                 "stable_kw": ind_stable_each, "start_wait_seconds": 0},
            ],
            "fault_impact": {
                "一台电源故障时停运": ["该电源带的作业机 1 台", "该电源带的照明 1 kW"],
                "另一台电源": "独立继续，另一台作业机与照明不受影响",
                "受影响作业数": 1,
            },
            "note": "独立方式可并行启动、故障影响较小；代价是多运行一台电源。",
        },
        "centralized": {
            "strategy": "centralized",
            "sources_in_service": 1,
            "spare_sources": 1,
            "parallel_start": False,
            "startup_wait_seconds": m1["start_seconds"],
            "simultaneous_peak_kw": cen_both_peak,
            "simultaneous_allowed": cen_both_peak <= rated,
            "first_start_peak_kw": cen_first_peak,
            "second_start_peak_kw": cen_second_peak,
            "stable_total_kw": cen_stable,
            "jobs": [
                {"machine": "先启作业机 1", "start_peak_kw": cen_first_peak, "stable_kw": m1["run_kw"] + light_total,
                 "start_wait_seconds": 0},
                {"machine": "稳定后再启作业机 2", "start_peak_kw": cen_second_peak, "stable_kw": cen_stable,
                 "start_wait_seconds": m1["start_seconds"]},
            ],
            "fault_impact": {
                "单源故障时停运": ["两台作业机同时停机", "全部照明 2 kW 熄灭"],
                "备用电源": "备用机需人工切换并重新确认支路，不能自动恢复为可开",
                "受影响作业数": 2,
            },
            "note": (
                f"集中方式节省在役电源，但两台同时启动 {cen_both_peak:g}kW > {rated:g}kW 必须错峰；"
                f"先启一台峰值 {cen_first_peak:g}kW，稳定后再启第二台峰值 {cen_second_peak:g}kW，"
                f"稳定后共 {cen_stable:g}kW。"
            ),
        },
    }


# ---------------------------------------------------------------- 查询辅助


def _plan_for_branch(db: Session, branch_id: int) -> PowerPlan | None:
    row = db.execute(
        select(PowerPlan.id)
        .join(PowerTask, PowerTask.plan_id == PowerPlan.id)
        .join(TaskBranch, TaskBranch.task_id == PowerTask.id)
        .where(TaskBranch.branch_id == branch_id)
        .limit(1)
    ).first()
    return db.get(PowerPlan, row[0]) if row else None


def _branches_of(db: Session, plan: PowerPlan) -> list[DistributionBranch]:
    ids = {tb.branch_id for t in plan.tasks for tb in t.branch_links}
    if not ids:
        return []
    return list(
        db.scalars(
            select(DistributionBranch)
            .where(DistributionBranch.id.in_(ids))
            .order_by(DistributionBranch.id)
        ).all()
    )


def _tasks_on_branch(db: Session, branch_id: int) -> list[PowerTask]:
    rows = db.scalars(
        select(PowerTask)
        .join(TaskBranch, TaskBranch.task_id == PowerTask.id)
        .where(TaskBranch.branch_id == branch_id)
    ).all()
    return list(rows)


def branch_connected(branch: DistributionBranch) -> bool:
    return (
        branch.status == "connected"
        and branch.source_id is not None
        and not branch.pending_switch
    )


def task_dependencies(db: Session, task: PowerTask) -> list[dict]:
    out = []
    for tb in task.branch_links:
        b = tb.branch
        out.append(
            {
                "branch_id": b.id,
                "branch_code": b.code,
                "branch_name": b.name,
                "branch_status": b.status,
                "branch_status_label": BRANCH_STATUS_LABELS.get(b.status, b.status),
                "source_id": b.source_id,
                "pending_switch": b.pending_switch,
                "connected": branch_connected(b),
            }
        )
    return out


def task_branches_ready(task: PowerTask) -> bool:
    if not task.branch_links:
        return False
    return all(branch_connected(tb.branch) for tb in task.branch_links)


def _common_source(task: PowerTask) -> int | None:
    ids = {tb.branch.source_id for tb in task.branch_links}
    if len(ids) == 1:
        return next(iter(ids))
    return None


def task_instant_kw(task: PowerTask, at: datetime | None = None) -> float:
    """某时刻该任务的瞬时功率（考虑启动窗口，而不是只看运行功率）。"""
    at = at or now()
    if task.status in ("cancelled",):
        return 0.0
    if not task_branches_ready(task):
        return 0.0
    if task.kind == LIGHTING:
        return task.run_kw if task.status in ("running", "queued", "starting") else 0.0
    if task.status == "running":
        return task.run_kw
    if task.status == "starting":
        if task.startup_at and at < task.startup_at + timedelta(seconds=task.start_seconds):
            return task.start_kw
        return task.run_kw
    return 0.0


def source_load_kw(db: Session, source: PowerSource, at: datetime | None = None) -> float:
    """电源当前瞬时负载：逐支路、逐任务按启动窗口计算，去重累加。"""
    at = at or now()
    branches = db.scalars(
        select(DistributionBranch).where(DistributionBranch.source_id == source.id)
    ).all()
    seen: set[int] = set()
    total = 0.0
    for b in branches:
        if not branch_connected(b):
            continue
        for task in _tasks_on_branch(db, b.id):
            if task.id in seen:
                continue
            seen.add(task.id)
            total += task_instant_kw(task, at)
    return round(total, 3)


def source_breakdown(db: Session, source: PowerSource, at: datetime | None = None) -> list[dict]:
    at = at or now()
    branches = db.scalars(
        select(DistributionBranch).where(DistributionBranch.source_id == source.id)
    ).all()
    out = []
    seen: set[int] = set()
    for b in branches:
        for task in _tasks_on_branch(db, b.id):
            if task.id in seen:
                continue
            seen.add(task.id)
            kw = task_instant_kw(task, at)
            out.append(
                {
                    "task_id": task.id,
                    "task_name": task.name,
                    "kind": task.kind,
                    "status": task.status,
                    "status_label": TASK_STATUS_LABELS.get(task.status, task.status),
                    "instant_kw": kw,
                    "stage": (
                        "启动峰值" if task.status == "starting" and kw == task.start_kw and task.start_kw != task.run_kw
                        else "稳态" if kw else "无电"
                    ),
                }
            )
    return out


# ---------------------------------------------------------------- 启动窗口推进


def advance_startups(db: Session, at: datetime | None = None) -> bool:
    """把启动窗口已结束的任务推进为稳态运行。返回是否发生变更。"""
    at = at or now()
    changed = False
    tasks = db.scalars(select(PowerTask).where(PowerTask.status == "starting")).all()
    for task in tasks:
        if not task.startup_at:
            continue
        if at >= task.startup_at + timedelta(seconds=task.start_seconds):
            task.status = "running"
            for su in task.startups:
                if su.status == "granted":
                    su.status = "running"
            changed = True
    if changed:
        db.commit()
    return changed


def _maybe_activate_plan(db: Session, plan: PowerPlan) -> None:
    branches = _branches_of(db, plan)
    if not branches:
        return
    if not all(branch_connected(b) for b in branches):
        return
    if plan.status not in ("approved", "suspended", "active"):
        return
    plan.status = "active"
    for task in plan.tasks:
        if task.kind == LIGHTING:
            # 仅首次送电时随送电点亮；故障/断电后停工（stopped）的照明必须显式恢复
            if task.status == "planned":
                task.status = "running"
        elif task.status == "planned":
            task.status = "queued"
    db.flush()


# ---------------------------------------------------------------- 方案构建


def _new_branch(db: Session, code: str, name: str) -> DistributionBranch:
    b = DistributionBranch(code=code, name=name, status="planned")
    db.add(b)
    db.flush()
    return b


def build_plan(
    db: Session,
    *,
    permit: Permit,
    strategy: str,
    name: str,
    source_ids: list[int] | None = None,
) -> PowerPlan:
    """按独立 / 集中策略生成用电任务、配电支路与目标电源（全部虚构）。"""
    if strategy not in ("independent", "centralized"):
        bad("供电策略只能是 independent / centralized")

    plan = PowerPlan(
        code=f"PW-{uuid.uuid4().hex[:8].upper()}",
        name=name,
        permit_id=permit.id,
        strategy=strategy,
        status="proposed",
    )
    db.add(plan)
    db.flush()

    sources = []
    if source_ids:
        sources = [db.get(PowerSource, i) for i in source_ids]
    else:
        sources = list(
            db.scalars(
                select(PowerSource)
                .where(PowerSource.kind == "generator", PowerSource.status.in_(("available", "running")))
                .order_by(PowerSource.id)
            ).all()
        )
    if strategy == "independent" and len(sources) < 2:
        bad("独立方式需要至少两台可用电源")
    if strategy == "centralized" and len(sources) < 1:
        bad("集中方式需要至少一台可用电源")
    sources = [s for s in sources if s]
    primary = sources[0]
    secondary = sources[1] if len(sources) > 1 else None

    def add_task(
        name: str, kind: str, run_kw: float, start_kw: float, start_seconds: float, seq: int,
        branch_specs: list[tuple[str, str, int]],
    ) -> PowerTask:
        task = PowerTask(
            plan_id=plan.id,
            permit_id=permit.id,
            name=name,
            kind=kind,
            run_kw=run_kw,
            start_kw=start_kw,
            start_seconds=start_seconds,
            status="planned",
            seq=seq,
        )
        db.add(task)
        db.flush()
        for code, bname, src_id in branch_specs:
            existing = db.scalar(select(DistributionBranch).where(DistributionBranch.code == code))
            branch = existing or _new_branch(db, code, bname)
            if existing is None:
                branch.note = f"方案 {plan.code} 目标电源 #{src_id}"
            branch.target_source_id = src_id
            db.add(TaskBranch(task_id=task.id, branch_id=branch.id))
        db.flush()
        return task

    tag = plan.code
    if strategy == "independent":
        # 每台发电机各带一台作业机 + 1kW 照明
        add_task(
            "作业机 1", MACHINE, 4.0, 8.0, 60, 1,
            [(f"{tag}-A-M1", "发电机1→作业机1 支路", primary.id)],
        )
        add_task(
            "作业区 1 照明", LIGHTING, 1.0, 1.0, 0, 11,
            [(f"{tag}-A-L1", "发电机1→照明1 支路", primary.id)],
        )
        add_task(
            "作业机 2", MACHINE, 4.0, 8.0, 60, 2,
            [((f"{tag}-B-M2"), "发电机2→作业机2 支路", secondary.id)],
        )
        add_task(
            "作业区 2 照明", LIGHTING, 1.0, 1.0, 0, 12,
            [(f"{tag}-B-L2", "发电机2→照明2 支路", secondary.id)],
        )
    else:
        # 集中：全部支路接同一台主发电机；另一台作备用
        add_task(
            "作业机 1", MACHINE, 4.0, 8.0, 60, 1,
            [(f"{tag}-C-M1", "主发电机→作业机1 支路", primary.id)],
        )
        add_task(
            "作业机 2", MACHINE, 4.0, 8.0, 60, 2,
            [(f"{tag}-C-M2", "主发电机→作业机2 支路", primary.id)],
        )
        add_task(
            "全作业区照明", LIGHTING, 2.0, 2.0, 0, 10,
            [(f"{tag}-C-L", "主发电机→照明 支路", primary.id)],
        )

    plan.note = (
        f"策略 {'独立电源' if strategy == 'independent' else '集中供电'}；"
        f"主电源 {primary.code}"
        + (f"，备用 {secondary.code}" if secondary else "")
    )
    db.commit()
    db.refresh(plan)
    return plan


def approve_plan(db: Session, plan: PowerPlan, user, note: str = "") -> PowerPlan:
    if plan.status not in ("proposed", "applied"):
        bad(f"当前状态 {plan.status} 不能做配电连接审批")
    if not plan.tasks:
        bad("方案没有用电任务")

    # 为每个支路生成“接线+送电”工单，目标电源 = 支路登记的目标电源
    branches = _branches_of(db, plan)
    target_by_branch: dict[int, int | None] = {
        b.id: b.target_source_id for b in branches
    }

    for b in branches:
        src_id = target_by_branch.get(b.id)
        if not src_id:
            bad(f"支路 {b.code} 未确定目标电源")
        order = PowerWorkOrder(
            order_no=f"WO-{uuid.uuid4().hex[:8].upper()}",
            plan_id=plan.id,
            branch_id=b.id,
            source_id=src_id,
            kind="connect",
            status="pending",
            note=f"请现场电工将 {b.code} 接到 {db.get(PowerSource, src_id).code} 并确认送电",
        )
        db.add(order)
        if b.status == "planned":
            b.note = (b.note or "") + "；配电连接已审批，待电工执行"

    plan.status = "approved"
    plan.approved_by = user.id
    plan.approved_at = now()
    if note:
        plan.note = (plan.note or "") + f"；审批：{note}"
    db.commit()
    db.refresh(plan)
    return plan


def _common_source_for_intent(task: PowerTask) -> int | None:
    """任务所有支路登记的目标电源一致时返回该电源。"""
    ids = {tb.branch.target_source_id for tb in task.branch_links}
    if len(ids) == 1:
        return next(iter(ids))
    return None


# ---------------------------------------------------------------- 工单 / 回执


def _receipt(
    db: Session, *, receipt_no: str, order: PowerWorkOrder | None, branch_id: int | None,
    source_id: int | None, action: str, result: str, disposition: str, source_tag: str, note: str,
) -> SwitchReceipt:
    r = SwitchReceipt(
        receipt_no=receipt_no,
        order_id=order.id if order else None,
        branch_id=branch_id,
        source_id=source_id,
        action=action,
        result=result,
        disposition=disposition,
        source_tag=source_tag,
        note=note,
    )
    db.add(r)
    db.flush()
    return r


def confirm_connect(db: Session, order: PowerWorkOrder, user, *, receipt_no: str | None = None) -> dict:
    """电工确认接线送电工单：核验支路可安全接通，且不会出现双电源。"""
    branch = db.get(DistributionBranch, order.branch_id)
    if order.kind != "connect":
        bad("该工单不是接线送电工单")
    if order.status != "pending":
        return _stale_or_dup(db, order, receipt_no, "connect", "confirmed")

    if branch.pending_switch == "disconnect_unknown":
        bad(
            "旧电源断开回执未知，不能确认新连接：同一支路可能同时接两个电源",
            branch_id=branch.id, pending_switch=branch.pending_switch,
        )
    if branch.status == "fault":
        bad("支路处于故障状态，不能送电")
    if branch.status == "connected" and branch.source_id and branch.source_id != order.source_id:
        bad(
            "支路已接在另一台电源上，必须先取得旧源断开回执",
            current_source_id=branch.source_id, requested_source_id=order.source_id,
        )

    branch.status = "connected"
    branch.source_id = order.source_id
    branch.pending_switch = ""
    order.status = "done"
    order.confirmed_by = user.id if user else None
    order.confirmed_at = now()
    if order.source_id:
        src = db.get(PowerSource, order.source_id)
        if src and src.status == "available":
            src.status = "running"
    _maybe_activate_plan(db, order.plan)
    rc = _receipt(
        db, receipt_no=receipt_no or f"SW-{uuid.uuid4().hex[:12].upper()}",
        order=order, branch_id=branch.id, source_id=order.source_id,
        action="connect", result="confirmed", disposition="applied", source_tag="electrician",
        note=f"电工确认 {branch.code} 接到电源并送电",
    )
    db.commit()
    return {"disposition": "applied", "receipt_no": rc.receipt_no, "branch_status": branch.status}


def reject_order(db: Session, order: PowerWorkOrder, user, note: str, *, receipt_no: str | None = None) -> dict:
    if order.status != "pending":
        return _stale_or_dup(db, order, receipt_no, order.kind, "rejected")
    order.status = "rejected"
    order.note = (order.note or "") + f"；现场退回：{note}"
    rc = _receipt(
        db, receipt_no=receipt_no or f"SW-{uuid.uuid4().hex[:12].upper()}",
        order=order, branch_id=order.branch_id, source_id=order.source_id,
        action=order.kind, result="rejected", disposition="applied", source_tag="electrician",
        note=note or "现场电工退回",
    )
    db.commit()
    return {"disposition": "applied", "receipt_no": rc.receipt_no}


def confirm_disconnect(db: Session, order: PowerWorkOrder, user, *, receipt_no: str | None = None) -> dict:
    branch = db.get(DistributionBranch, order.branch_id)
    if order.kind != "disconnect":
        bad("该工单不是断开工单")
    if order.status != "pending":
        return _stale_or_dup(db, order, receipt_no, "disconnect", "confirmed")

    branch.status = "isolated"
    branch.source_id = None
    if branch.pending_switch == "pending_disconnect":
        branch.pending_switch = "pending_connect"
    order.status = "done"
    order.confirmed_by = user.id if user else None
    order.confirmed_at = now()
    rc = _receipt(
        db, receipt_no=receipt_no or f"SW-{uuid.uuid4().hex[:12].upper()}",
        order=order, branch_id=branch.id, source_id=order.source_id,
        action="disconnect", result="confirmed", disposition="applied", source_tag="electrician",
        note=f"电工确认 {branch.code} 旧源已断开，支路已隔离",
    )
    db.commit()
    return {"disposition": "applied", "receipt_no": rc.receipt_no, "branch_status": branch.status}


def report_disconnect_loss(db: Session, order: PowerWorkOrder) -> dict:
    """模拟断开回执丢失：支路进入“断开未知”，禁止新连接。"""
    branch = db.get(DistributionBranch, order.branch_id)
    if order.kind != "disconnect" or order.status != "pending":
        bad("只有待处理的断开工单可以模拟回执丢失")
    order.status = "loss"
    branch.pending_switch = "disconnect_unknown"
    _receipt(
        db, receipt_no=f"SW-LOSS-{uuid.uuid4().hex[:8].upper()}",
        order=order, branch_id=branch.id, source_id=order.source_id,
        action="disconnect", result="unknown", disposition="loss", source_tag="simulator-loss",
        note="断开回执丢失：无法确认旧源是否已断开，禁止把新电源接入同一支路",
    )
    db.commit()
    return {"ok": True, "pending_switch": branch.pending_switch}


def _stale_or_dup(db: Session, order: PowerWorkOrder, receipt_no: str | None, action: str, result: str) -> dict:
    receipt_no = receipt_no or f"SW-{uuid.uuid4().hex[:12].upper()}"
    existed = db.scalar(select(SwitchReceipt).where(SwitchReceipt.receipt_no == receipt_no))
    if existed is not None:
        if existed.disposition == "stale":
            return {"disposition": "stale", "receipt_no": existed.receipt_no,
                    "message": "旧事务回执已留痕，未改变支路与任务状态"}
        return {"disposition": "duplicate", "receipt_no": existed.receipt_no,
                "message": "重复回执已幂等忽略"}
    rc = _receipt(
        db, receipt_no=receipt_no, order=order, branch_id=order.branch_id, source_id=order.source_id,
        action=action, result=result, disposition="stale", source_tag="late",
        note=f"工单已处于 {order.status}，旧回执不改变支路状态",
    )
    db.commit()
    return {"disposition": "stale", "receipt_no": rc.receipt_no,
            "message": "旧回执已留痕隔离，未改变支路与任务状态"}


# ---------------------------------------------------------------- 切换电源


def start_switch(db: Session, branch: DistributionBranch, new_source: PowerSource, user) -> dict:
    with _ASSET_LOCK:
        if not branch_connected(branch):
            bad("只有在场已接通的支路才能切换电源")
        if branch.pending_switch:
            bad("该支路已有进行中的切换事务")
        if branch.source_id == new_source.id:
            bad("新电源与当前电源相同")
        if new_source.status in ("offline", "making_safe"):
            bad("目标电源当前不可用")
        for task in _tasks_on_branch(db, branch.id):
            if task.status in ("running", "starting"):
                bad(f"支路仍在带动「{task.name}」，请先停止该任务再切换电源")

        old = db.get(PowerSource, branch.source_id)
        plan = _plan_for_branch(db, branch.id)
        d = PowerWorkOrder(
            order_no=f"WO-{uuid.uuid4().hex[:8].upper()}",
            plan_id=plan.id if plan else 0,
            branch_id=branch.id,
            source_id=branch.source_id,
            kind="disconnect",
            status="pending",
            note=f"切换电源：先从 {old.code if old else '旧源'} 断开并取得回执",
        )
        db.add(d)
        db.flush()
        c = PowerWorkOrder(
            order_no=f"WO-{uuid.uuid4().hex[:8].upper()}",
            plan_id=d.plan_id,
            branch_id=branch.id,
            source_id=new_source.id,
            kind="connect",
            status="pending",
            note=f"断开回执确认后，再接到 {new_source.code} 并确认送电",
        )
        db.add(c)
        branch.pending_switch = "pending_disconnect"
        db.commit()
        return {
            "ok": True,
            "disconnect_order": d.order_no,
            "connect_order": c.order_no,
            "pending_switch": branch.pending_switch,
            "message": "已生成旧源断开与新连接工单；必须先取得断开回执",
        }


def resolve_switch_unknown(db: Session, branch: DistributionBranch, old_off: bool, user) -> dict:
    with _ASSET_LOCK:
        if branch.pending_switch != "disconnect_unknown":
            bad("该支路没有待裁决的断开未知")
        orders = db.scalars(
            select(PowerWorkOrder)
            .where(PowerWorkOrder.branch_id == branch.id, PowerWorkOrder.kind == "disconnect")
            .order_by(PowerWorkOrder.id.desc())
        ).all()
        d = next((o for o in orders if o.status == "loss"), None)
        connects = db.scalars(
            select(PowerWorkOrder)
            .where(PowerWorkOrder.branch_id == branch.id, PowerWorkOrder.kind == "connect",
                   PowerWorkOrder.status == "pending")
            .order_by(PowerWorkOrder.id.desc())
        ).all()
        if old_off:
            branch.status = "isolated"
            branch.source_id = None
            branch.pending_switch = "pending_connect"
            if d:
                d.status = "done"
                d.confirmed_by = user.id
                d.confirmed_at = now()
                d.note = (d.note or "") + "；断电未知经现场复核确认旧源已断开"
            msg = "经复核确认旧源已断开，支路已隔离，可执行新连接工单"
        else:
            branch.pending_switch = ""
            if d:
                d.status = "cancelled"
            for c in connects:
                c.status = "cancelled"
                c.note = (c.note or "") + "；旧源仍带电，切换取消"
            msg = "旧源仍带电，切换取消；支路保持原电源"
        db.commit()
        return {"ok": True, "branch_status": branch.status, "pending_switch": branch.pending_switch, "message": msg}


# ---------------------------------------------------------------- 启动 / 取消


def request_startup(db: Session, task: PowerTask, user) -> dict:
    with _ASSET_LOCK:
        advance_startups(db)
        plan = db.get(PowerPlan, task.plan_id)
        at = now()
        if plan.status != "active":
            _reject_startup(db, task, "方案尚未送电，不能启动设备")
        if task.kind != MACHINE:
            _reject_startup(db, task, "照明随送电运行，无需单独启动")
        if task.status in ("running", "starting"):
            _reject_startup(db, task, "该设备已在运行或启动中")
        if task.status == "cancelled":
            _reject_startup(db, task, "该任务已取消")

        if not task_branches_ready(task):
            deps = task_dependencies(db, task)
            _reject_startup(db, task, "依赖支路当前未确认接通", dependencies=deps)

        # 集中方式：必须按启动顺序，前一台稳定后才能启动下一台
        if plan.strategy == "centralized":
            earlier = [
                t for t in plan.tasks
                if t.kind == MACHINE and t.seq < task.seq and t.status not in ("running", "cancelled")
            ]
            if earlier:
                starting = [t for t in earlier if t.status == "starting"]
                if starting:
                    # 两机并发：把“正在启动”的那台的启动峰值也计入，直接给出瞬时叠加结论
                    src_here = _common_source(task)
                    source_here = db.get(PowerSource, src_here) if src_here else None
                    base = source_load_kw(db, source_here, at) if source_here else 0.0
                    conc = base + sum(t.start_kw for t in starting) + task.start_kw
                    names = "、".join(t.name for t in starting)
                    _reject_startup(
                        db, task,
                        f"两机并发启动会叠加启动峰值：当前 {base:g}kW + 正在启动的 {names} "
                        f"启动峰值 + 本机启动峰值 {task.start_kw:g}kW = {conc:g}kW"
                        + (f" 超过 {source_here.code} 额定 {source_here.rated_kw:g}kW" if source_here else "")
                        + "；须等前一台稳定后再启动（集中方式须安排启动顺序）",
                        concurrent_peak_kw=conc,
                        rated_kw=source_here.rated_kw if source_here else None,
                        waiting_for=[{"task_id": t.id, "name": t.name, "status": t.status} for t in earlier],
                    )
                names = "、".join(
                    f"{t.name}（{TASK_STATUS_LABELS.get(t.status, t.status)}）" for t in earlier
                )
                _reject_startup(
                    db, task,
                    f"集中供电须按启动顺序：请等待 {names} 稳定运行后再启动本设备",
                    waiting_for=[
                        {"task_id": t.id, "name": t.name, "status": t.status} for t in earlier
                    ],
                )

        src_id = _common_source(task)
        if src_id is None:
            _reject_startup(db, task, "依赖支路未接到同一台已确认电源")
        source = db.get(PowerSource, src_id)
        current = source_load_kw(db, source, at)
        peak = current + task.start_kw
        if peak > source.rated_kw + EPS:
            _reject_startup(
                db, task,
                f"瞬时功率不足：当前 {current:g}kW + 启动峰值 {task.start_kw:g}kW = "
                f"{peak:g}kW 超过 {source.code} 额定 {source.rated_kw:g}kW；"
                "须等待其他设备稳定或错开启动",
                current_load_kw=current,
                start_kw=task.start_kw,
                peak_kw=peak,
                rated_kw=source.rated_kw,
                source_code=source.code,
            )

        su = PowerStartup(
            task_id=task.id,
            plan_id=plan.id,
            branch_id=task.branch_links[0].branch_id if task.branch_links else None,
            source_id=source.id,
            start_demand_kw=task.start_kw,
            request_at=at,
            window_end_at=at + timedelta(seconds=task.start_seconds),
            status="granted",
        )
        db.add(su)
        task.status = "starting"
        task.startup_at = at
        db.commit()
        return {
            "granted": True,
            "startup_id": su.id,
            "current_load_kw": current,
            "start_kw": task.start_kw,
            "peak_kw": peak,
            "rated_kw": source.rated_kw,
            "headroom_after_kw": round(source.rated_kw - peak, 3),
            "window_end_at": su.window_end_at.isoformat(timespec="seconds"),
            "message": (
                f"启动许可：当前 {current:g}kW + 启动 {task.start_kw:g}kW = {peak:g}kW ≤ "
                f"额定 {source.rated_kw:g}kW"
            ),
        }


def _reject_startup(db: Session, task: PowerTask, reason: str, **detail):
    su = PowerStartup(
        task_id=task.id,
        plan_id=task.plan_id,
        start_demand_kw=task.start_kw,
        status="rejected",
        denied_reason=reason,
    )
    db.add(su)
    db.commit()
    raise HTTPException(status_code=409, detail={"message": reason, **detail})


def cancel_startup(db: Session, task: PowerTask, user, reason: str = "") -> dict:
    with _ASSET_LOCK:
        if task.status != "starting":
            bad("只有启动中的任务可以取消")
        for su in task.startups:
            if su.status == "granted":
                su.status = "cancelled"
                su.cancelled_by = user.id
                su.cancelled_at = now()
        task.status = "stopped"
        task.startup_at = None
        task.note = (task.note or "") + f"；启动中取消：{reason or '现场取消'}"
        db.commit()
        return {"ok": True, "message": "启动已取消，启动峰值占用已释放"}


def stop_task(db: Session, task: PowerTask, user, reason: str = "") -> dict:
    if task.status not in ("running", "starting"):
        bad("只有运行/启动中的任务可以停止")
    for su in task.startups:
        if su.status == "granted":
            su.status = "cancelled"
    task.status = "stopped"
    task.startup_at = None
    task.note = (task.note or "") + f"；停止：{reason or '断电处置'}"
    db.commit()
    return {"ok": True}


def resume_task(db: Session, task: PowerTask, user) -> dict:
    """停工恢复前重新确认依赖支路；不能只凭“电源恢复”就恢复。"""
    plan = db.get(PowerPlan, task.plan_id)
    if plan.status not in ("active", "approved", "suspended"):
        bad(f"方案状态 {plan.status} 不能恢复任务")
    if task.status not in ("stopped", "queued", "planned"):
        bad("只有已停工/待启动的任务需要恢复")
    deps = task_dependencies(db, task)
    not_ready = [d for d in deps if not d["connected"]]
    if not_ready:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "依赖支路尚未重新确认接通，不能恢复；请电工先完成接线与送电回执",
                "dependencies": deps,
                "not_ready": not_ready,
            },
        )
    if task.kind == LIGHTING:
        task.status = "running"
        reason = "照明依赖支路已重新确认，随送电恢复"
    else:
        task.status = "queued"
        reason = "依赖支路已重新确认；仍需单独申请启动并通过瞬时功率核验"
    task.note = (task.note or "") + f"；恢复：{reason}"
    db.commit()
    return {"ok": True, "status": task.status, "message": reason}


# ---------------------------------------------------------------- 断电处置


def disconnect_branch(db: Session, branch: DistributionBranch, user, reason: str = "") -> dict:
    with _ASSET_LOCK:
        if not branch_connected(branch):
            bad("支路当前未接通，无需断开")
        plan = _plan_for_branch(db, branch.id)
        for task in _tasks_on_branch(db, branch.id):
            if task.status in ("running", "starting"):
                stop_task(db, task, user, reason or "支路断电")
        order = PowerWorkOrder(
            order_no=f"WO-{uuid.uuid4().hex[:8].upper()}",
            plan_id=plan.id if plan else 0,
            branch_id=branch.id,
            source_id=branch.source_id,
            kind="disconnect",
            status="pending",
            note=reason or "断电处置：电工断开并确认回执",
        )
        db.add(order)
        db.commit()
        return {"ok": True, "disconnect_order": order.order_no}


def deenergize_plan(db: Session, plan: PowerPlan, user, reason: str = "") -> dict:
    with _ASSET_LOCK:
        orders = []
        for b in _branches_of(db, plan):
            if branch_connected(b):
                for task in _tasks_on_branch(db, b.id):
                    if task.status in ("running", "starting"):
                        stop_task(db, task, user, reason or "方案断电")
                o = PowerWorkOrder(
                    order_no=f"WO-{uuid.uuid4().hex[:8].upper()}",
                    plan_id=plan.id,
                    branch_id=b.id,
                    source_id=b.source_id,
                    kind="disconnect",
                    status="pending",
                    note=reason or "方案断电处置",
                )
                db.add(o)
                orders.append(o.order_no)
        plan.status = "suspended"
        plan.note = (plan.note or "") + f"；断电处置：{reason or '调度断电'}"
        db.commit()
        return {"ok": True, "orders": orders, "message": "已下发断电工单，待电工断开回执"}


# ---------------------------------------------------------------- 故障


def _permit_for_plan(db: Session, plan: PowerPlan) -> Permit | None:
    return db.get(Permit, plan.permit_id)


def report_branch_fault(db: Session, branch: DistributionBranch, user, note: str = "", kind: str = "branch_fault") -> dict:
    with _ASSET_LOCK:
        if branch.status == "fault":
            bad("支路已处于故障状态")
        plan = _plan_for_branch(db, branch.id)
        affected = _tasks_on_branch(db, branch.id)
        affected_ids, permit_ids = [], set()
        impacted_lighting = False
        for task in affected:
            if task.status in ("running", "starting"):
                for su in task.startups:
                    if su.status == "granted":
                        su.status = "cancelled"
                task.status = "stopped"
                task.startup_at = None
                task.note = (task.note or "") + f"；因支路 {branch.code} 故障停工"
            affected_ids.append(task.id)
            permit_ids.add(task.permit_id)
            if task.kind == LIGHTING:
                impacted_lighting = True

        branch.status = "fault"
        branch.note = (branch.note or "") + f"；故障：{note}"
        if plan:
            plan.status = "suspended"

        # 照明/警示供电无法确认 -> 主任务不能继续作为开工依据
        hold_msg = ""
        for pid in permit_ids:
            p = db.get(Permit, pid)
            if p and impacted_lighting:
                p.power_hold = True
                p.power_hold_reason = (
                    f"支路 {branch.code} 故障，照明/警示供电无法确认；须重新确认供电后方可作为开工依据"
                )
                hold_msg = p.power_hold_reason

        fault = PowerFault(
            code=f"FLT-{uuid.uuid4().hex[:8].upper()}",
            plan_id=plan.id if plan else None,
            branch_id=branch.id,
            source_id=branch.source_id,
            kind=kind,
            affected_task_ids=",".join(str(i) for i in affected_ids),
            affected_permit_ids=",".join(str(i) for i in sorted(permit_ids)),
            status="active",
            note=note or "支路故障",
        )
        db.add(fault)
        db.commit()
        return {
            "ok": True,
            "fault_code": fault.code,
            "branch_status": branch.status,
            "affected_task_ids": affected_ids,
            "affected_permit_ids": sorted(permit_ids),
            "lighting_impact": impacted_lighting,
            "power_hold_reason": hold_msg,
        }


def report_source_fault(db: Session, source: PowerSource, user, note: str = "") -> dict:
    with _ASSET_LOCK:
        if source.status == "offline":
            bad("电源已断电")
        branches = db.scalars(
            select(DistributionBranch).where(DistributionBranch.source_id == source.id)
        ).all()
        results = []
        for b in branches:
            if b.status in ("connected",):
                try:
                    results.append(report_branch_fault(db, b, user, note or "电源故障", kind="source_fault"))
                except HTTPException:
                    pass
        source.status = "offline"
        source.fault_note = note or "电源故障"
        db.commit()
        return {"ok": True, "affected_branches": [r["fault_code"] for r in results], "results": results}


def clear_fault(db: Session, fault: PowerFault, user) -> dict:
    with _ASSET_LOCK:
        if fault.status != "active":
            bad("该故障已排除")
        branch = db.get(DistributionBranch, fault.branch_id) if fault.branch_id else None
        if branch is not None:
            # 故障排除后支路回到“已隔离”，必须重新接线送电，绝不自动恢复可开
            branch.status = "isolated"
            branch.source_id = None
            branch.pending_switch = ""
            plan = _plan_for_branch(db, branch.id)
            target_id = branch.target_source_id
            if target_id:
                db.add(
                    PowerWorkOrder(
                        order_no=f"WO-{uuid.uuid4().hex[:8].upper()}",
                        plan_id=plan.id if plan else None,
                        branch_id=branch.id,
                        source_id=target_id,
                        kind="connect",
                        status="pending",
                        note=f"故障排除后重新接线送电：{branch.code} → 目标电源",
                    )
                )
        if fault.source_id:
            src = db.get(PowerSource, fault.source_id)
            if src and src.status == "offline":
                src.status = "available"
                src.fault_note = ""
        fault.status = "cleared"
        fault.cleared_at = now()
        db.commit()
        return {
            "ok": True,
            "message": "故障已排除；支路已置为隔离，须重新接线并确认送电后才可恢复任务",
            "requires_reconnect": True,
        }


# ---------------------------------------------------------------- 主任务联动


def confirm_power_ready(db: Session, permit: Permit, user) -> dict:
    """照明恢复后仍需显式重新确认供电，才解除主任务开工依据限制。"""
    if not permit.power_hold:
        return {"ok": True, "power_hold": False, "message": "当前无供电限制"}
    plans = db.scalars(select(PowerPlan).where(PowerPlan.permit_id == permit.id)).all()
    lighting_ok = False
    details = []
    for plan in plans:
        for t in plan.tasks:
            if t.kind == LIGHTING:
                ready = task_branches_ready(t) and t.status in ("running",)
                details.append({"plan": plan.code, "task": t.name, "status": t.status, "ready": ready})
                lighting_ok = lighting_ok or ready
    if not lighting_ok:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "照明支路尚未重新接通并运行，不能解除供电警示限制",
                "lighting": details,
            },
        )
    permit.power_hold = False
    permit.power_hold_reason = ""
    db.commit()
    return {"ok": True, "power_hold": False, "message": "供电已重新确认，可继续作为开工依据"}


def permit_power_state(db: Session, permit: Permit) -> dict:
    plans = db.scalars(select(PowerPlan).where(PowerPlan.permit_id == permit.id)).all()
    plans_out = []
    for plan in plans:
        deps_ok = all(
            branch_connected(tb.branch)
            for task in plan.tasks if task.kind == LIGHTING
            for tb in task.branch_links
        )
        lighting_running = any(
            t.kind == LIGHTING and t.status == "running" and task_branches_ready(t)
            for t in plan.tasks
        )
        plans_out.append(
            {
                "plan_id": plan.id,
                "code": plan.code,
                "strategy": plan.strategy,
                "status": plan.status,
                "energy_ok": plan.status == "active" and lighting_running,
                "lighting_running": lighting_running,
            }
        )
    return {
        "power_hold": bool(permit.power_hold),
        "power_hold_reason": permit.power_hold_reason,
        "status": permit.status,
        "plans": plans_out,
    }
