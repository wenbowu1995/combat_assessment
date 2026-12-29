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
| outcome | 结局（unknown 未知 / death 死亡 / victory 通关 / abandoned 放弃） |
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
| trials | 自动预测起手数（普通 10 / 精英 30 / BOSS 30） |
| win_rate | 自动预测胜率（0~1） |
| median_damage | 自动预测中位掉血 |
| p90_damage | 自动预测P90掉血 |
| mean_damage | 自动预测平均掉血 |
| predicted_turns | 自动预测平均回合数（模拟） |
| percentile | 实际掉血百分位（越低越好） |
| attempt_no | 本层该遭遇第几次尝试（1=第一次；>1=读档/回退重打） |
| is_sl | 是否SL重打（同局同层同遭遇再次发生=1） |
| retry_of_fight_id | 若为SL重打，上一次同类战斗的fight_id |

**SL 判定口径**：同一 `run_id`、同一 `act/floor`、同一 `encounter_id` 再次开战 → `attempt_no` 从 2 起、`is_sl=1`、`retry_of_fight_id` 指向同层同遭遇的上一场 `fight_id`。
覆盖：战斗中途 Save & Quit → Continue 重打、SpireMentor 的“回退到房间/重打本场”等。
不覆盖：地图/事件/商店的 SL（没有战斗）、读档后遭遇变了的情况、单回合的 Ctrl+Z 撤销（不会重新开战）。

### fight_cards / fight_relics / fight_potions — 每场战斗开始时的快照
- `fight_cards`：`fight_id`、`card_id`（卡牌ID）、`name`（卡牌中文名）、`upgrade_level`（升级等级）、`enchantment`（附魔名称）、`amount`（张数）
- `fight_relics`：`fight_id`、`relic_id`（遗物ID）、`name`（遗物中文名）、`rarity`（稀有度）、`stack_count`（数量/层数）、`counter`（计数器值）、`status`（状态）、`is_wax`（是否蜡封）、`is_melted`（是否已融化）
- `fight_potions`：`fight_id`、`slot`（药水栏位）、`potion_id`（药水ID）、`name`（药水中文名）、`rarity`（稀有度）

### boss_checks — 本幕 BOSS 胜率检查
`boss_check_id`（BOSS胜率记录ID）、`fight_id`（对应战斗ID）、`run_id`（所属对局ID）、`checked_at`（计算时间）、`boss_id`（本幕BOSS ID）、`boss_name`（本幕BOSS中文名）、`trials`（起手数）、`win_rate`（预测胜率）、`median_damage`（预测中位掉血）、`p90_damage`（预测P90掉血）。
（刚打完本幕BOSS时不算/不记这一条。）

## 视图（已建，脚本 `scripts/sts2-war-report/views.sql`）

- `v_fight_detail`：已结算战斗明细——带 run/seed/角色、`win_pct`（胜率百分数）、`actual_damage`、`median_damage`、`p90_damage`、`percentile`、`actual_turns`、`predicted_turns`、`turns_diff`（实际−预测）、`is_sl`、`sl_label`、`duration_seconds`
- `v_run_summary`：每局总结——时长、结束幕/层、`settled_fights`、总实际掉血、平均实际掉血、平均胜率、平均百分位、好于/差于中位场数、总实际回合/总预测回合、`sl_count`
- `v_room_type_stats`：按 `room_type`（Monster/Elite/Boss）汇总
- `v_encounter_stats`：按遭遇汇总——场次、平均实际/中位/P90 掉血、平均胜率、平均百分位、平均实际/预测回合、SL 次数、死亡场数
- `v_sl_fights`：SL 重打的场次，带上一场（`retry_of_fight_id`）的 `prev_actual_damage`/`prev_settled_at`
- `v_boss_checks`：本幕 BOSS 胜率检查，带 `win_pct`、floor、前一场战斗名
- `v_run_progress`：每场已结算战斗的累计实际掉血（窗口函数，按 fight_id 排序）
- `v_analysis_cost`：开战预测按房间类型（Monster/Elite/Boss）+ 本幕 BOSS 评估的次数、总起手数、平均起手数
- `v_run_curve`：单局曲线——每场已结算战斗一行（`node_no` 按 `fight_id` 排序）。`fight_win_pct` 是本场自动预测；`boss_check_win_pct` + `boss_name` 是战后对本幕 BOSS 的评估（`post_fight`）；`boss_entry_win_pct` 只在 `room_type='Boss'` 时有值（本场开战预测）；`curve_win_pct`/`curve_source` 是统一曲线：优先 `post_fight`，缺失时用 `boss_entry`；另含 `actual_damage`/`actual_turns`/`percentile`/`hp_before`/`hp_after` 等实战字段

用法：`SELECT * FROM v_run_summary;` / `SELECT * FROM v_fight_detail WHERE run_id=1 AND percentile >= 90;`

## 还能拿到但目前没单独成列的字段

- 战斗预测里还有 `p10`、`max`、每个起手的掉血样本列表 `values`（目前只在 `tmp/sts2-war-report/fight_active.json` 临时文件里，没进 DB）。
- 地图：`map.visited` / `map.nodes` 的路线和节点类型；`current_room`、`map_point_type`、`room_count`。
- 遗物：`is_wax` 已记；药水：`usage`/`target_type`/`requires_target` 没记。
- 局级可加：`game_mode`、`is_last_act`、`awaiting_second_boss`、`mod_version`、`potion_slot_count`。
- 想更细可以加回合级快照（round/能量/格挡/手牌数/敌人HP）或 `values_json`；目前按你的要求不记战斗内回合操作。
- 不易拿到的：每张牌的出牌顺序/卡牌奖励选项/商店购买/事件选项（需额外 hook 或从牌组变化推断）。
