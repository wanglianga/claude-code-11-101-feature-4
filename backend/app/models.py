"""SQLAlchemy 模型：全部为虚构模拟资料。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

opening_permit_links = Table(
    "opening_permit_links",
    Base.metadata,
    Column("opening_id", ForeignKey("opening_confirmations.id"), primary_key=True),
    Column("permit_id", ForeignKey("permits.id"), primary_key=True),
)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    display_name: Mapped[str] = mapped_column(String(64))
    # dispatcher 调度员 / field 现场员 / crew 班组长 / reviewer 复核员
    role: Mapped[str] = mapped_column(String(32), index=True)
    team_id: Mapped[int | None] = mapped_column(ForeignKey("teams.id"), nullable=True)

    team: Mapped["Team | None"] = relationship(back_populates="members_account")


class Team(Base):
    __tablename__ = "teams"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    leader_name: Mapped[str] = mapped_column(String(64))
    phone: Mapped[str] = mapped_column(String(32), default="")

    workers: Mapped[list["Worker"]] = relationship(
        back_populates="team", cascade="all, delete-orphan"
    )
    members_account: Mapped[list[User]] = relationship(back_populates="team")


class Worker(Base):
    """班组人员（用于进退场清点）。"""

    __tablename__ = "workers"

    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    name: Mapped[str] = mapped_column(String(64))
    badge_no: Mapped[str] = mapped_column(String(32))
    role_title: Mapped[str] = mapped_column(String(64), default="养护工")

    team: Mapped[Team] = relationship(back_populates="workers")


class Road(Base):
    __tablename__ = "roads"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    direction: Mapped[str] = mapped_column(String(64))
    length_m: Mapped[int] = mapped_column(Integer)
    lane_count: Mapped[int] = mapped_column(Integer, default=3)


class Entrance(Base):
    """沿线入口/匝道口（虚构）。落在实际控制范围内时必须告知并逐项确认。"""

    __tablename__ = "entrances"

    id: Mapped[int] = mapped_column(primary_key=True)
    road_id: Mapped[int] = mapped_column(ForeignKey("roads.id"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(128))
    chainage_m: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(32), default="入口")


class Permit(Base):
    """占道作业申请 / 许可。"""

    __tablename__ = "permits"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200))
    road_id: Mapped[int] = mapped_column(ForeignKey("roads.id"), index=True)
    lane_no: Mapped[int] = mapped_column(Integer)  # 1/2/3 车道
    work_start_m: Mapped[int] = mapped_column(Integer)
    work_end_m: Mapped[int] = mapped_column(Integer)
    work_start_at: Mapped[datetime] = mapped_column(DateTime)
    work_end_at: Mapped[datetime] = mapped_column(DateTime)

    strategy: Mapped[str] = mapped_column(String(16), default="precise")  # precise / unit100
    padding_m: Mapped[int] = mapped_column(Integer, default=150)

    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    contact_name: Mapped[str] = mapped_column(String(64), default="")
    contact_phone: Mapped[str] = mapped_column(String(32), default="")

    # draft/submitted/approved/active/withdrawn/opened/rejected/revoked
    status: Mapped[str] = mapped_column(String(20), default="submitted", index=True)
    current_revision: Mapped[int] = mapped_column(Integer, default=0)

    submit_note: Mapped[str] = mapped_column(Text, default="")
    reject_reason: Mapped[str] = mapped_column(Text, default="")
    revoke_reason: Mapped[str] = mapped_column(Text, default="")

    approver_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    # 夜间临时供电联动：无法确认供电的警示/用电设施不能作为开工依据
    power_hold: Mapped[bool] = mapped_column(Boolean, default=False)
    power_hold_reason: Mapped[str] = mapped_column(Text, default="")

    revisions: Mapped[list["ControlRevision"]] = relationship(
        back_populates="permit", cascade="all, delete-orphan", order_by="ControlRevision.revision_no"
    )
    items: Mapped[list["ControlItem"]] = relationship(
        back_populates="permit", cascade="all, delete-orphan"
    )
    session: Mapped["WorkSession | None"] = relationship(
        back_populates="permit", cascade="all, delete-orphan", uselist=False
    )


class ControlRevision(Base):
    """每次批准/重新核发产生一个控制修订；所有指令与回执都引用修订号。"""

    __tablename__ = "control_revisions"
    __table_args__ = (UniqueConstraint("permit_id", "revision_no", name="uq_rev_permit_no"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    permit_id: Mapped[int] = mapped_column(ForeignKey("permits.id"), index=True)
    revision_no: Mapped[int] = mapped_column(Integer)
    strategy: Mapped[str] = mapped_column(String(16))
    theoretical_start: Mapped[int] = mapped_column(Integer)
    theoretical_end: Mapped[int] = mapped_column(Integer)
    control_start: Mapped[int] = mapped_column(Integer)
    control_end: Mapped[int] = mapped_column(Integer)
    # current / superseded / cancelled / closed
    status: Mapped[str] = mapped_column(String(16), default="current", index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    permit: Mapped[Permit] = relationship(back_populates="revisions")
    items: Mapped[list["ControlItem"]] = relationship(
        back_populates="revision",
        cascade="all, delete-orphan",
        order_by="ControlItem.id",
    )


class Device(Base):
    """虚构模拟控制设备 / 设施。"""

    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(32))  # warning/sign/isolation/gate/info
    road_id: Mapped[int] = mapped_column(ForeignKey("roads.id"), index=True)
    position_m: Mapped[int | None] = mapped_column(Integer, nullable=True)
    entrance_id: Mapped[int | None] = mapped_column(
        ForeignKey("entrances.id"), nullable=True
    )
    # precise 精确点/段 或 unit 按百米单元
    scope_type: Mapped[str] = mapped_column(String(16), default="precise")
    unit_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # idle / ordered / confirmed / rejected / removing / removed
    status: Mapped[str] = mapped_column(String(16), default="idle", index=True)

    # 模拟器行为：manual / auto_success / auto_reject
    sim_mode: Mapped[str] = mapped_column(String(16), default="auto_success")
    sim_delay_seconds: Mapped[float] = mapped_column(default=0.8)


class ControlItem(Base):
    """布控逐项确认条目：warning 警示 / isolation 隔离 / entrance_notice 入口告知。"""

    __tablename__ = "control_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    permit_id: Mapped[int] = mapped_column(ForeignKey("permits.id"), index=True)
    revision_id: Mapped[int] = mapped_column(ForeignKey("control_revisions.id"), index=True)
    category: Mapped[str] = mapped_column(String(20), index=True)
    name: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str] = mapped_column(Text, default="")
    position_m: Mapped[int | None] = mapped_column(Integer, nullable=True)
    entrance_id: Mapped[int | None] = mapped_column(
        ForeignKey("entrances.id"), nullable=True
    )
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id"), nullable=True)
    zone_id: Mapped[int | None] = mapped_column(
        ForeignKey("control_zones.id", ondelete="SET NULL"), nullable=True
    )
    required: Mapped[bool] = mapped_column(Boolean, default=True)
    # pending / confirmed / failed
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    confirmed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    confirm_note: Mapped[str] = mapped_column(Text, default="")

    revision: Mapped[ControlRevision] = relationship(back_populates="items")
    permit: Mapped[Permit] = relationship(back_populates="items")


class ControlZone(Base):
    """物理控制区段（按所有生效修订端点原子切分），通过引用来表达共用防护。"""

    __tablename__ = "control_zones"
    __table_args__ = (UniqueConstraint("road_id", "start_m", "end_m", name="uq_zone_interval"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    road_id: Mapped[int] = mapped_column(ForeignKey("roads.id"), index=True)
    start_m: Mapped[int] = mapped_column(Integer)
    end_m: Mapped[int] = mapped_column(Integer)
    # active 有有效引用 / released 已无引用并解除
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    released_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    refs: Mapped[list["ZoneRef"]] = relationship(
        back_populates="zone", cascade="all, delete-orphan"
    )


class ZoneRef(Base):
    """区段对某份控制修订（进而对某份申请）的引用。引用计数决定能否解除。"""

    __tablename__ = "zone_refs"
    __table_args__ = (UniqueConstraint("zone_id", "revision_id", name="uq_zone_ref"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    zone_id: Mapped[int] = mapped_column(
        ForeignKey("control_zones.id", ondelete="CASCADE"), index=True
    )
    permit_id: Mapped[int] = mapped_column(ForeignKey("permits.id"), index=True)
    revision_id: Mapped[int] = mapped_column(ForeignKey("control_revisions.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    released_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    zone: Mapped[ControlZone] = relationship(back_populates="refs")


class WorkSession(Base):
    """班组签到开工 / 撤场。"""

    __tablename__ = "work_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    permit_id: Mapped[int] = mapped_column(ForeignKey("permits.id"), unique=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))
    # on_site 施工中 / withdrawn 已登记撤场
    status: Mapped[str] = mapped_column(String(16), default="on_site", index=True)
    check_in_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    check_in_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    withdraw_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    withdraw_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)

    permit: Mapped[Permit] = relationship(back_populates="session")
    presences: Mapped[list["WorkerPresence"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    equipment: Mapped[list["EquipmentItem"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )


class WorkerPresence(Base):
    __tablename__ = "worker_presences"
    __table_args__ = (
        UniqueConstraint("session_id", "worker_id", name="uq_presence_worker"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("work_sessions.id"), index=True)
    worker_id: Mapped[int] = mapped_column(ForeignKey("workers.id"))
    # on_site / checked_out
    state: Mapped[str] = mapped_column(String(16), default="on_site", index=True)
    check_in_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    check_out_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    session: Mapped[WorkSession] = relationship(back_populates="presences")


class EquipmentItem(Base):
    """施工设备撤离登记（区别于保留到通车确认时才拆除的防护/控制设备）。"""

    __tablename__ = "equipment_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("work_sessions.id"), index=True)
    name: Mapped[str] = mapped_column(String(128))
    code: Mapped[str] = mapped_column(String(48), default="")
    # on_site / removed
    state: Mapped[str] = mapped_column(String(16), default="on_site")
    removed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    session: Mapped[WorkSession] = relationship(back_populates="equipment")


class Command(Base):
    """下发给模拟设备的布控/解除指令。"""

    __tablename__ = "commands"

    id: Mapped[int] = mapped_column(primary_key=True)
    command_no: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    permit_id: Mapped[int] = mapped_column(ForeignKey("permits.id"), index=True)
    revision_no: Mapped[int] = mapped_column(Integer)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("control_items.id"), nullable=True)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(16))  # deploy / remove
    # pending / responded
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Receipt(Base):
    """设备回执。receipt_no 唯一保证重传幂等；revision_no 用于识别过期/旧回执。"""

    __tablename__ = "receipts"

    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    command_id: Mapped[int | None] = mapped_column(ForeignKey("commands.id"), nullable=True)
    permit_id: Mapped[int] = mapped_column(ForeignKey("permits.id"), index=True)
    revision_no: Mapped[int] = mapped_column(Integer)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id"), nullable=True)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("control_items.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(16))  # deploy / remove
    result: Mapped[str] = mapped_column(String(16))  # confirmed / rejected
    source: Mapped[str] = mapped_column(String(16), default="simulator")  # simulator/manual/inject
    # applied 已生效 / duplicate 重复回执 / stale 过期修订回执
    disposition: Mapped[str] = mapped_column(String(16), default="applied", index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class OpeningConfirmation(Base):
    """复核员签发的恢复通车确认；共用防护的多份申请合并为一张联合确认。"""

    __tablename__ = "opening_confirmations"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    reviewer_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    scope_start_m: Mapped[int] = mapped_column(Integer)
    scope_end_m: Mapped[int] = mapped_column(Integer)
    revision_snapshot: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    permits: Mapped[list[Permit]] = relationship(secondary=opening_permit_links)


# ======================================================================
# 夜间临时供电（全部为虚构功率与开关模拟器，不做任何真实电气设计推断）
# ======================================================================


class PowerSource(Base):
    """虚构临时电源（发电机等），只登记额定容量与开关模拟器行为。"""

    __tablename__ = "power_sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(24), default="generator")  # generator / mains_demo
    rated_kw: Mapped[float] = mapped_column(Float, default=0.0)
    # available 可用 / running 运行 / making_safe 拟断电 / offline 已断电（不可用）
    status: Mapped[str] = mapped_column(String(16), default="available", index=True)
    fault_note: Mapped[str] = mapped_column(Text, default="")
    # 开关模拟器：manual / auto_success / auto_reject
    sim_mode: Mapped[str] = mapped_column(String(16), default="auto_success")
    sim_delay_seconds: Mapped[float] = mapped_column(Float, default=0.6)
    sim_drop_connect: Mapped[bool] = mapped_column(Boolean, default=False)  # 模拟接通回执丢失
    sim_drop_disconnect: Mapped[bool] = mapped_column(Boolean, default=False)  # 模拟断开回执丢失
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class DistributionBranch(Base):
    """虚构配电支路。同一时刻最多接一个“已确认”电源；各状态严格区分。"""

    __tablename__ = "distribution_branches"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(128))
    # planned 计划接线 / isolated 已隔离 / connected 现场已接通 / fault 故障 / offline 停用
    status: Mapped[str] = mapped_column(String(16), default="planned", index=True)
    # 当前已确认电源（切换事务期间可为旧源，且按“未知”处理）
    source_id: Mapped[int | None] = mapped_column(ForeignKey("power_sources.id"), nullable=True)
    # 方案计划接入的目标电源（未确认前 source_id 仍为空）
    target_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("power_sources.id"), nullable=True
    )
    # pending_connect / pending_disconnect 切换中
    pending_switch: Mapped[str] = mapped_column(String(24), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    source: Mapped["PowerSource | None"] = relationship(foreign_keys=[source_id])
    target_source: Mapped["PowerSource | None"] = relationship(foreign_keys=[target_source_id])


class PowerPlan(Base):
    """供电方案：把作业机与照明分配到电源与支路上（独立发电机 / 集中并联错峰）。"""

    __tablename__ = "power_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    permit_id: Mapped[int] = mapped_column(ForeignKey("permits.id"), index=True)
    # independent 独立电源 / centralized 集中供电
    strategy: Mapped[str] = mapped_column(String(16), default="independent")
    # proposed 计划 / applied 已申请 / approved 接线+送电审批通过 / active 已送电 /
    # suspended 电力暂停 / completed 已收工
    status: Mapped[str] = mapped_column(String(16), default="proposed", index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    tasks: Mapped[list["PowerTask"]] = relationship(
        back_populates="plan", cascade="all, delete-orphan", order_by="PowerTask.seq"
    )
    worker_orders: Mapped[list["PowerWorkOrder"]] = relationship(
        back_populates="plan", cascade="all, delete-orphan", order_by="PowerWorkOrder.id"
    )
    faults: Mapped[list["PowerFault"]] = relationship(
        back_populates="plan", cascade="all, delete-orphan", order_by="PowerFault.id"
    )


class PowerTask(Base):
    """用电任务：运行功率、启动功率、启动持续时间、依赖的配电支路。"""

    __tablename__ = "power_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("power_plans.id"), index=True)
    permit_id: Mapped[int] = mapped_column(ForeignKey("permits.id"), index=True)
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(24), default="machine")  # machine 作业机 / lighting 照明
    run_kw: Mapped[float] = mapped_column(Float, default=0.0)
    start_kw: Mapped[float] = mapped_column(Float, default=0.0)
    start_seconds: Mapped[float] = mapped_column(Float, default=60.0)
    # 启动窗口起点；为空表示尚未开始启动（排程顺序由 seq / 状态共同表达）
    startup_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # planned 计划 / queued 待启动 / starting 启动中 / running 稳态运行 / standby 备用 /
    # stopped 已停机 / cancelled 已取消
    status: Mapped[str] = mapped_column(String(16), default="planned", index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str] = mapped_column(Text, default="")

    plan: Mapped[PowerPlan] = relationship(back_populates="tasks")
    branch_links: Mapped[list["TaskBranch"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", order_by="TaskBranch.id"
    )
    startups: Mapped[list["PowerStartup"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", order_by="PowerStartup.id"
    )

    @property
    def is_lighting(self) -> bool:
        return self.kind == "lighting"


class TaskBranch(Base):
    __tablename__ = "task_branches"
    __table_args__ = (UniqueConstraint("task_id", "branch_id", name="uq_task_branch"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("power_tasks.id", ondelete="CASCADE"), index=True
    )
    branch_id: Mapped[int] = mapped_column(
        ForeignKey("distribution_branches.id", ondelete="CASCADE"), index=True
    )

    task: Mapped[PowerTask] = relationship(back_populates="branch_links")
    branch: Mapped[DistributionBranch] = relationship()


class PowerStartup(Base):
    """一次启动请求/占用：命令必须同时核验当前连接与瞬时启动功率。"""

    __tablename__ = "power_startups"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("power_tasks.id"), index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("power_plans.id"), index=True)
    branch_id: Mapped[int | None] = mapped_column(ForeignKey("distribution_branches.id"), nullable=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("power_sources.id"), nullable=True)
    start_demand_kw: Mapped[float] = mapped_column(Float, default=0.0)
    request_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    window_end_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # pending 核验/占用中 / granted 已许可 / running 已稳态 / rejected 拒绝 / cancelled 取消
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    denied_reason: Mapped[str] = mapped_column(Text, default="")
    cancelled_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    task: Mapped[PowerTask] = relationship(back_populates="startups")


class PowerWorkOrder(Base):
    """现场电工可确认的接线与送电任务（电工责任）。"""

    __tablename__ = "power_work_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("power_plans.id"), nullable=True)
    branch_id: Mapped[int] = mapped_column(ForeignKey("distribution_branches.id"), index=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("power_sources.id"), nullable=True)
    # connect 接线+送电 / disconnect 旧源断开
    kind: Mapped[str] = mapped_column(String(16), default="connect")
    # pending 待电工处理 / done 已确认 / rejected 现场退回 / loss 回执未知 / cancelled 取消
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    confirmed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    plan: Mapped["PowerPlan | None"] = relationship(back_populates="worker_orders")


class PowerFault(Base):
    """支路/电源故障事件：谁受影响、造成哪些作业暂停。"""

    __tablename__ = "power_faults"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(48), unique=True, index=True)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("power_plans.id"), nullable=True)
    branch_id: Mapped[int | None] = mapped_column(ForeignKey("distribution_branches.id"), nullable=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("power_sources.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(24), default="branch_fault")
    affected_task_ids: Mapped[str] = mapped_column(Text, default="")
    affected_permit_ids: Mapped[str] = mapped_column(Text, default="")
    # active 未排除 / cleared 已排除
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    cleared_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    plan: Mapped[PowerPlan | None] = relationship(back_populates="faults")


class SwitchReceipt(Base):
    """开关/接线回执。receipt_no 唯一保证重传幂等；pending 之后的未知必须显式处置。"""

    __tablename__ = "switch_receipts"

    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("power_work_orders.id"), nullable=True)
    branch_id: Mapped[int | None] = mapped_column(ForeignKey("distribution_branches.id"), nullable=True)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("power_sources.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(16), default="connect")  # connect / disconnect
    result: Mapped[str] = mapped_column(String(16), default="confirmed")  # confirmed / rejected
    # applied 已应用 / duplicate 重复 / stale 旧事务或已取消任务的回执 / loss 断开未知
    disposition: Mapped[str] = mapped_column(String(16), default="applied", index=True)
    source_tag: Mapped[str] = mapped_column(String(48), default="simulator")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
