"""夜间临时供电：申请、配电连接审批、启动许可、断电处置与开关模拟器。

全部功率数值与开关行为均为虚构模拟，不做任何真实电气设计推断。
"""
from __future__ import annotations

import threading
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import SessionLocal, get_db
from ..models import (
    DistributionBranch,
    Permit,
    PowerFault,
    PowerPlan,
    PowerSource,
    PowerTask,
    PowerWorkOrder,
    SwitchReceipt,
    User,
)
from ..security import require_roles
from ..services import power

router = APIRouter(prefix="/api/power", tags=["power"])


# ---------------------------------------------------------------- 入参


class PlanIn(BaseModel):
    permit_id: int
    strategy: str = "independent"  # independent / centralized
    name: str | None = None
    source_ids: list[int] | None = None


class NoteIn(BaseModel):
    note: str = ""


class ReasonIn(BaseModel):
    reason: str = ""


class ConfirmIn(BaseModel):
    note: str = ""


class RejectIn(BaseModel):
    note: str = "现场条件不满足"


class SwitchIn(BaseModel):
    new_source_id: int


class ResolveUnknownIn(BaseModel):
    old_source_confirmed_off: bool


class FaultIn(BaseModel):
    note: str = ""
    kind: str = "branch_fault"


class SourceConfigIn(BaseModel):
    sim_mode: str | None = None
    sim_delay_seconds: float | None = None
    sim_drop_connect: bool | None = None
    sim_drop_disconnect: bool | None = None
    status: str | None = None


class ReceiptRespondIn(BaseModel):
    result: str = "confirmed"  # confirmed / rejected / loss


class ReceiptIn(BaseModel):
    order_id: int
    action: str = "connect"  # connect / disconnect / unknown
    result: str = "confirmed"
    receipt_no: str | None = None
    note: str = ""


class AdvanceIn(BaseModel):
    seconds: float = Field(default=0.0, ge=0.0, le=600.0)


# ---------------------------------------------------------------- 查询


def _get(db: Session, model, ident: int, label: str):
    obj = db.get(model, ident)
    if not obj:
        raise HTTPException(404, f"{label}不存在")
    return obj


def serialize_plan(db: Session, plan: PowerPlan) -> dict:
    at = power.now()
    tasks = []
    for t in plan.tasks:
        src_id = power._common_source(t)
        src = db.get(PowerSource, src_id) if src_id else None
        tasks.append(
            {
                "id": t.id,
                "name": t.name,
                "kind": t.kind,
                "run_kw": t.run_kw,
                "start_kw": t.start_kw,
                "start_seconds": t.start_seconds,
                "status": t.status,
                "status_label": power.TASK_STATUS_LABELS.get(t.status, t.status),
                "seq": t.seq,
                "note": t.note,
                "startup_at": t.startup_at.isoformat(timespec="seconds") if t.startup_at else None,
                "instant_kw": power.task_instant_kw(t, at),
                "branches": power.task_dependencies(db, t),
                "source": (
                    {"id": src.id, "code": src.code, "status": src.status, "rated_kw": src.rated_kw}
                    if src
                    else None
                ),
                "startups": [
                    {
                        "id": s.id,
                        "status": s.status,
                        "start_demand_kw": s.start_demand_kw,
                        "request_at": s.request_at.isoformat(timespec="seconds") if s.request_at else None,
                        "window_end_at": s.window_end_at.isoformat(timespec="seconds") if s.window_end_at else None,
                        "denied_reason": s.denied_reason,
                    }
                    for s in t.startups[-6:]
                ],
            }
        )
    return {
        "id": plan.id,
        "code": plan.code,
        "name": plan.name,
        "permit_id": plan.permit_id,
        "strategy": plan.strategy,
        "status": plan.status,
        "status_label": power.PLAN_STATUS_LABELS.get(plan.status, plan.status),
        "note": plan.note,
        "approved_at": plan.approved_at.isoformat(timespec="seconds") if plan.approved_at else None,
        "tasks": tasks,
        "orders": [serialize_order(db, o) for o in plan.worker_orders],
        "faults": [
            {
                "id": f.id,
                "code": f.code,
                "kind": f.kind,
                "status": f.status,
                "branch_id": f.branch_id,
                "affected_task_ids": [int(x) for x in f.affected_task_ids.split(",") if x],
                "affected_permit_ids": [int(x) for x in f.affected_permit_ids.split(",") if x],
                "note": f.note,
                "created_at": f.created_at.isoformat(timespec="seconds") if f.created_at else None,
            }
            for f in plan.faults
        ],
    }


def serialize_order(db: Session, o: PowerWorkOrder) -> dict:
    branch = db.get(DistributionBranch, o.branch_id)
    src = db.get(PowerSource, o.source_id) if o.source_id else None
    return {
        "id": o.id,
        "order_no": o.order_no,
        "plan_id": o.plan_id,
        "branch_id": o.branch_id,
        "branch_code": branch.code if branch else None,
        "source_id": o.source_id,
        "source_code": src.code if src else None,
        "kind": o.kind,
        "status": o.status,
        "note": o.note,
        "confirmed_at": o.confirmed_at.isoformat(timespec="seconds") if o.confirmed_at else None,
    }


def serialize_branch(db: Session, b: DistributionBranch) -> dict:
    src = db.get(PowerSource, b.source_id) if b.source_id else None
    target = db.get(PowerSource, b.target_source_id) if b.target_source_id else None
    tasks = power._tasks_on_branch(db, b.id)
    plan = power._plan_for_branch(db, b.id)
    return {
        "id": b.id,
        "code": b.code,
        "name": b.name,
        "status": b.status,
        "status_label": power.BRANCH_STATUS_LABELS.get(b.status, b.status),
        "connected": power.branch_connected(b),
        "source_id": b.source_id,
        "source_code": src.code if src else None,
        "source_status": src.status if src else None,
        "target_source_id": b.target_source_id,
        "target_source_code": target.code if target else None,
        "pending_switch": b.pending_switch,
        "note": b.note,
        "plan_id": plan.id if plan else None,
        "plan_code": plan.code if plan else None,
        "tasks": [{"id": t.id, "name": t.name, "kind": t.kind, "status": t.status} for t in tasks],
    }


def serialize_source(db: Session, s: PowerSource) -> dict:
    load = power.source_load_kw(db, s)
    return {
        "id": s.id,
        "code": s.code,
        "name": s.name,
        "kind": s.kind,
        "rated_kw": s.rated_kw,
        "status": s.status,
        "status_label": power.SOURCE_STATUS_LABELS.get(s.status, s.status),
        "fault_note": s.fault_note,
        "sim_mode": s.sim_mode,
        "sim_delay_seconds": s.sim_delay_seconds,
        "sim_drop_connect": s.sim_drop_connect,
        "sim_drop_disconnect": s.sim_drop_disconnect,
        "load_kw": load,
        "headroom_kw": round(s.rated_kw - load, 3),
        "overload": load > s.rated_kw + power.EPS,
        "breakdown": power.source_breakdown(db, s),
    }


@router.get("/overview")
def overview(db: Session = Depends(get_db)):
    power.advance_startups(db)
    sources = db.scalars(select(PowerSource).order_by(PowerSource.id)).all()
    branches = db.scalars(select(DistributionBranch).order_by(DistributionBranch.id)).all()
    plans = db.scalars(select(PowerPlan).order_by(PowerPlan.id)).all()
    faults = db.scalars(select(PowerFault).order_by(PowerFault.id.desc()).limit(30)).all()
    receipts = db.scalars(select(SwitchReceipt).order_by(SwitchReceipt.id.desc()).limit(40)).all()
    permits = db.scalars(select(Permit).order_by(Permit.id)).all()
    return {
        "sources": [serialize_source(db, s) for s in sources],
        "branches": [serialize_branch(db, b) for b in branches],
        "plans": [serialize_plan(db, p) for p in plans],
        "faults": [
            {
                "id": f.id, "code": f.code, "kind": f.kind, "status": f.status,
                "branch_id": f.branch_id,
                "plan_id": f.plan_id,
                "note": f.note,
                "created_at": f.created_at.isoformat(timespec="seconds") if f.created_at else None,
            }
            for f in faults
        ],
        "receipts": [
            {
                "id": r.id, "receipt_no": r.receipt_no, "order_id": r.order_id,
                "branch_id": r.branch_id, "source_id": r.source_id,
                "action": r.action, "result": r.result, "disposition": r.disposition,
                "source_tag": r.source_tag, "note": r.note,
                "created_at": r.created_at.isoformat(timespec="seconds") if r.created_at else None,
            }
            for r in receipts
        ],
        "permit_power": [
            {
                "permit_id": p.id,
                "code": p.code,
                "status": p.status,
                **power.permit_power_state(db, p),
            }
            for p in permits
        ],
        "example": power.example_comparison(),
        "labels": {
            "plan": power.PLAN_STATUS_LABELS,
            "task": power.TASK_STATUS_LABELS,
            "branch": power.BRANCH_STATUS_LABELS,
            "source": power.SOURCE_STATUS_LABELS,
        },
    }


@router.get("/comparison")
def comparison():
    return power.example_comparison()


# ---------------------------------------------------------------- 方案


@router.post("/plans")
def create_plan(
    body: PlanIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("dispatcher")),
):
    permit = _get(db, Permit, body.permit_id, "许可")
    if body.strategy not in ("independent", "centralized"):
        raise HTTPException(422, "策略只能是 independent / centralized")
    name = body.name or (
        f"{permit.code} · {'独立双电源' if body.strategy == 'independent' else '集中供电'}"
    )
    plan = power.build_plan(
        db, permit=permit, strategy=body.strategy, name=name, source_ids=body.source_ids
    )
    return {"ok": True, "plan_id": plan.id, "code": plan.code}


@router.post("/plans/{plan_id}/apply")
def apply_plan(
    plan_id: int,
    body: NoteIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("dispatcher")),
):
    plan = _get(db, PowerPlan, plan_id, "方案")
    if plan.status != "proposed":
        power.bad(f"当前状态 {plan.status} 不能提交临时供电申请")
    plan.status = "applied"
    if body.note:
        plan.note = (plan.note or "") + f"；申请说明：{body.note}"
    db.commit()
    return {"ok": True, "status": plan.status}


@router.post("/plans/{plan_id}/approve")
def approve_plan(
    plan_id: int,
    body: NoteIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("dispatcher", "reviewer")),
):
    """配电连接审批：生成现场电工接线与送电工单。"""
    plan = _get(db, PowerPlan, plan_id, "方案")
    power.approve_plan(db, plan, user, body.note)
    return {"ok": True, "status": plan.status}


# ---------------------------------------------------------------- 工单（现场电工）


@router.get("/orders")
def list_orders(db: Session = Depends(get_db), _: User = Depends(require_roles("electrician", "dispatcher", "field", "reviewer"))):
    orders = db.scalars(select(PowerWorkOrder).order_by(PowerWorkOrder.id)).all()
    return {"orders": [serialize_order(db, o) for o in orders]}


@router.post("/orders/{order_id}/confirm")
def confirm_order(
    order_id: int,
    body: ConfirmIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("electrician", "dispatcher")),
):
    o = _get(db, PowerWorkOrder, order_id, "工单")
    if o.kind == "connect":
        res = power.confirm_connect(db, o, user)
    else:
        res = power.confirm_disconnect(db, o, user)
    return {"ok": True, **res, "order_id": o.id}


@router.post("/orders/{order_id}/reject")
def reject_order(
    order_id: int,
    body: RejectIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("electrician", "dispatcher")),
):
    o = _get(db, PowerWorkOrder, order_id, "工单")
    res = power.reject_order(db, o, user, body.note)
    return {"ok": True, **res}


@router.post("/orders/{order_id}/simulate-loss")
def simulate_loss(
    order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("electrician", "field", "dispatcher")),
):
    o = _get(db, PowerWorkOrder, order_id, "工单")
    res = power.report_disconnect_loss(db, o)
    return {"ok": True, **res}


# ---------------------------------------------------------------- 切换 / 断电 / 故障


@router.post("/branches/{branch_id}/switch")
def switch_source(
    branch_id: int,
    body: SwitchIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("electrician", "dispatcher")),
):
    branch = _get(db, DistributionBranch, branch_id, "支路")
    src = _get(db, PowerSource, body.new_source_id, "电源")
    return power.start_switch(db, branch, src, user)


@router.post("/branches/{branch_id}/resolve-unknown")
def resolve_unknown(
    branch_id: int,
    body: ResolveUnknownIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("electrician", "dispatcher", "field")),
):
    branch = _get(db, DistributionBranch, branch_id, "支路")
    return power.resolve_switch_unknown(db, branch, body.old_source_confirmed_off, user)


@router.post("/branches/{branch_id}/disconnect")
def disconnect(
    branch_id: int,
    body: ReasonIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("electrician", "dispatcher")),
):
    branch = _get(db, DistributionBranch, branch_id, "支路")
    return power.disconnect_branch(db, branch, user, body.reason)


@router.post("/branches/{branch_id}/fault")
def branch_fault(
    branch_id: int,
    body: FaultIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("electrician", "field", "dispatcher")),
):
    branch = _get(db, DistributionBranch, branch_id, "支路")
    return power.report_branch_fault(db, branch, user, body.note, body.kind)


@router.post("/faults/{fault_id}/clear")
def clear_fault(
    fault_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("electrician", "dispatcher")),
):
    f = _get(db, PowerFault, fault_id, "故障")
    return power.clear_fault(db, f, user)


@router.post("/sources/{source_id}/fault")
def source_fault(
    source_id: int,
    body: FaultIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("electrician", "dispatcher")),
):
    src = _get(db, PowerSource, source_id, "电源")
    return power.report_source_fault(db, src, user, body.note)


@router.post("/plans/{plan_id}/deenergize")
def deenergize(
    plan_id: int,
    body: ReasonIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("dispatcher", "electrician")),
):
    plan = _get(db, PowerPlan, plan_id, "方案")
    return power.deenergize_plan(db, plan, user, body.reason)


# ---------------------------------------------------------------- 启动 / 停止 / 恢复


@router.post("/tasks/{task_id}/startup")
def startup(
    task_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("electrician", "crew", "dispatcher", "field")),
):
    task = _get(db, PowerTask, task_id, "用电任务")
    return power.request_startup(db, task, user)


@router.post("/tasks/{task_id}/cancel-startup")
def cancel_startup(
    task_id: int,
    body: ReasonIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("electrician", "crew", "dispatcher", "field")),
):
    task = _get(db, PowerTask, task_id, "用电任务")
    return power.cancel_startup(db, task, user, body.reason)


@router.post("/tasks/{task_id}/stop")
def stop_task(
    task_id: int,
    body: ReasonIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("electrician", "crew", "dispatcher")),
):
    task = _get(db, PowerTask, task_id, "用电任务")
    return power.stop_task(db, task, user, body.reason)


@router.post("/tasks/{task_id}/resume")
def resume_task(
    task_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("electrician", "crew", "dispatcher", "field")),
):
    task = _get(db, PowerTask, task_id, "用电任务")
    return power.resume_task(db, task, user)


@router.post("/permits/{permit_id}/confirm-power-ready")
def confirm_power_ready(
    permit_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("field", "dispatcher", "electrician")),
):
    permit = _get(db, Permit, permit_id, "许可")
    return power.confirm_power_ready(db, permit, user)


# ---------------------------------------------------------------- 模拟器


def _run_delayed(delay: float, fn) -> None:
    def _go():
        time.sleep(max(0.0, delay))
        db = SessionLocal()
        try:
            fn(db)
        finally:
            db.close()

    t = threading.Thread(target=_go, daemon=True)
    t.start()


@router.put("/sources/{source_id}/config")
def source_config(
    source_id: int,
    body: SourceConfigIn,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("electrician", "field", "dispatcher")),
):
    src = _get(db, PowerSource, source_id, "电源")
    if body.sim_mode is not None:
        if body.sim_mode not in ("manual", "auto_success", "auto_reject"):
            raise HTTPException(422, "sim_mode 非法")
        src.sim_mode = body.sim_mode
    if body.sim_delay_seconds is not None:
        src.sim_delay_seconds = max(0.0, min(60.0, body.sim_delay_seconds))
    if body.sim_drop_connect is not None:
        src.sim_drop_connect = body.sim_drop_connect
    if body.sim_drop_disconnect is not None:
        src.sim_drop_disconnect = body.sim_drop_disconnect
    if body.status is not None:
        if body.status not in ("available", "running", "making_safe", "offline"):
            raise HTTPException(422, "status 非法")
        src.status = body.status
    db.commit()
    return {"ok": True}


# 工单对应电源的开关模拟行为；模拟器回执按工单执行
@router.post("/orders/{order_id}/respond")
def respond_order(
    order_id: int,
    body: ReceiptRespondIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("electrician", "field", "dispatcher")),
):
    o = _get(db, PowerWorkOrder, order_id, "工单")
    src = db.get(PowerSource, o.source_id) if o.source_id else None
    if body.result == "loss":
        res = power.report_disconnect_loss(db, o)
        return {"ok": True, **res, "disposition": "loss"}
    if body.result == "rejected":
        res = power.reject_order(db, o, user, "模拟器回退：现场不满足接线条件")
        return {"ok": True, **res}
    if o.kind == "connect":
        res = power.confirm_connect(db, o, user)
    else:
        res = power.confirm_disconnect(db, o, user)
    return {"ok": True, **res}


@router.post("/receipts")
def submit_receipt(
    body: ReceiptIn,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("electrician", "field", "dispatcher")),
):
    """模拟器/注入：按任意 receipt_no 提交回执，验证幂等与旧事务判旧。"""
    o = _get(db, PowerWorkOrder, body.order_id, "工单")
    rcpt_no = body.receipt_no or f"SW-{uuid.uuid4().hex[:12].upper()}"
    if body.action == "unknown" or body.result == "loss":
        res = power.report_disconnect_loss(db, o)
        return {"ok": True, **res, "disposition": "loss", "receipt_no": rcpt_no}
    if body.result == "confirmed":
        if o.kind == "connect":
            res = power.confirm_connect(db, o, None, receipt_no=rcpt_no)
        else:
            res = power.confirm_disconnect(db, o, None, receipt_no=rcpt_no)
    else:
        res = power.reject_order(db, o, None, body.note, receipt_no=rcpt_no)
    return {"ok": True, **res}


@router.post("/receipts/{receipt_id}/retransmit")
def retransmit(
    receipt_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("electrician", "field", "dispatcher")),
):
    r = _get(db, SwitchReceipt, receipt_id, "回执")
    if r.order_id is None:
        raise HTTPException(409, "该回执不关联工单，无法重传")
    o = db.get(PowerWorkOrder, r.order_id)
    if o is None:
        raise HTTPException(409, "关联工单不存在")
    if r.action == "connect":
        res = power.confirm_connect(db, o, None, receipt_no=r.receipt_no)
    else:
        res = power.confirm_disconnect(db, o, None, receipt_no=r.receipt_no)
    return {"ok": True, **res}


@router.post("/advance")
def advance(
    body: AdvanceIn,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles("electrician", "crew", "dispatcher", "field")),
):
    """启动窗口推进：模拟启动持续时间到达后转为稳态运行。"""
    if body.seconds > 0:
        tasks = db.scalars(select(PowerTask).where(PowerTask.status == "starting")).all()
        for t in tasks:
            if t.startup_at and power.now() + power.timedelta(seconds=body.seconds) >= (
                t.startup_at + power.timedelta(seconds=t.start_seconds)
            ):
                # 把启动窗口整体前移，使它在“当前时间”已经到期
                t.startup_at = power.now() - power.timedelta(seconds=t.start_seconds)
        db.commit()
    changed = power.advance_startups(db)
    return {"ok": True, "advanced": changed}
