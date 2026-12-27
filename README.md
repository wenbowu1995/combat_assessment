# Combat Assessment（战损仪表 / WarReport）

《杀戮尖塔 2》（Slay the Spire 2）的游戏内数据工具：**只看数字，不给打法建议。**

- 战前：在地图选节点界面按 F3，按“玩家可见规则”列出下一节点的候选遭遇（中文名），自动用 MCTS 推演全部候选，给出 `胜率 / 中位 / P90`。
- 战中：进入战斗第一回合时自动在后台记录一份战前预测（用实际遭遇的 `encounter_id`）。
- 战后：战斗结束（包括死亡/游戏结束画面）自动弹出结算：实际掉血、各候选的胜率/中位/P90/百分位；随后再追加本幕 BOSS 胜率（独立后台请求，不拖住结算）。

需要同时使用 [SpireMentor](https://github.com/tfriedel/spire-mentor) 的 MOD 与本地模拟器。本仓库**不包含** SpireMentor 的源码、权重或游戏本体内容。

## 功能说明

| 界面/时机 | 行为 |
|---|---|
| 地图选节点界面，按 **F3** | 显示角色状态；每个下一节点（同类型节点只显示一次）按规则给出候选遭遇；自动在后台推演全部候选并列为四列表格 `遭遇 / 胜率 / 中位 / P90`。`刷新` 按钮重新读状态重算。 |
| 进入战斗第一回合 | 自动记录本场预测：普通怪 10 起手 / 精英 30 / Boss 50 个不同起手，MCTS。并写入本局的已打历史。 |
| 离开战斗（胜利/死亡） | 自动结算并弹出面板：`战后：实际掉 x HP（前→后）`，每行 `怪名：胜率 w% · 中位 m · P90 p → 第 q 百分位`。约 4 秒后追加 `本幕BOSS（名字）：胜率 w%`（刚打完的就是本幕 Boss 时不显示，避免“重打已击败 Boss”的误导）。 |

## 数据记录

自动战斗数据写入 MySQL（数据库 `warreport`，表结构见 [`scripts/sts2-war-report/schema.sql`](scripts/sts2-war-report/schema.sql)，表/列均带中文注释）。只记录**自动**数据：

- `runs`：每局游戏一行
- `fights`：每场自动战斗一行（自动预测胜率/中位掉血/P90、实际掉血、百分位、实际回合数、模拟平均回合数；`attempt_no` 第几次尝试、`is_sl` 是否 SL 重打、`retry_of_fight_id` 上次同场的 fight_id）
  - **SL 判定**：同一 `run_id`、同一 act/floor、同一 `encounter_id` 再次开战 → 第 2 次起 `is_sl=1`、`attempt_no` 递增。覆盖读档/回退重开同一场战斗；地图上无战斗的 SL、换了遭遇的重打、SpireMentor 单回合 Ctrl+Z 暂不识别。
- `fight_cards` / `fight_relics` / `fight_potions`：每场战斗开始时的牌组/遗物/药水快照
- `boss_checks`：自动结算后的本幕 BOSS 胜率
- `runs.outcome`：`unknown` 进行中 / `death` 被击杀（game_over 且 HP=0）/ `victory` 通关（VictoryRoom）/ `abandoned` 放弃（游戏内菜单或主界面的放弃，`RunManager.IsAbandoned`）；通关/放弃由 MOD 调 `/api/war/runend` 写入。**主界面放弃若发生在重启之后、MOD 还没见过这局的种子**：客户端发空种子 + abandoned，服务端把最新一条 `outcome='unknown'` 的对局标为 abandoned。

**BOSS 胜率**的 boss id：默认沿用状态里的 `map.boss.id`；**仅当 `awaiting_second_boss=true`（A10 终幕第一只 BOSS 已打完）**时由 MOD 从游戏的 `Act.SecondBossEncounter` 取第二只 BOSS 的 id。取不到/请求失败会写 `tmp/sts2-war-report/boss_diag.jsonl` 与 `boss_diag_state.json`；MOD 端临时诊断在 `%LOCALAPPDATA%\WarReport\boss_trace.log`（排查完可删）。**本幕 BOSS 评估默认 30 起手**（原 50；环境变量 `WAR_BOSS_TRIALS` 可调，如 20/50）。刚打完 BOSS 后不再马上评估（A10 第一只终幕后对第二只的评估保留；终幕第二只打完/普通幕 BOSS 打完不评估）。各分析的次数/起手数可看 `v_analysis_cost` 视图。

**兼容性兜底**：`build_start_wire` 遇到模拟器内容表不认识的遗物/药水/卡牌（例如 2026-12-27 的 `DOWSING_ROD` 寻龙尺——它只是获得时加一张 `DOWSING` 任务卡，卡本身模拟器认识）会**在本次推演中忽略该项并打印一行日志**，而不是让整场预测 500；其余牌/遗物照常模拟。

**手动 F3/刷新候选不记入数据库**。数据库连接读取 `%LOCALAPPDATA%\WarReport\db.json`（`host/port/user/password/database`；也可用 `WARREPORT_DB_*` 环境变量覆盖）。Python 侧需要 `PyMySQL` 与 `cryptography`。

`scripts/sts2-war-report/views.sql` 提供 7 个统计视图（导入：`mysql -u warreport -p warreport < scripts/sts2-war-report/views.sql`）：
`v_fight_detail`（每场明细，含 win_pct/turns_diff/sl_label/用时）、`v_run_summary`（每局总结）、`v_room_type_stats`（按 Monster/Elite/Boss）、`v_encounter_stats`（按遭遇）、`v_sl_fights`（SL 重打）、`v_boss_checks`（本幕 BOSS 胜率记录）、`v_run_progress`（累计掉血曲线）、`v_analysis_cost`（开战预测按房间类型 + 本幕 BOSS 评估：次数 / 总起手数 / 平均起手）。

### 在另一台机器上准备 MySQL（8.0+）

1. 安装 MySQL Server（本项目实测 8.4.9；需 8.0+，因为用了 `utf8mb4_0900_ai_ci` 排序规则）。
2. 用 root 登录 mysql，建库建账号：
   ```sql
   CREATE DATABASE warreport CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
   CREATE USER 'warreport'@'localhost' IDENTIFIED BY '你的密码';
   GRANT ALL PRIVILEGES ON warreport.* TO 'warreport'@'localhost';
   FLUSH PRIVILEGES;
   ```
3. 导入表结构（含表、列中文 COMMENT）：
   ```
   mysql -u warreport -p warreport < scripts/sts2-war-report/schema.sql
   ```
4. 新建 `%LOCALAPPDATA%\WarReport\db.json`（或 `tmp/sts2-war-report/db.json`）：
   ```json
   {"host":"127.0.0.1","port":3306,"user":"warreport","password":"你的密码","database":"warreport","charset":"utf8mb4"}
   ```
   也可以用环境变量 `WARREPORT_DB_HOST/_PORT/_USER/_PASSWORD/_DATABASE` 覆盖。
5. 在 sts2-pycli 的 venv 里安装 Python 驱动：
   ```
   uv pip install --python tools\spire-mentor\sts2-pycli\.venv\Scripts\python.exe pymysql cryptography
   ```
6. 启动 `scripts\sts2-war-report\start-war-report.bat`。写库失败只在服务端打印 traceback，不影响预测/结算显示。

> 写库用的是 **MySQL**（PyMySQL，SQL 里用了 MySQL 的 ENUM / DECIMAL / DATETIME(3) / ON DUPLICATE KEY UPDATE / `utf8mb4_0900_ai_ci`）；换 SQLite 或 PostgreSQL 需要改代码。连接不是 URL，而是 `db.json` 里的 host/port/user/password/database（默认连 `127.0.0.1:3306`）。


**口径**

- 候选池：当前幕的遭遇池；每幕前 3/2/2 场怪物房从 Weak 池抽，之后从 Normal 池；无放回袋、抽空重装；相邻不重复（目前只排除同名，未接同 tag）。
- 已打历史：只看**本局种子**的 `fought` 记录（进战斗自动写入）。没记录到的场次候选会偏宽（保守）。
- MCTS：每步 400 次模拟；`seed 1..N` 是 N 个不同起手；掉血为净值（含 Burning Blood 战后回 6）。
- **基准是全知（Clairvoyant）MCTS**：模拟时知道该起手的真实抽牌堆顺序与 RNG（有意如此——作为接近“全知”的强基准，不是公平信息玩家）。因此胜率/掉血比公平信息玩家或 Instinct 更乐观；百分位是相对这个强基准而言。
- 开局带选择类遗物（如赌徒筹码 Gambling Chip）时，目前按“跳过/不弃牌”处理（预测略保守）。
- 百分位 = 模拟掉血 < 实际 的比例；**越低越好**；结果含起手牌运，不是纯操作评分。
- 候选来自玩家可见规则 + 本局已打记录，**不读取种子隐藏的预生成队列**。

## 目录结构

```
projects/sts2/sts2-war-report/    游戏内 MOD（C#）：WarReportMod.cs / WarReport.csproj / WarReport.json
scripts/sts2-war-report/          war_report.py（候选规则 + MCTS 调用）、war_server.py（8765 HTTP 服务）、war_db.py（MySQL 写入）、schema.sql（建表 DDL）
scripts/sts2-war-report/start-war-report.bat / start-workbench-fast.ps1   启动脚本
scripts/spire-mentor/             SpireMentor 工作台启动包装脚本（start-workbench.bat / .ps1）
docs/sts2/war-report-ui-text.md   界面文案
```

## 依赖与准备

本项目是在 Windows 上开发/验证的（游戏 v0.115.0 beta，标准模式）。需要：

1. **游戏本体** Slay the Spire 2（v0.115.0）。
2. **SpireMentor**（MIT，作者 Thomas Friedel）：按其 README 准备好可用的 `spire-mentor-mod` MOD 与 `sts2-pycli` 工作台环境。
   本仓库的脚本假设它位于本仓库根目录下的 `tools/spire-mentor/`，且 `tools/spire-mentor/sts2-pycli/.venv` 可用（其中需要能 `import sts2_rs`，即 SpireMentor 的 Rust 模拟器 Python 模块）。
   这属于 SpireMentor 的安装步骤，不在本仓库内；本仓库不分发它的代码/权重。
3. **.NET SDK 9**（编译 C# MOD）。
4. 游戏已订阅/加载的 SpireMentor MOD（WarReport 通过反射调用它的 `SpireMentor.SimStateCopy.BuildState` 读取当前状态；同时它也是游戏内可用模拟的前提）。

### 编译并安装 WarReport MOD

```powershell
dotnet build projects\sts2\sts2-war-report\WarReport.csproj -c Release `
  -p:Sts2GameDir="D:\SteamLibrary\steamapps\common\Slay the Spire 2"
```

构建产物在 `build\sts2-war-report\bin\WarReport.dll`。把 `WarReport.dll` 和
`projects\sts2\sts2-war-report\WarReport.json` 复制到：

```
<游戏目录>\mods\WarReport\
```

### 启动服务

双击或在 PowerShell 运行：

```
scripts\sts2-war-report\start-war-report.bat
```

它会依次启动：8077 自动后端（4 个 worker，自动记录，慢但后台）、8078 手动快速后端（12 个 worker，F3 刷新）、8765 WarReport 服务。
之后启动游戏（或重启游戏加载新的 WarReport.dll）。

> 所有 HTTP 服务只监听 `127.0.0.1`。

### 中文遭遇名（可选）

遭遇中文名读取自 `tools/spire-mentor/sts2-pycli/localization_zhs_v0.115.0/encounters.json`
（由玩家自己的游戏 PCK 提取，例如 SpireMentor 的 `vendor_localization.py --lang zhs --version v0.115.0`）。
**这份游戏本地化文本不入库**。没有该文件时遭遇名回退为英文。

## 已知限制

- 只支持 Windows、标准模式、游戏 v0.115.0（引擎版本支持）。
- 不是一键安装包：需要 SpireMentor 的完整工作台环境与 .venv。
- 依赖 SpireMentor 的内部反射接口 `SimStateCopy.BuildState` 与其 Python 服务；SpireMentor 缺失或签名变化时会读不到状态。
- 自动记录只在每 0.5 秒轮询看到 `advice_for=combat_action` 且 `round<=1` 时触发一次；如果整场不到约 0.5 秒，或第一次看到时已是第 2 回合，则该场不记录、不自动结算（下一场恢复）。
- 如果上一场还在等后台记录完成就进了下一场，上一场未发出的结算会被新一场覆盖（没有补结算队列）。
- 未接同 tag 不连续规则；未做纯操作评分；牌组评估没有做。
- 游戏本体、字体、美术等不在仓库内。

## 第三方与许可

- **SpireMentor** — MIT，Copyright (c) 2025-2026 Thomas Friedel（`sts2-pycli` 部分另有 Hao Wu）。仓库：<https://github.com/tfriedel/spire-mentor>。
  本仓库没有拷贝或再分发它的代码/训练权重；运行时需要用户自行安装它，并遵守其 MIT 许可（保留版权与许可声明）。
- **Slay the Spire 2** © Mega Crit。游戏本体、DLL、美术、音频、pck 与提取出的游戏文本都不在本仓库内；任何游戏内容不适用 SpireMentor 的 MIT 许可。
- 本仓库的原创代码（WarReport MOD 与 war_report/war_server 脚本、文档）由作者编写；**本仓库尚未声明自己的开源许可证**。
