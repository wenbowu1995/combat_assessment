# WarReport（战损仪表）

游戏内 MOD：**只看数字，不给打法建议**。战前按“玩家可见规则”列出候选遭遇并推演掉血分布；进战斗自动记录，战斗结束自动对照。

依赖：
- SpireMentor MOD（反射调用 `SpireMentor.SimStateCopy.BuildState` 读取当前状态；必须已加载）
- 本仓库的 `war_server.py`（8765）：候选规则 / 调用推演 / 记录 / 战后对照
- SpireMentor 工作台后端 **8077**（自动推演，4 个 worker，慢但无感）和 **8078**（手动刷新 + BOSS 预测，12 个 worker，快）
- `sts2-pycli` 的 `.venv`（Python 3.13）+ `sts2_rs`

## 使用

1. 启动：`scripts\sts2-war-report\start-war-report-background.bat`（推荐，隐藏后台；依次拉起 8077 自动后端、8078 快速后端、8765 服务），或旧的 `start-war-report.bat`（保留窗口）。完整安装步骤见仓库根目录的 `INSTALL.md`。
2. 重启游戏，加载 `mods\WarReport\`。
3. **地图选节点界面按 F3** 打开面板：
   - 状态行：角色/进阶/幕/层/HP/牌/遗物/药水
   - 每个下一节点（同类型节点只显示一次）显示按规则推算的候选遭遇（中文名，不读隐藏队列）
   - 自动在后台推演**全部候选**：普通怪 10 起手 / 精英 30 / Boss 30；结果四列表格 `遭遇 | 胜率 | 中位 | P90`
   - `刷新` 重新读取状态并重算
4. **进入战斗第一回合**：自动在后台记录本场预测（用状态里的 `encounter_id` 作为实际遭遇；按 `room_type` 选 10/30/30 起手），并写入已打历史。
5. **战斗结束（含死亡/游戏结束画面）**：自动弹出结算：`战后：实际掉 x HP（前→后）`；候选行显示 `胜率 / 中位 / P90 / 第几百分位`。**结算立即显示**（`/api/war/post` 马上返回）；之后独立后台请求 `/api/war/boss`（MCTS 30 起手）算完再用一行 `本幕BOSS（{名字}）：胜率 x%` 追加到同一段文字末尾。没有手动结算按钮。
   - 游戏结束画面（`advice_for=game_over`）的 state 没有 `run_state`，MOD 会直接从游戏读取玩家当前 HP（死亡=0，通关=剩余 HP）并随请求发送 `hp_now`；死亡时按 HP 归零结算。
6. 其他界面打开面板会提示“请在地图选节点界面按 F3”。

## 服务状态提示（常驻，无需打开 F3）

MOD 每 5 秒请求 `GET http://127.0.0.1:8765/api/war/health`，屏幕顶部显示一条带描边的警告；一切正常时隐藏：

| 情况 | 屏幕提示 |
|---|---|
| 8765 服务未启动/超时 | `WarReport 服务未启动（8765）：本局战损与预测不会保存` |
| 8765 正常但 `db=false` | `MySQL 未启动：本局战损不会保存（请启动 MySQL84 服务）` |
| 8077/8078 有未监听的 | `推演后端未启动（8077 自动 / 8078 快速）：预测可能失败` |

`/api/war/health` 返回 `{"ok": true, "db": bool, "db_error": 文本或 null, "sim_auto": bool, "sim_fast": bool}`。`ok` 只表示 8765 能应答；战损能否真正写入看 `db`。MySQL84 服务启动后下一轮探测（≤5 秒）警告会自动消失，无需重启游戏或服务。旧版服务端没有 `db`/`sim_*` 字段时，MOD 只把 `ok` 当作服务可用，不会误报数据库状态。

## 数据记录（MySQL，自动数据）

自动战斗数据写入 MySQL 数据库 `warreport`，表结构见 `scripts/sts2-war-report/schema.sql`（表和列都带中文 COMMENT，可直接在客户端看到中文名）：

- `runs`：每局游戏一行
- `fights`：每场自动战斗一行 —— 自动预测胜率/中位掉血/P90/模拟平均回合数、实际掉血、百分位、实际回合数；SL 维度 `attempt_no`（第几次尝试）、`is_sl`（是否SL重打）、`retry_of_fight_id`（上次同场的 fight_id）。判定：同一对局、同一层、同一遭遇再次开战 → 第2次起 is_sl=1
- `fight_cards` / `fight_relics` / `fight_potions`：每场战斗开始时的牌组/遗物/药水快照
- `boss_checks`：自动结算后计算的本幕 BOSS 胜率（boss id 默认用 `map.boss.id`；只有 `awaiting_second_boss=true` 的第二 BOSS 阶段改用 `Act.SecondBossEncounter`；失败诊断写 `tmp/sts2-war-report/boss_diag.jsonl`，MOD 端临时跟踪写 `%LOCALAPPDATA%\WarReport\boss_trace.log`）。**BOSS 战开战预测和本幕 BOSS 评估都用 30 起手**（`WAR_BOSS_TRIALS` 可调）；刚打完 BOSS 不再评估（A10 第一只终幕后对第二只保留）
- `runs.outcome`：`death` 被击杀、`victory` 通关（VictoryRoom）、`abandoned` 放弃（`RunManager.IsAbandoned`，覆盖游戏内菜单/主界面放弃）

**兼容性兜底**：模拟器内容表不认识的遗物/药水/卡牌（如 `DOWSING_ROD` 寻龙尺）在推演时会被忽略并打印日志，不会让整场预测失败。**只记自动数据；手动 F3/刷新候选不记。** 连接信息读 `%LOCALAPPDATA%\WarReport\db.json`（host/port/user/password/database），Python 需 `PyMySQL`、`cryptography`。

`scripts/sts2-war-report/views.sql` 提供统计视图：`v_fight_detail`、`v_run_summary`、`v_room_type_stats`、`v_encounter_stats`、`v_sl_fights`、`v_boss_checks`、`v_run_progress`、`v_analysis_cost`、`v_run_curve`（`mysql ... warreport < views.sql` 导入）。单局曲线图用同目录的 `war_curve.py --run <id|latest>` 生成（PNG + Excel 友好的 CSV + JSON）。

## 规则与口径

- 候选池：当前幕的遭遇池；前 NUM_WEAK（第1幕3/第2幕2/第3幕2）场怪物房从 Weak 池抽，其余从 Normal 池；**无放回袋、抽空重装**；相邻不重复（目前仅同名，同 tag 未做）。
- 已打历史：只看本局 `run_seed` 的 `fought` 记录（进入战斗自动写入）；旧局/预测记录不计入。没记录到的场次候选会偏宽（保守）。
- 预测：MCTS，每步 400 次模拟；seed 1..N 是 N 个不同起手；掉血为净值（含 Burning Blood 战后回 6）。
- 基准是**全知（Clairvoyant）MCTS**：知道该起手的真实牌堆顺序与 RNG（有意如此，作为接近“全知”的强基准）。所以它比公平信息玩家/Instinct 更乐观；百分位是相对这个强基准。
- 开局有选择类遗物（如赌徒筹码 Gambling Chip）时，目前按“跳过/不弃牌”处理（预测略保守，不再出现全 0）。
- 百分位 = 模拟掉血 < 实际 的比例；越低越好；结果含牌运，不是纯操作评分。

## 文件

- `projects/sts2/sts2-war-report/WarReportMod.cs` — 游戏内 MOD（C#，F3 面板/自动监控/异步 HTTP）
- `projects/sts2/sts2-war-report/WarReport.json` — MOD manifest
- `scripts/sts2-war-report/war_report.py` — 候选规则、MCTS 调用、起手构建（含 pending-choice 修复）
- `scripts/sts2-war-report/war_server.py` — 8765 HTTP 服务
- `scripts/sts2-war-report/recover_unsaved.py` — 数据库停掉期间未入库对局的恢复脚本（见该目录 README）
- `scripts/sts2-war-report/start-war-report.bat` / `start-workbench-fast.ps1` — 启动脚本
- `docs/sts2/war-report-ui-text.md` — 界面文案（可润色）

## 已知限制

- 只支持标准模式、游戏 v0.115.0（引擎版本支持）。
- 自动记录只在检测到 `advice_for=combat_action` 且 round<=1 时做一次；MOD 在战斗中才加载/第一次看到这场时不会记录 → 该场无自动结算（下一场恢复）。
- 依赖 SpireMentor 内部反射接口 `SimStateCopy.BuildState`；SpireMentor 缺失或签名变了会读不到状态。
- 依赖三个本地进程与 Python venv，不是一键安装包。
- 未接入同 tag 不连续规则；未做纯操作评分（同起手对照）；牌组评估未做。
- 中文遭遇名来自从本机游戏 pck 提取的 `localization_zhs_v0.115.0`（游戏文本，发布时不要随包分发；让玩家从自己的游戏提取或回退英文名）。
