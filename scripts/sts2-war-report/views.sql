-- WarReport MySQL views (MySQL 8.0+)
-- 只聚合已结算的战斗（settled_at IS NOT NULL）；SL 重打用 is_sl/attempt_no 标记。
-- 全部为中文列别名/可直接 SELECT 的视图名。

-- 1) 每场已结算战斗的明细（带对局信息、百分点、回合差、用时、SL 标记）
CREATE OR REPLACE VIEW v_fight_detail AS
SELECT
  f.fight_id,
  f.run_id,
  r.seed,
  r.character_id,
  r.ascension,
  f.act,
  f.floor,
  f.room_type,
  f.encounter_id,
  f.encounter_name,
  f.hp_before,
  f.hp_after,
  f.actual_damage,
  ROUND(f.win_rate * 100, 1) AS win_pct,
  f.median_damage,
  f.p90_damage,
  ROUND(f.mean_damage, 2) AS mean_damage,
  f.percentile,
  f.actual_turns,
  f.predicted_turns,
  ROUND(f.actual_turns - f.predicted_turns, 2) AS turns_diff,
  f.attempt_no,
  f.is_sl,
  CASE WHEN f.is_sl = 1 THEN 'SL重打' ELSE '首次' END AS sl_label,
  f.retry_of_fight_id,
  f.started_at,
  f.settled_at,
  TIMESTAMPDIFF(SECOND, f.started_at, f.settled_at) AS duration_seconds
FROM fights f
JOIN runs r ON r.run_id = f.run_id
WHERE f.settled_at IS NOT NULL;

-- 2) 每局总结（总掉血、均值、胜过/差于中位的场数、总回合、SL 次数、用时）
CREATE OR REPLACE VIEW v_run_summary AS
SELECT
  r.run_id,
  r.seed,
  r.character_id,
  r.ascension,
  r.outcome,
  r.started_at,
  r.ended_at,
  TIMESTAMPDIFF(MINUTE, r.started_at, r.ended_at) AS duration_minutes,
  r.end_act,
  r.end_floor,
  COUNT(f.fight_id) AS settled_fights,
  COALESCE(SUM(f.actual_damage), 0) AS total_actual_damage,
  ROUND(AVG(f.actual_damage), 2) AS avg_actual_damage,
  COALESCE(SUM(f.median_damage), 0) AS sum_median_damage,
  ROUND(AVG(f.win_rate) * 100, 1) AS avg_win_pct,
  ROUND(AVG(f.percentile), 1) AS avg_percentile,
  SUM(CASE WHEN f.actual_damage < f.median_damage THEN 1 ELSE 0 END) AS better_than_median,
  SUM(CASE WHEN f.actual_damage > f.median_damage THEN 1 ELSE 0 END) AS worse_than_median,
  COALESCE(SUM(f.actual_turns), 0) AS total_actual_turns,
  ROUND(COALESCE(SUM(f.predicted_turns), 0), 2) AS total_predicted_turns,
  COALESCE(s.sl_count, 0) AS sl_count
FROM runs r
LEFT JOIN fights f ON f.run_id = r.run_id AND f.settled_at IS NOT NULL
LEFT JOIN (
  SELECT run_id, SUM(is_sl) AS sl_count FROM fights GROUP BY run_id
) s ON s.run_id = r.run_id
GROUP BY r.run_id, r.seed, r.character_id, r.ascension, r.outcome, r.started_at, r.ended_at,
         r.end_act, r.end_floor, s.sl_count;

-- 3) 按房间类型汇总（全部对局）
CREATE OR REPLACE VIEW v_room_type_stats AS
SELECT
  room_type,
  COUNT(*) AS fights,
  SUM(actual_damage) AS total_actual_damage,
  ROUND(AVG(actual_damage), 2) AS avg_actual_damage,
  ROUND(AVG(median_damage), 2) AS avg_median_damage,
  ROUND(AVG(p90_damage), 2) AS avg_p90_damage,
  ROUND(AVG(win_rate) * 100, 1) AS avg_win_pct,
  ROUND(AVG(percentile), 1) AS avg_percentile,
  SUM(actual_turns) AS total_actual_turns,
  ROUND(SUM(predicted_turns), 2) AS total_predicted_turns,
  SUM(is_sl) AS sl_count,
  SUM(CASE WHEN hp_after = 0 THEN 1 ELSE 0 END) AS deaths
FROM fights
WHERE settled_at IS NOT NULL
GROUP BY room_type;

-- 4) 按遭遇汇总（全部对局；场次/掉血/预期/回合/死亡/SL）
CREATE OR REPLACE VIEW v_encounter_stats AS
SELECT
  encounter_id,
  encounter_name,
  room_type,
  COUNT(*) AS fights,
  ROUND(AVG(actual_damage), 2) AS avg_actual_damage,
  ROUND(AVG(median_damage), 2) AS avg_median_damage,
  ROUND(AVG(p90_damage), 2) AS avg_p90_damage,
  ROUND(AVG(win_rate) * 100, 1) AS avg_win_pct,
  ROUND(AVG(percentile), 1) AS avg_percentile,
  ROUND(AVG(actual_turns), 2) AS avg_actual_turns,
  ROUND(AVG(predicted_turns), 2) AS avg_predicted_turns,
  SUM(is_sl) AS sl_count,
  SUM(CASE WHEN hp_after = 0 THEN 1 ELSE 0 END) AS deaths
FROM fights
WHERE settled_at IS NOT NULL
GROUP BY encounter_id, encounter_name, room_type;

-- 5) SL 重打的战斗（带上一场的结果对比）
CREATE OR REPLACE VIEW v_sl_fights AS
SELECT
  f.fight_id, f.run_id, f.act, f.floor, f.encounter_name, f.attempt_no,
  f.retry_of_fight_id, f.hp_before, f.hp_after, f.actual_damage, f.actual_turns,
  f.win_rate, f.median_damage, f.percentile, f.started_at, f.settled_at,
  p.actual_damage AS prev_actual_damage, p.settled_at AS prev_settled_at
FROM fights f
LEFT JOIN fights p ON p.fight_id = f.retry_of_fight_id
WHERE f.is_sl = 1;

-- 6) 本幕 BOSS 胜率检查（每次自动结算后的那一条）
CREATE OR REPLACE VIEW v_boss_checks AS
SELECT
  b.boss_check_id, b.run_id, b.fight_id, f.floor, f.encounter_name AS last_fight_name,
  b.boss_id, b.boss_name, b.trials, ROUND(b.win_rate * 100, 1) AS win_pct,
  b.median_damage, b.p90_damage, b.checked_at
FROM boss_checks b
LEFT JOIN fights f ON f.fight_id = b.fight_id;

-- 7) 每场战斗后的累计实际掉血（进度曲线用）
CREATE OR REPLACE VIEW v_run_progress AS
SELECT
  f.run_id, f.fight_id, f.floor, f.encounter_name, f.hp_before, f.hp_after,
  f.actual_damage,
  SUM(f.actual_damage) OVER (PARTITION BY f.run_id ORDER BY f.fight_id
                             ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS cumulative_actual_damage,
  f.actual_turns, f.percentile, f.is_sl
FROM fights f
WHERE f.settled_at IS NOT NULL;

-- 8) 自动推演次数/起手数：开战预测（按房间类型） + 本幕 BOSS 评估
CREATE OR REPLACE VIEW v_analysis_cost AS
SELECT
  '开战预测' AS analysis_kind,
  room_type AS category,
  COUNT(*) AS analyses,
  SUM(trials) AS total_starts,
  ROUND(AVG(trials), 1) AS avg_starts
FROM fights
GROUP BY room_type
UNION ALL
SELECT
  '本幕BOSS评估' AS analysis_kind,
  '结算后' AS category,
  COUNT(*) AS analyses,
  COALESCE(SUM(trials), 0) AS total_starts,
  ROUND(AVG(trials), 1) AS avg_starts
FROM boss_checks;

-- 9) 单局曲线：每场已结算战斗一行，节点按 fight_id 排序（含 SL 场次），
--    同时保留两套 BOSS 胜率来源，并给出统一的 curve_win_pct：
--      post_fight  = 本场战斗之后对本幕 BOSS 的评估（boss_checks，30 起手）；
--      boss_entry  = 本场本身就是 BOSS 战时的开战预测（fights.win_rate，30 起手）；
--    统一曲线优先 post_fight，缺失（例如刚打完 BOSS 没有术后评估）时才用 boss_entry。
--    boss_check_win_pct 的 boss_name 是该检查点当时的目标 BOSS，不一定是本场遭遇。
CREATE OR REPLACE VIEW v_run_curve AS
SELECT
  f.run_id,
  f.fight_id,
  ROW_NUMBER() OVER (PARTITION BY f.run_id ORDER BY f.fight_id) AS node_no,
  r.seed,
  r.character_id,
  r.ascension,
  r.outcome,
  f.act,
  f.floor,
  f.room_type,
  f.encounter_id,
  f.encounter_name,
  f.hp_before,
  f.hp_after,
  f.actual_damage,
  f.actual_turns,
  ROUND(f.actual_turns - f.predicted_turns, 2) AS turns_diff,
  f.percentile,
  f.attempt_no,
  f.is_sl,
  f.trials AS fight_trials,
  ROUND(f.win_rate * 100, 1) AS fight_win_pct,
  f.median_damage,
  f.p90_damage,
  CASE WHEN f.room_type = 'Boss' THEN ROUND(f.win_rate * 100, 1) END AS boss_entry_win_pct,
  b.boss_id,
  b.boss_name,
  b.trials AS boss_check_trials,
  ROUND(b.win_rate * 100, 1) AS boss_check_win_pct,
  b.checked_at AS boss_checked_at,
  CASE
    WHEN b.boss_check_id IS NOT NULL THEN ROUND(b.win_rate * 100, 1)
    WHEN f.room_type = 'Boss' THEN ROUND(f.win_rate * 100, 1)
  END AS curve_win_pct,
  CASE
    WHEN b.boss_check_id IS NOT NULL THEN 'post_fight'
    WHEN f.room_type = 'Boss' THEN 'boss_entry'
  END AS curve_source,
  f.started_at,
  f.settled_at
FROM fights f
JOIN runs r ON r.run_id = f.run_id
LEFT JOIN boss_checks b ON b.fight_id = f.fight_id
WHERE f.settled_at IS NOT NULL;
