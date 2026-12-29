# 战损仪表盘（原型 v0.1）

一个**只给数字、不给打法建议**的战前预测 / 战后对照工具。底层用 Spire Mentor 模拟器的 MCTS 推演。

## 后台启动 / 停止（隐藏窗口，推荐）

- 双击 **`start-war-report-background.bat`**：在后台隐藏启动 8077 自动后端（8 workers）、8078 快速后端（16 workers，手动刷新 + BOSS 预测）、8765 WarReport 服务；会短暂显示一个提示窗口，几秒后自动关闭。**之后关闭那个窗口，三个服务仍继续运行。**
- 双击 **`stop-war-report.bat`**：停止 8077 / 8078 / 8765 三个服务（不会动 MySQL84）。
- 服务日志在 `tmp\sts2-war-report\logs\`（backend-8077/8078 的 out/err、war_server 的 out/err）。
- 旧的 `start-war-report.bat` 仍可用，但会开着窗口跑服务；关掉那个窗口 8765 会停，所以平时用后台版即可。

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
