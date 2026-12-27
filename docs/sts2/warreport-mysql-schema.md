# WarReport MySQL 表结构（已建表）

- 引擎：MySQL 8.4.9（服务名 `MySQL84`，`127.0.0.1:3306`）
- 数据库：`warreport`
- 账号：`warreport` / `WarReport!2026`（root 密码相同）
- 建表脚本（唯一准）：[`scripts/sts2-war-report/schema.sql`](../../scripts/sts2-war-report/schema.sql)；表注释、列注释都是中文，已在库里生效。
- 连接配置：`%LOCALAPPDATA%\WarReport\db.json`（`host/port/user/password/database`），可用 `WARREPORT_DB_*` 环境变量覆盖。
- Python 依赖：`PyMySQL`、`cryptography`（装在 `sts2-pycli/.venv`）。

**只记录自动数据**：进入战斗第一回合的自动预测（fightstart）+ 战后自动结算（post）+ 本幕 BOSS 胜率（boss）。
**不记录**手动 F3/刷新候选、战斗内逐回合操作。最小统计维度 = **每场战斗**。

## 表一览

### runs — 对局（每局游戏一行）
| 列 | 中文名 |
|---|---|
| run_id | 对局ID |
| seed | 对局种子 |
| character_id | 角色ID（IRONCLAD/SILENT 等） |
| ascension | 进阶等级 |
| game_version | 游戏版本 |
| started_at | 本局首次被记录的时间 |
| ended_at | 本局结束时间 |
| outcome | 结局（unknown 未知 / death 死亡 / victory 通关） |
| end_floor | 结束时/最后记录的楼层 |
| end_act | 结束时/最后记录的幕 |

### fights — 战斗结算（每场自动战斗一行，核心表）
| 列 | 中文名 |
|---|---|
| fight_id | 战斗ID |
| run_id | 所属对局ID |
| prediction_key | 自动预测关联键（内部用） |
| started_at | 进入战斗/自动记录战前预测的时间 |
| settled_at | 自动结算时间 |
| act | 第几幕 |
| floor | 地图楼层 |
| room_type | 房间类型（Monster/Elite/Boss） |
| encounter_id | 遭遇ID |
| encounter_name | 遭遇中文名 |
| hp_before | 战前生命值 |
| hp_after | 战后生命值 |
| actual_damage | 实际掉血（战前HP - 战后HP） |
| actual_turns | 实际战斗回合数 |
| trials | 自动预测起手数（10/30/50） |
| win_rate | 自动预测胜率（0~1） |
| median_damage | 自动预测中位掉血 |
| p90_damage | 自动预测P90掉血 |
| mean_damage | 自动预测平均掉血 |
| predicted_turns | 自动预测平均回合数（模拟） |
| percentile | 实际掉血百分位（越低越好） |

### fight_cards / fight_relics / fight_potions — 每场战斗开始时的快照
- `fight_cards`：`fight_id`、`card_id`（卡牌ID）、`name`（卡牌中文名）、`upgrade_level`（升级等级）、`enchantment`（附魔名称）、`amount`（张数）
- `fight_relics`：`fight_id`、`relic_id`（遗物ID）、`name`（遗物中文名）、`rarity`（稀有度）、`stack_count`（数量/层数）、`counter`（计数器值）、`status`（状态）、`is_wax`（是否蜡封）、`is_melted`（是否已融化）
- `fight_potions`：`fight_id`、`slot`（药水栏位）、`potion_id`（药水ID）、`name`（药水中文名）、`rarity`（稀有度）

### boss_checks — 本幕 BOSS 胜率检查
`boss_check_id`（BOSS胜率记录ID）、`fight_id`（对应战斗ID）、`run_id`（所属对局ID）、`checked_at`（计算时间）、`boss_id`（本幕BOSS ID）、`boss_name`（本幕BOSS中文名）、`trials`（起手数）、`win_rate`（预测胜率）、`median_damage`（预测中位掉血）、`p90_damage`（预测P90掉血）。
（刚打完本幕BOSS时不算/不记这一条。）

## 还能拿到但目前没单独成列的字段

- 战斗预测里还有 `p10`、`max`、每个起手的掉血样本列表 `values`（目前只在 `tmp/sts2-war-report/fight_active.json` 临时文件里，没进 DB）。
- 地图：`map.visited` / `map.nodes` 的路线和节点类型；`current_room`、`map_point_type`、`room_count`。
- 遗物：`is_wax` 已记；药水：`usage`/`target_type`/`requires_target` 没记。
- 局级可加：`game_mode`、`is_last_act`、`awaiting_second_boss`、`mod_version`、`potion_slot_count`。
- 想更细可以加回合级快照（round/能量/格挡/手牌数/敌人HP）或 `values_json`；目前按你的要求不记战斗内回合操作。
- 不易拿到的：每张牌的出牌顺序/卡牌奖励选项/商店购买/事件选项（需额外 hook 或从牌组变化推断）。
