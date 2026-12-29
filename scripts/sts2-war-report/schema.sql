-- WarReport MySQL schema (MySQL 8.4, utf8mb4)
-- 只记录自动数据：进入战斗第一回合的自动预测 + 战后自动结算 + 本幕 BOSS 胜率。
-- 手动 F3/刷新候选不记录。最小统计维度 = 每场战斗；卡牌/遗物/药水在每场战斗开始时快照。

CREATE TABLE IF NOT EXISTS runs (
  run_id       BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '对局ID（自增主键）',
  seed         VARCHAR(64)     NOT NULL COMMENT '对局种子',
  character_id VARCHAR(32)     NOT NULL DEFAULT '' COMMENT '角色ID（IRONCLAD/SILENT 等）',
  ascension    SMALLINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '进阶等级',
  game_version VARCHAR(16)     NULL COMMENT '游戏版本',
  started_at   DATETIME(3)     NOT NULL COMMENT '本局首次被记录的时间',
  ended_at     DATETIME(3)     NULL COMMENT '本局结束时间',
  outcome      ENUM('unknown','death','victory','abandoned') NOT NULL DEFAULT 'unknown' COMMENT '结局（unknown 未知 / death 死亡 / victory 通关 / abandoned 放弃）',
  end_floor    SMALLINT UNSIGNED NULL COMMENT '结束时/最后记录的楼层',
  end_act      SMALLINT UNSIGNED NULL COMMENT '结束时/最后记录的幕',
  PRIMARY KEY (run_id),
  KEY ix_runs_seed (seed)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='对局：每一局游戏一行';

CREATE TABLE IF NOT EXISTS fights (
  fight_id        BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '战斗ID（自增主键）',
  run_id          BIGINT UNSIGNED NOT NULL COMMENT '所属对局ID',
  prediction_key  VARCHAR(64)     NULL COMMENT '自动预测关联键（内部用）',
  started_at      DATETIME(3)     NULL COMMENT '进入战斗/自动记录战前预测的时间',
  settled_at      DATETIME(3)     NULL COMMENT '自动结算时间',
  act             SMALLINT UNSIGNED NULL COMMENT '第几幕',
  floor           SMALLINT UNSIGNED NULL COMMENT '地图楼层',
  room_type       VARCHAR(16)     NULL COMMENT '房间类型（Monster/Elite/Boss）',
  encounter_id    VARCHAR(64)     NOT NULL COMMENT '遭遇ID',
  encounter_name  VARCHAR(128)    NOT NULL DEFAULT '' COMMENT '遭遇中文名',
  hp_before       SMALLINT UNSIGNED NULL COMMENT '战前生命值',
  hp_after        SMALLINT UNSIGNED NULL COMMENT '战后生命值',
  actual_damage   SMALLINT        NULL COMMENT '实际掉血（战前HP - 战后HP）',
  actual_turns    SMALLINT UNSIGNED NULL COMMENT '实际战斗回合数',
  trials          SMALLINT UNSIGNED NULL COMMENT '自动预测起手数（普通10/精英30/BOSS30）',
  win_rate        DECIMAL(6,4)    NULL COMMENT '自动预测胜率（0~1）',
  median_damage   SMALLINT        NULL COMMENT '自动预测中位掉血',
  p90_damage      SMALLINT        NULL COMMENT '自动预测P90掉血',
  mean_damage     DECIMAL(8,2)    NULL COMMENT '自动预测平均掉血',
  predicted_turns DECIMAL(6,2)    NULL COMMENT '自动预测平均回合数（模拟）',
  percentile      TINYINT UNSIGNED NULL COMMENT '实际掉血百分位（越低越好）',
  attempt_no      SMALLINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '本层该遭遇第几次尝试（1=第一次；>1=读档/回退重打）',
  is_sl           TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否SL重打（同局同层同遭遇再次发生=1）',
  retry_of_fight_id BIGINT UNSIGNED NULL COMMENT '若为SL重打，上一次同类战斗的fight_id',
  PRIMARY KEY (fight_id),
  UNIQUE KEY uq_fights_prediction_key (prediction_key),
  KEY ix_fights_run (run_id),
  KEY ix_fights_encounter (encounter_id),
  KEY ix_fights_retry (run_id, act, floor, encounter_id),
  CONSTRAINT fk_fights_run FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='战斗结算：每场自动战斗一行';

CREATE TABLE IF NOT EXISTS fight_cards (
  fight_id      BIGINT UNSIGNED NOT NULL COMMENT '战斗ID',
  card_id       VARCHAR(64)     NOT NULL COMMENT '卡牌ID',
  name          VARCHAR(128)    NOT NULL DEFAULT '' COMMENT '卡牌中文名',
  upgrade_level TINYINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '升级等级（0=未升级）',
  enchantment   VARCHAR(64)     NOT NULL DEFAULT '' COMMENT '附魔名称（无则空）',
  amount        SMALLINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '张数',
  PRIMARY KEY (fight_id, card_id, upgrade_level, enchantment),
  CONSTRAINT fk_fc_fight FOREIGN KEY (fight_id) REFERENCES fights(fight_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='战斗开始时的牌组快照（每场一份）';

CREATE TABLE IF NOT EXISTS fight_relics (
  fight_id    BIGINT UNSIGNED NOT NULL COMMENT '战斗ID',
  relic_id    VARCHAR(64)     NOT NULL COMMENT '遗物ID',
  name        VARCHAR(128)    NOT NULL DEFAULT '' COMMENT '遗物中文名',
  rarity      VARCHAR(32)     NULL COMMENT '稀有度',
  stack_count SMALLINT UNSIGNED NOT NULL DEFAULT 1 COMMENT '数量/层数',
  counter     INT             NULL COMMENT '计数器值',
  status      VARCHAR(16)     NULL COMMENT '状态',
  is_wax      TINYINT(1)      NULL COMMENT '是否蜡封（0/1）',
  is_melted   TINYINT(1)      NULL COMMENT '是否已融化（0/1）',
  PRIMARY KEY (fight_id, relic_id),
  CONSTRAINT fk_fr_fight FOREIGN KEY (fight_id) REFERENCES fights(fight_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='战斗开始时的遗物快照（每场一份）';

CREATE TABLE IF NOT EXISTS fight_potions (
  fight_id  BIGINT UNSIGNED NOT NULL COMMENT '战斗ID',
  slot      TINYINT UNSIGNED NOT NULL COMMENT '药水栏位',
  potion_id VARCHAR(64)     NOT NULL COMMENT '药水ID',
  name      VARCHAR(128)    NOT NULL DEFAULT '' COMMENT '药水中文名',
  rarity    VARCHAR(32)     NULL COMMENT '稀有度',
  PRIMARY KEY (fight_id, slot),
  CONSTRAINT fk_fp_fight FOREIGN KEY (fight_id) REFERENCES fights(fight_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='战斗开始时的药水快照（每场一份）';

CREATE TABLE IF NOT EXISTS boss_checks (
  boss_check_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT 'BOSS胜率记录ID',
  fight_id      BIGINT UNSIGNED NOT NULL COMMENT '对应战斗ID',
  run_id        BIGINT UNSIGNED NOT NULL COMMENT '所属对局ID',
  checked_at    DATETIME(3)     NOT NULL COMMENT '计算时间',
  boss_id       VARCHAR(64)     NOT NULL COMMENT '本幕BOSS ID',
  boss_name     VARCHAR(128)    NOT NULL DEFAULT '' COMMENT '本幕BOSS中文名',
  trials        SMALLINT UNSIGNED NULL COMMENT '起手数（50）',
  win_rate      DECIMAL(6,4)    NULL COMMENT '本幕BOSS预测胜率（0~1）',
  median_damage SMALLINT        NULL COMMENT '本幕BOSS预测中位掉血',
  p90_damage    SMALLINT        NULL COMMENT '本幕BOSS预测P90掉血',
  PRIMARY KEY (boss_check_id),
  UNIQUE KEY uq_boss_fight (fight_id),
  KEY ix_boss_run (run_id),
  CONSTRAINT fk_boss_fight FOREIGN KEY (fight_id) REFERENCES fights(fight_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci COMMENT='本幕BOSS胜率检查（每次自动结算后一条；刚打完本幕BOSS时不记）';
