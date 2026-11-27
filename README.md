# 高速养护占道作业协同平台（101 题交付）

面向高速养护调度员、现场员、班组与复核员的占道作业申请、现场布控、人员进退场与恢复通车确认平台，
并新增**夜间临时供电**：临时供电申请、配电连接审批、启动许可与断电处置（虚构功率与开关模拟器）。
**所有道路、桩号、入口、规则、控制设备、功率数值与开关均为虚构模拟资料，不连接任何真实交通或电气设施；
软件不做任何真实电气设计推断。**

技术栈：Vue 3 + Vite、FastAPI + SQLAlchemy、PostgreSQL 18；交付 Dockerfile / docker-compose。

---

## 1. 一键启动（Docker Compose）

```bash
cd /workspace/101-feature-4
docker compose up --build
```

启动后：

| 入口 | 地址 |
| --- | --- |
| 平台前端（Nginx） | http://localhost:8080 |
| 后端 API | http://localhost:8000/api/health |
| Swagger / OpenAPI | http://localhost:8000/docs |
| PostgreSQL | 127.0.0.1:5433（库/用户/密码 `highway101` / `ccdev` / `ccdev`） |

后端首次启动自动建表并写入虚构演示数据；调度员登录后可在右上角“重置演示数据”。

> 说明：本交付环境容器内没有 docker CLI，因此 Compose 镜像构建未在开发容器中实际执行；
> 已用 `python -c "yaml.safe_load(open('docker-compose.yml'))"` 校验编排文件语法，
> 应用本身均通过本机预装运行时 + 本机 PostgreSQL 真实验证（见第 6 节）。

---

## 2. 本地开发启动（不使用 Docker）

容器内已预装 Python 3.12.10、Node 22.14.0、PostgreSQL 18.1，且 PG 已在 `127.0.0.1:5432` 运行（管理员账号 `ccdev/ccdev`）。

```bash
# 1) 准备数据库（只需一次；ccdev 为超级用户）
PGPASSWORD=ccdev /opt/postgresql-18/bin/psql -h 127.0.0.1 -U ccdev -d ccdev \
  -c "CREATE DATABASE highway101;"   # 已存在则忽略报错

# 2) 后端
cd /workspace/101-feature-4/backend
/opt/python-3.12/bin/python3 -m venv .venv
.venv/bin/pip install -r requirements.txt \
  -i https://pypi.tuna.tsinghua.edu.cn/simple
.venv/bin/python -m app.seed --reset          # 建表 + 种子（含施工中的 C 任务）
DATABASE_URL="postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/highway101" \
  .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# 3) 前端（另开一个终端）
cd /workspace/101-feature-4/frontend
/opt/node-22/bin/npm install --registry=https://registry.npmmirror.com
/opt/node-22/bin/npm run dev
# 打开 http://127.0.0.1:5180 （/api 自动代理到 127.0.0.1:8000）
```

如当前用户对 `~/.npm` 无写权限（本评测容器即如此），追加 `--cache /tmp/npm-cache101`。

---

## 3. 测试账号（密码均为 `test1234`）

| 角色 | 账号 | 姓名 | 职责 |
| --- | --- | --- | --- |
| 调度员 | `dispatcher` | 周敏 | 批准/驳回申请、选择控制组织方式、临时撤销、重新核发、重置演示 |
| 现场员 | `field` | 石磊 | 接单布控，逐项确认警示/隔离/入口告知，操作布控模拟器 |
| 班组长（一班） | `crew` | 王强 | A/B 班组签到、人员清点、设备撤离、撤场登记 |
| 班组长（三班） | `crew3` | 陈丽 | C（第三车道）班组 |
| 复核员 | `reviewer` | 郑衡 | 通车前核查并签发（必须是另一个人，不能是批准调度员） |
| 现场电工 | `electrician` | 罗成 | 夜间供电：接线/送电与断开回执、启动许可、切换电源、登记故障 |

登录页可点击账号卡片快速填充。

---

## 4. 题目业务规则与本平台设计

### 4.1 虚构路段与资料

- 道路 `G99-XN 云岭高速`，云州→北岭东行单向，全长 6000m，每条单向道路 **3 条车道**。
- 7 个虚构入口：K0+800 青溪、**K1+820 石门坳（题眼）**、K2+100 长坡、K2+500 大桥匝道、K2+750 松林、K3+020 回龙、K4+050 竹箐。
- 四份种子申请：
  - **A = YG-2026-001**：一车道 K2+000–K2+400；
  - **B = YG-2026-002**：一车道 K2+600–K2+900；
  - **C = YG-2026-003**：三车道 K3+800–K4+200，种子数据已推进到“施工中”，首屏即可见第三车道同时被封闭；
  - **D = YG-2026-004**：三车道 K1+900–K2+200，与 A 同位置重叠，用于验证“同一位置最多封闭一条”的批准拦截。
- 夜间临时供电演示另含两份专用已批准许可（不与 A/B/C/D 状态耦合）：
  - **YG-2026-101**：二车道 K4+500–K4+650，**独立双电源**方案（GEN-01/GEN-02 各带一台机 + 1kW 照明，两台机并发启动）；
  - **YG-2026-102**：二车道 K5+200–K5+450，**集中供电**方案（GEN-03 主用、GEN-04 备用，先启机稳态、第二台待启动）。
- 4 台虚构 16kW 发电机 `GEN-01…GEN-04`，只登记额定容量与开关模拟行为。

### 4.2 控制组织方式：两种都实现，默认选择“精确分段 + 引用计数”

| 方式 | A 实际控制 | B 实际控制 | 联合长度 | 共享段 | K1+820 入口 |
| --- | --- | --- | --- | --- | --- |
| **精确分段（默认选用）** | 1850–2550 | 2450–3050 | **1200m**（1850–3050） | 2450–2550（100m） | 1850 > 1820，**不纳入** |
| **100m 单元向外取整** | 1800–2600（U18–U25） | 2400–3100（U24–U31） | **1300m**（1800–3100） | 2400–2600（200m） | 外包起点 1800 ≤ 1820，**必须告知确认** |

**为什么选精确分段作为主方式**：本题的核心矛盾是多份占道任务共用一段防护时的引用与解除责任。
按所有生效修订的端点把路段切成原子区段（A/B 得到 1850–2450、**2450–2550 共享**、2550–3050），
每个区段维护对“许可 + 控制修订”的有效引用（`control_zones` / `zone_refs`），可以精确回答：

- 实际封闭范围是哪些区段、各被谁引用；
- A 先撤而 B 未退时，共享段引用数仍为 2，不能随 A 解除，也不能生成 A 的恢复通车确认；
- 连通的共享关系构成“联合通车组”，必须组内全部撤场后由复核员一次签发联合确认。

同时平台完整支持**百米外包模式**（新建/批准时可切换，设备按 `U18` 等固定单元编号命名），
因为固定单元便于现场按既有编号操作，代价是向外取整会多封闭出入口——K1+820 入口在两种模式下的差异已在接口与 UI 中落地。

**“实际封闭入口一个不漏”**：入口告知清单按“组织后的实际控制区间”生成，而不是按最小理论边界。
因此百米外包模式下 K1+820 的 E02 一定会出现在告知与逐项确认清单中。

### 4.3 状态机与强制门禁

```
submitted ──调度员批准──▶ approved(R1，生成清单/设备/区段引用)
   │                        │  所有警示/隔离/入口告知确认生效
   └─驳回─▶ rejected         ▼
                          active（班组签到，人员/设备在册）
                             │ 全员清点退场 + 设备撤离
                             ▼
                          withdrawn ──联合组全部 withdrawn──▶ reviewer 签发 opening ──▶ opened（区段释放、解除指令下发）

approved/active/withdrawn ──临时撤销──▶ revoked（当前修订 cancelled，引用重算）
revoked ──重新核发──▶ approved（R+1，清单全部重新确认；旧 R 回执一律 stale）
```

硬规则（后端强制，不只是前端按钮）：

1. 作业区间与生效中申请重叠 → 批准/重新核发返回 409（同一位置最多封闭一条车道；防护区间允许重叠以产生共享控制）。
2. 签到开工必须当前许可有效 **且** 当前修订全部必需控制项 `confirmed`，否则 409 并列出缺失项。
3. 撤场必须在场人员为 0、在场设备为 0，否则 409 并列出具体人员姓名/设备。
4. 联合通车核查：通过共享有效引用求连通组；组内任一许可未 `withdrawn` 或仍有人/设备/缺确认 → `can_open=false`，
   **不创建 `OpeningConfirmation` 记录**；复核员不能是组内任一许可的批准人。
5. 所有指令/回执携带 `permit_id + revision_no`；回执按 `receipt_no` 唯一做幂等（重复 → `duplicate`，状态不变），
   修订不是当前有效修订 → `stale`（只留痕，绝不应用、绝不重开旧许可）。

### 4.4 可延迟、拒绝、重传的布控模拟器

“📡 布控模拟器”页与每个布控条目内联控件支持：

- 每台虚构设备设置 `自动成功 / 自动拒绝 / 人工触发` 与 0–30s 延迟（后端守护线程到时用独立会话回回执）；
- 对每条指令“立即/延迟回成功、回拒绝”；
- 对任一回执或指令“重传同一回执” → 验证幂等 `duplicate`；
- “注入迟到/旧修订回执”：任选许可与修订号（如撤销重核后的 R1、幽灵 R99），可延迟 3s，验证 `stale`。

### 4.5 夜间临时供电（虚构功率 + 开关模拟器）

> 本节所有功率数值与开关行为均为**虚构模拟**，用于建立应用规则，软件不据此推断任何真实电气设计。
> 配电连接审批、送电回执、启动许可都是流程与状态约束，不等于真实带电作业。

**数据模型**：`PowerSource`（电源，额定容量）、`DistributionBranch`（配电支路）、`PowerPlan`（供电方案）、
`PowerTask`（用电任务：运行功率 / 启动功率 / 启动持续时间 / 依赖支路）、`PowerStartup`（启动占用）、
`PowerWorkOrder`（电工接线/断开工单）、`PowerFault`（故障）、`SwitchReceipt`（开关回执）。

**状态区分（不混用）**：

| 对象 | 状态 |
| --- | --- |
| 支路 | `planned` 计划接线 / `isolated` 已隔离 / `connected` 现场已接通 / `fault` 故障（另有 `offline` 停用；切换中 `pending_switch` 单独记录） |
| 任务 | `planned / queued / starting / running / standby / stopped / cancelled` |
| 方案 | `proposed / applied / approved(配电连接已审批) / active(已送电) / suspended(断电) / completed` |

**题目算例（两台 16kW 发电机、两台作业机各 8kW 启动 60s / 稳态 4kW、照明合计 2kW）**：

| 比较项 | 独立双电源 | 集中供电 |
| --- | --- | --- |
| 支路分配 | GEN-01→机1 + 1kW 照明；GEN-02→机2 + 1kW 照明 | GEN-03→机1、机2、照明 2kW（GEN-04 备用） |
| 同时启动 | 各 8+1=**9kW ≤ 16kW**，可并行 | 8+8+2=**18kW > 16kW**，禁止 |
| 错峰启动 | 不需要 | 先启 8+2=10kW 稳定后，再启 4+8+2=**14kW**，稳态共 **10kW** |
| 在役电源 | 2 台 | 1 台（1 台备用） |
| 单源故障影响 | 仅该电源的 1 台机 + 1kW 照明 | 两台机 + 全部 2kW 照明，需人工切换 |

接口 `/api/power/comparison` 返回上述数值，UI“供电方式比较”表直接展示；`启动命令`核验的始终是
**当前负载 + 本机瞬时启动功率 ≤ 额定**，而不是“把运行功率求和当作所有时刻负载”。

**后端强制的硬规则**：

1. **启动许可 = 当前连接 + 瞬时功率**：`POST /api/power/tasks/{id}/startup` 同时校验（a）任务依赖支路均为
   `connected` 且无 `pending_switch`；（b）集中供电必须按 `seq` 顺序，前一台 `running` 后才允许下一台；
   （c）`电源当前瞬时负载 + 本机启动功率 ≤ 额定`。任一不满足返回 409 并给出具体数值（当前负载/启动峰值/额定）。
2. **启动中取消**：`cancel-startup` 释放启动峰值占用、任务转 `stopped`；恢复必须走 `resume` 重新确认支路。
3. **支路单电源不变量**：一条支路任一时刻最多一个“已确认”电源；切换时必须先取得旧源断开回执，再确认新连接。
4. **切换事务**：`switch` 同时生成“旧源断开”与“新连接”两张工单；断开回执未到 → 拒绝确认新连接；
   断开回执丢失（`loss`）→ 支路 `pending_switch=disconnect_unknown`，仍拒绝新连接，直到现场复核“旧源已断”；
   旧源仍带电时取消整笔切换。
5. **故障/断电后的恢复**：故障排除后支路回到 `isolated`，须重新接线送电并重新 `resume` 才能恢复任务；
   不能因为“发电机恢复”就把所有工序改为可开。照明支路故障会使对应主任务 `permit.power_hold=true`，
   `check-in` 被 409 拒绝（标注 `power_hold`）；须电工重新送电、照明运行、并由现场员 `confirm-power-ready`
   显式重新确认后才解除。
6. **回执处置**：`SwitchReceipt` 按 `receipt_no` 唯一幂等（重复 `duplicate`），旧事务/已取消工单回执 `stale`，
   只留痕不改变支路与任务状态。

---

## 5. 页面与操作走查

| 页面 | 内容 |
| --- | --- |
| 登录 | 六类测试账号一键填充（含现场电工） |
| 路段总览 | SVG 路段图：三车道、作业区、每份许可控制范围与理论边界、原子引用区段（紫色共享 ×N 引用）、入口标记及告知确认进度；1200/1300m 策略说明；KPI |
| 占道申请与审批 | 列表/状态筛选/新建（表单内实时预览防护与落入入口）；详情页批准选策略、驳回、临时撤销、重新核发 |
| 申请详情 | ①布控逐项确认 ②班组进退场 ③通车核查 ④修订时间线与本许可回执流 |
| 现场布控确认 | 跨许可的待确认清单、内联模拟器操作 |
| 班组进退场 | 签到、单人/一键清点退场、设备撤离、撤场门禁提示 |
| 复核通车 | 联合组核查表、共享段、阻塞的具体人员/动作、签发联合确认、历史确认表 |
| 布控模拟器 | 设备配置、指令队列、回执流、旧回执注入 |
| 夜间临时供电 | 电源瞬时负载/余量、独立与集中方式比较、供电方案（申请→配电连接审批→电工接线送电）、用电任务启动/取消/停机/恢复、支路切换与断电、故障与主任务供电联动、开关模拟器与回执流 |

**题目五个验证点的手工路径**（建议按 `scripts/verify_api.py` 的顺序）：

1. **第三车道同时被另一任务封闭**：首屏 C 即在第三车道施工，路段图 K3+650–K4+350 为生效独占区段；
   批准 D 会被 409 拦截。
2. **许可临时撤销**：对任一 approved 许可“临时撤销”→ 班组签到被拒；模拟器注入 R1 解除回执显示 `stale`；
   调度员“重新核发”为 R2，旧 R1 回执仍 `stale`，新清单须全部重认。
3. **A 先撤 B 未退**：A 班组先“一键清点全部退场”（可先不点设备撤离观察设备阻塞）→ 撤场成功；
   复核页对 A 核查显示 `can_open=false`、B 仍施工、共享段 K2+450–K2+550 与所需动作；
   此时不能签发，路段图共享段仍为紫色 `×2引用`。
4. **入口确认未到**：批准 A 后，故意不确认“大桥匝道入口 E04”，班组签到会被 409 拒绝并列出该入口告知项；
   确认后即可开工。切换/新建百米外包任务可看到 K1+820 石门坳入口必须确认。
5. **旧解除回执晚到**：通车后在模拟器对 remove 指令回回执、再“重传”得到 `duplicate`；
   注入 R1/R99 旧解除回执得到 `stale`，A 始终保持“已恢复通车”，不会被重开。

**夜间临时供电 6 个验证点的手工路径**（建议按 `scripts/verify_power.py` 的顺序，电工账号 `electrician`）：

1. **独立可并发、集中须错峰**：种子已送电两套夜间方案——`YG-2026-101` 独立（两台机都在启动、
   GEN-01/02 各 9kW），`YG-2026-102` 集中（先启机稳态、第二台待启动）。在后者点“申请启动”，
   返回峰值 14kW ≤ 16kW；点模拟器/推进使启动窗口结束后负载 10kW。
2. **两机同时启动超额**：集中方案两台同时启动为 18kW>16kW；第二台在前一台 `starting` 时申请启动会被 409，
   提示“两机并发启动会叠加启动峰值”。
3. **切换电源回执互锁**：先把独立方案作业机停机 → 支路“切换电源”选 GEN-04 → 生成断开+连接两张工单；
   直接确认新连接被拒；对断开工单“模拟回执丢失” → 支路“断开未知”，仍拒绝；现场“复核旧源已断”后才能确认新连接。
4. **照明支路故障 → 主任务受限**：对某照明支路“故障”，对应主许可 `power_hold=true`、班组签到被 409；
   “排除故障”后支路隔离、须重新送电；只恢复电源不恢复任务（`resume` 被拒），电工送电+照明运行+
   现场员“重新确认供电”后才解除。
5. **启动中取消**：集中方案第二台“申请启动”后“启动中取消”，主电源回到 6kW（启动峰值释放）。
6. **旧回执晚到 / 重传**：回执流“重传”得到 `duplicate`；对已完成工单注入旧回执得到 `stale`，支路状态不变。

---

## 6. 已实际执行的验证与结论

以下均在本容器内真实执行（PostgreSQL 18.1 @127.0.0.1:5432，库 `highway101` / `highway101_test`）：

### 6.1 后端自动化测试（真实 PostgreSQL 测试库 + FastAPI TestClient）

```bash
cd /workspace/101-feature-4/backend
DATABASE_URL="postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/highway101_test" \
  .venv/bin/python -m pytest tests/ -q
```

实际结果：**15 passed**。其中：

- `tests/test_geometry.py`：1850–2550 / 2450–3050、精确联合 1200m、外包 1800–2600 / 2400–3100、
  联合 1300m、K1+820 差异、原子切分；
- `tests/test_scenarios.py`：一个完整 E2E 用例覆盖上述全部五个验证点 + 职责分离 403 + 百米外包 E02；
- `tests/test_power.py`（8 项）：算例比较数值（独立 9/5、集中 18>16、10/14/10）、独立并行与集中错峰、
  两机并发启动瞬时峰值/启动顺序、切换电源旧断开→新连接与断开丢失不双接、照明故障主任务 power_hold
  与恢复须重新确认、启动中取消释放峰值、旧回执 stale / 重传 duplicate、支路单电源不变量。

### 6.2 对真实运行服务的 50 项 HTTP 核验

```bash
cd /workspace/101-feature-4/backend
DATABASE_URL="postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/highway101" \
  .venv/bin/uvicorn app.main:app --port 8000 &
/opt/python-3.12/bin/python3 /workspace/101-feature-4/scripts/verify_api.py http://127.0.0.1:8000
```

脚本先调用重置接口恢复基线，再走完全部流程。最近一次实际运行结果：

```
结果：50 通过，0 失败
```

覆盖：几何数值、C 第三车道并行、D 冲突 409、模拟器拒绝/重做/延迟确认、入口缺失 409、
共享段引用数 2 与 1200m、撤销/重核/stale、人员 6 人与设备 5 台阻塞明细、A 先撤阻塞通车、
联合通车与区段释放、C 不受影响、duplicate 幂等、幽灵修订 stale、K1+820/E02 外包入清单。

### 6.2b 夜间临时供电 37 项 HTTP 核验

```bash
cd /workspace/101-feature-4/backend
DATABASE_URL="postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/highway101" \
  .venv/bin/uvicorn app.main:app --port 8000 &
/opt/python-3.12/bin/python3 /workspace/101-feature-4/scripts/verify_power.py http://127.0.0.1:8000
```

脚本同样先重置演示数据。最近一次实际运行结果：

```
结果：37 通过，0 失败
```

覆盖：算例 9/5、18>16、10/14/10 与 60s 错峰等待；种子独立两机并行启动与 GEN-01/02 各 9kW；
集中先启稳态后次台峰值 14kW 与错峰后 10kW；切换电源生成双工单、旧断开未到拒新连接、断开丢失
`loss` 不双接、复核旧源已断后新连接成功且支路仅一个电源；照明支路故障→主任务 `power_hold`→签到 409→
排除故障须重新送电→仅恢复电源不足→电工送电+恢复照明+重新确认供电解除；启动中取消释放峰值；
旧回执 `stale` / 重传 `duplicate` 且不改变支路。

### 6.3 前端验证

- `npm run build`（Vite 生产构建）实际成功，全部 SFC 编译通过（含新增 `PowerBoard.vue`）；
- `node scripts/ui-ssr-smoke.mjs` 用 Vite SSR + 真实 `/api/board` 与 `/api/power/overview` 数据渲染全部
  9 个视图（含夜间临时供电页）与路段图，实际输出 **SSR_SMOKE_OK**；
- `npm run dev` 实际启动，`http://127.0.0.1:5180/` 返回页面且 `/api/health` 代理正常；
- 夜间临时供电页的后端交互（方案申请→配电连接审批→电工送电→启动许可/取消→切换电源→故障→主任务
  power_hold→重新确认供电）已由 `scripts/verify_power.py` 的 37 项真实 HTTP 调用覆盖；
  本轮容器内无 headless 浏览器，故夜间供电页未做浏览器像素级点击走查。
- （上一轮交付记录）曾用 Playwright + headless Chromium 对占道作业主流程做**真实点击走查**：
  调度员登录看到 1200m/石门坳 → 批准 A 生成 8 项清单 → 现场员逐项确认 → 班组长签到按钮变可用 →
  撤场被门禁拦截并列出 6 名在场人员 → 一键清点 → 5 台设备撤离 → 撤场成功 → 复核员识别联合组；
  全程 0 个 JS 运行时错误，并修复了条目排序漂移与粗粒度区段残留两个问题。

---

## 7. 目录结构

```
/workspace/101-feature-4
├── docker-compose.yml          # db + backend + frontend(nginx) 一键启动
├── .env.example
├── scripts/verify_api.py       # 50 项占道作业 HTTP 场景核验（纯标准库）
├── scripts/verify_power.py     # 37 项夜间临时供电 HTTP 场景核验（纯标准库）
├── backend/
│   ├── Dockerfile  requirements.txt
│   ├── app/
│   │   ├── main.py  config.py  db.py  models.py  security.py
│   │   ├── serializers.py  seed.py
│   │   ├── routers/            # auth/permits/field/crew/review/simulator/board/power
│   │   └── services/           # geometry(纯函数) / zones(引用对账) /
│   │                           # receipts(幂等+判旧) / planning / workflow /
│   │                           # power(功率/启动/切换/故障/主任务联动)
│   └── tests/                  # pytest 15 项（含 test_power.py 8 项）
└── frontend/
    ├── Dockerfile  nginx.conf  vite.config.js
    ├── scripts/ui-ssr-smoke.mjs + ssr-entry.js
    └── src/
        ├── App.vue AppLayout.vue router.js store.js api.js toast.js
        ├── components/RoadDiagram.vue ChecklistPanel.vue CrewPanel.vue OpeningPanel.vue
        └── views/              # Login/Dashboard/Permits/PermitDetail/Field/Crew/Review/PowerBoard/Simulator
```
