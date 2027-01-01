# 战损仪表盘（原型 v0.1）

一个**只给数字、不给打法建议**的战前预测 / 战后对照工具。底层用 Spire Mentor 模拟器的 MCTS 推演。

## 后台启动 / 停止（隐藏窗口，推荐）

- 双击 **`start-war-report-background.bat`**：在后台隐藏启动 8077 自动后端（4 workers）、8078 快速后端（12 workers，手动刷新 + BOSS 预测）、8765 WarReport 服务；会短暂显示一个提示窗口，几秒后自动关闭。**之后关闭那个窗口，三个服务仍继续运行。**
- 双击 **`stop-war-report.bat`**：停止 8077 / 8078 / 8765 三个服务（不会动 MySQL84）。
- 服务日志在 `tmp\sts2-war-report\logs\`（backend-8077/8078 的 out/err、war_server 的 out/err）。
- 旧的 `start-war-report.bat` 仍可用，但会开着窗口跑服务；关掉那个窗口 8765 会停，所以平时用后台版即可。

## 开机 / 登录自启动

- **MySQL84**：Windows 服务，`StartType=Automatic`（开机自启），并已配置失败后 5 / 15 / 60 秒自动重启（`sc.exe qfailure MySQL84` 可查）。不需要额外设置。
- **WarReport 三件套**（8077 / 8078 / 8765）：是当前用户的交互式后台进程，不是 Windows 服务。已创建登录计划任务 **`WarReport-AutoStart`**（当前用户，`AtLogOn`），登录后以隐藏窗口运行 `start-war-report-background.ps1`；已在监听的端口会跳过。
  - 查看：`Get-ScheduledTask -TaskName 'WarReport-AutoStart'`
  - 手动运行：`Start-ScheduledTask -TaskName 'WarReport-AutoStart'`
  - 删除：`Unregister-ScheduledTask -TaskName 'WarReport-AutoStart' -Confirm:$false`
  - 未登录 Windows 前不会启动这三件套（游戏本身也要登录后才能玩）；若要求不登录也启动，需要管理员创建 SYSTEM 级启动任务。

## 服务状态（供 MOD 常驻提示）

`GET http://127.0.0.1:8765/api/war/health` 返回：

```json
{"ok": true, "db": false, "db_error": "OperationalError: ...", "sim_auto": true, "sim_fast": true}
```

- `ok`：8765 能应答（恒为 true）。
- `db`：`SELECT 1` 能否连上 MySQL；`db_error` 是失败原因（最多 300 字），供排查。
- `sim_auto` / `sim_fast`：8077 / 8078 的端口是否在监听。

MOD 每 5 秒探测一次，在游戏画面顶部常驻显示“服务未启动 / MySQL 未启动 / 推演后端未启动”，正常时隐藏。MySQL 连接统一加了 2 秒连接超时，数据库挂掉时状态检查不会拖住游戏。

## 恢复未入库对局

数据库或 8765 停掉期间打完的对局，可以用 `recover_unsaved.py` 从本机日志/存档恢复（`pending.json` 的每次开战记录 + MCTS sweep 目录的 `rows.jsonl` + SpireMentor 快照索引 + 游戏自己的 `history/<run>.run`；后者包含死亡那场与致命战的回合数）。先出计划、再导入：

```
python scripts\sts2-war-report\recover_unsaved.py plan  --out tmp\recovery\plan.json
python scripts\sts2-war-report\recover_unsaved.py apply --plan tmp\recovery\plan.json
```

- 连接设置同 war_db（`%LOCALAPPDATA%\WarReport\db.json` 或 `WARREPORT_DB_*` 环境变量）。
- 只扫描“数据库已有最后一局开始前 5 分钟之后”的快照；已入库的 run 会自动跳过。
- 同一计划重复 apply 会自动跳过已存在的 `prediction_key`，可安全重跑。
- 会把 SL/中途退出的未完成尝试按原始 `attempt_no/is_sl/retry_of_fight_id` 顺序插入（不覆盖已结算记录）。
- 不恢复 `fight_cards/fight_relics/fight_potions` 和 `boss_checks`；这两类需要另外从快照/BOSS 评估目录补齐。

## 用法

用 sts2-pycli 的 venv Python（`tools\spire-mentor\sts2-pycli\.venv\Scripts\python.exe`），
并保证 8077 工作台后端在跑（`scripts\spire-mentor\start-workbench.bat`）：

```
python scripts\sts2-war-report\war_report.py pre  <状态.json>
python scripts\sts2-war-report\war_report.py pre  <状态.json> --node 2      # 选第 2 个下一步节点
python scripts\sts2-war-report\war_report.py pre  <状态.json> --node elite  # 或按类型
python scripts\sts2-war-report\war_report.py post <状态.json>
```

状态文件：游戏内 `Ctrl+Shift+C` 复制状态，同时会自动存到
`%LOCALAPPDATA%\SpireMentor\state-<时间>.json`；也可以另存一份文本文件。

`--trials N` 默认 100；`--encounter ID` 可跳过节点规则直接指定遭遇。

## 它做什么

**pre（战前）**

1. 读当前状态（HP/最大HP/牌组含升级与附魔/遗物/药水/进阶/幕/游戏版本）。
2. **不读隐藏的预生成队列**。按“玩家可见规则”推算下一节点可能的遭遇：
   本幕的怪物/精英池；前 `NUM_WEAK` 场怪物房从 Weak 池抽、其后从 Normal 池；
   抽签袋**无放回、抽空重装**；相邻不重复（当前只排除上一次的同名，同 tag 规则还没接）。
   已打过的遭遇来自本工具自己的记录（`pending.json`）；没记录到的就保守地全列出来。
3. 候选不唯一时，用 `--encounter <ID>` **选一个**来模拟（战前选怪）；唯一时自动选。
4. 对选中的遭遇，用当前状态生成 **seed=1..N 的 N 个不同起手**，每个起手 MCTS（每步 400 次模拟）打一场，
   输出胜率、平均、中位、P90、最差、平均回合。
5. 记录一条待结算预测到 `tmp/sts2-war-report/pending.json`。

**post（战后）**

读一份新的状态（战斗刚结束、还没在火堆/事件里改变 HP 之前复制），对比上一条战前预测：
实际 HP 变化（`hp_before - hp_now`，负值=回血）、落在预测分布的第几百分位。

## 已知限制（v0.1）

- 战后对照是跟「战前 N 个随机起手」的 MCTS 基准比，**包含牌运**，不是纯操作评分。
  要扣掉牌运（同起手最优 vs 你），需要战斗开始时的状态（V2）。
- 不读取隐藏的 `generated_rooms` 队列；候选遭遇来自玩家可见规则 + 本工具已打记录（见主 README 的口径说明）。Unknown/事件房不预测。
- MCTS 会按情况喝药（药水计入资源）；想对比“不喝药”可把状态里的 potions 清空。
- 只支持标准模式（standard）；Dread/Blitz 不适用。
- 规则版本 = 状态的 `game_version`（当前 v0.115.0；引擎的 v0.115 支持已可用）。
