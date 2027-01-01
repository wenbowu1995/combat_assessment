#!/usr/bin/env python3
"""MySQL writer for the automatic WarReport data (only auto: fightstart + post + boss).

Connection settings are read from (first existing):
  %LOCALAPPDATA%\\WarReport\\db.json
  <workspace>/tmp/sts2-war-report/db.json
and may be overridden by WARREPORT_DB_HOST / _PORT / _USER / _PASSWORD / _DATABASE.

Every failure is caught by the callers: DB problems must never break a prediction.
"""
from __future__ import annotations

import json
import os
import time
import traceback
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parents[2]
_CONFIG_CANDIDATES = [
    Path(os.environ.get("LOCALAPPDATA", "")) / "WarReport" / "db.json",
    ROOT / "tmp" / "sts2-war-report" / "db.json",
]
_DEFAULTS = {
    "host": "127.0.0.1", "port": 3306, "user": "warreport", "password": "",
    "database": "warreport", "charset": "utf8mb4",
}


def _cfg():
    cfg = dict(_DEFAULTS)
    for p in _CONFIG_CANDIDATES:
        try:
            if p.is_file():
                cfg.update(json.loads(p.read_text(encoding="utf-8")))
                break
        except Exception:
            pass
    env = os.environ
    for key, name in (("host", "WARREPORT_DB_HOST"), ("port", "WARREPORT_DB_PORT"), ("user", "WARREPORT_DB_USER"),
                      ("password", "WARREPORT_DB_PASSWORD"), ("database", "WARREPORT_DB_DATABASE")):
        if env.get(name):
            cfg[key] = env[name]
    return cfg


def _connect(connect_timeout=2):
    c = _cfg()
    return pymysql.connect(host=str(c["host"]), port=int(c["port"]), user=str(c["user"]),
                           password=str(c["password"]), database=str(c["database"]),
                           charset=str(c.get("charset", "utf8mb4")), autocommit=True,
                           connect_timeout=connect_timeout)


def ping(connect_timeout=2):
    """(db_ok, error_text) for the in-game status banner; never raises."""
    try:
        conn = _connect(connect_timeout)
        try:
            cur = conn.cursor()
            cur.execute("SELECT 1")
            cur.fetchone()
        finally:
            conn.close()
        return True, None
    except Exception as e:
        msg = "%s: %s" % (type(e).__name__, e)
        return False, msg[:300]


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _ensure_run(cur, st):
    rs = st.get("run_state") or {}
    seed = str(st.get("seed") or "")
    if not seed:
        return None
    cur.execute("SELECT run_id, outcome FROM runs WHERE seed=%s ORDER BY run_id DESC LIMIT 1", (seed,))
    row = cur.fetchone()
    ch = str(rs.get("character") or "")
    asc = int(rs.get("ascension") or 0)
    ver = str(st.get("game_version") or "")
    if row and row[1] == "unknown":
        run_id = int(row[0])
        cur.execute("UPDATE runs SET character_id=%s, ascension=%s, game_version=%s WHERE run_id=%s",
                    (ch or "UNKNOWN", asc, ver or None, run_id))
    else:
        cur.execute("INSERT INTO runs(seed, character_id, ascension, game_version, started_at) "
                    "VALUES(%s,%s,%s,%s,%s)", (seed, ch or "UNKNOWN", asc, ver or None, _now()))
        run_id = int(cur.lastrowid)
    cur.execute("UPDATE runs SET end_floor=%s, end_act=%s WHERE run_id=%s",
                (st.get("floor"), st.get("act"), run_id))
    return run_id


def _snapshot_inventory(cur, fight_id, rs):
    cards = {}
    for c in rs.get("master_deck") or []:
        if not isinstance(c, dict):
            continue
        k = (str(c.get("id") or ""), str(c.get("name") or ""), int(c.get("upgrade_level") or 0),
             str(c.get("enchantment") or ""))
        if not k[0]:
            continue
        cards[k] = cards.get(k, 0) + 1
    if cards:
        cur.executemany(
            "INSERT INTO fight_cards(fight_id, card_id, name, upgrade_level, enchantment, amount) "
            "VALUES(%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE name=VALUES(name), amount=VALUES(amount)",
            [(fight_id, k[0], k[1], k[2], k[3], n) for k, n in cards.items()])
    for r in rs.get("relics") or []:
        if not isinstance(r, dict):
            continue
        rid = str(r.get("id") or "")
        if not rid:
            continue
        cur.execute(
            "INSERT INTO fight_relics(fight_id, relic_id, name, rarity, stack_count, counter, status, is_wax, is_melted) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE name=VALUES(name), rarity=VALUES(rarity), "
            "stack_count=VALUES(stack_count), counter=VALUES(counter), status=VALUES(status), "
            "is_wax=VALUES(is_wax), is_melted=VALUES(is_melted)",
            (fight_id, rid, str(r.get("name") or ""), r.get("rarity"), r.get("stack_count") or 1,
             r.get("counter"), r.get("status"), r.get("is_wax"), r.get("is_melted")))
    for i, p in enumerate(rs.get("potions") or []):
        if not isinstance(p, dict) or p.get("empty"):
            continue
        pid = str(p.get("id") or "")
        if not pid:
            continue
        slot = p.get("slot")
        slot = int(slot) if slot is not None else i
        cur.execute(
            "INSERT INTO fight_potions(fight_id, slot, potion_id, name, rarity) VALUES(%s,%s,%s,%s,%s) "
            "ON DUPLICATE KEY UPDATE potion_id=VALUES(potion_id), name=VALUES(name), rarity=VALUES(rarity)",
            (fight_id, slot, pid, str(p.get("name") or ""), p.get("rarity")))


def on_fightstart(st, rec, out):
    """Create runs/fights + per-fight inventory snapshot. Returns fight_id or None."""
    try:
        rs = st.get("run_state") or {}
        enc = str(rec.get("encounter") or "")
        if not enc or not rs:
            return None
        conn = _connect()
        try:
            cur = conn.cursor()
            run_id = _ensure_run(cur, st)
            if run_id is None:
                return None
            key = str(rec.get("group_id") or "")
            if key:
                cur.execute("SELECT fight_id FROM fights WHERE prediction_key=%s", (key,))
                ex = cur.fetchone()
                if ex:
                    return int(ex[0])
            rt = str(st.get("room_type") or rec.get("node_type") or "")
            # SL detection: the same encounter at the same act/floor in the
            # same run has already been seen -> loading a save / rewinding the
            # fight. attempt_no counts retries (1 = first try, >1 = SL).
            cur.execute(
                "SELECT fight_id FROM fights WHERE run_id=%s AND act=%s AND floor=%s AND encounter_id=%s "
                "ORDER BY fight_id",
                (run_id, st.get("act"), st.get("floor"), enc))
            prior = [int(r[0]) for r in cur.fetchall()]
            attempt_no = len(prior) + 1
            is_sl = 1 if prior else 0
            retry_of = prior[-1] if prior else None
            cur.execute(
                "INSERT INTO fights(run_id, prediction_key, started_at, act, floor, room_type, encounter_id, "
                "encounter_name, hp_before, trials, win_rate, median_damage, p90_damage, mean_damage, predicted_turns, "
                "attempt_no, is_sl, retry_of_fight_id) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (run_id, key or None, _now(), st.get("act"), st.get("floor"), rt, enc,
                 str(rec.get("encounter_display") or enc), rs.get("hp"),
                 int(rec.get("trials") or out.get("n") or 0), out.get("win_rate"), out.get("median"),
                 out.get("p90"), out.get("mean"), out.get("turns"), attempt_no, is_sl, retry_of))
            fight_id = int(cur.lastrowid)
            _snapshot_inventory(cur, fight_id, rs)
            return fight_id
        finally:
            conn.close()
    except Exception:
        traceback.print_exc()


def update_fight_prediction(fight_id, rec, out):
    """Fill a fight row created at fightstart with its (possibly slow) prediction."""
    try:
        if not fight_id or not isinstance(out, dict) or not out:
            return False
        conn = _connect()
        try:
            cur = conn.cursor()
            cur.execute(
                "UPDATE fights SET trials=%s, win_rate=%s, median_damage=%s, p90_damage=%s, "
                "mean_damage=%s, predicted_turns=%s WHERE fight_id=%s",
                (int(out.get("n") or rec.get("trials") or 0), out.get("win_rate"),
                 out.get("median"), out.get("p90"), out.get("mean"), out.get("turns"),
                 int(fight_id)))
            return True
        finally:
            conn.close()
    except Exception:
        traceback.print_exc()
        return False


def end_run(seed, outcome):
    """Mark the latest still-open run as death/victory/abandoned.

    An abandon from the main menu can happen after a game restart, when the
    mod has never seen the run's seed: then (outcome == abandoned, seed empty)
    the latest still-open run is the one being abandoned."""
    try:
        if outcome not in ("death", "victory", "abandoned"):
            return None
        if not seed and outcome != "abandoned":
            return None
        conn = _connect()
        try:
            cur = conn.cursor()
            if seed:
                cur.execute("SELECT run_id FROM runs WHERE seed=%s AND outcome='unknown' "
                            "ORDER BY run_id DESC LIMIT 1", (str(seed),))
            else:
                cur.execute("SELECT run_id FROM runs WHERE outcome='unknown' "
                            "ORDER BY run_id DESC LIMIT 1")
            row = cur.fetchone()
            if not row:
                return None
            run_id = int(row[0])
            cur.execute("UPDATE runs SET outcome=%s, ended_at=COALESCE(ended_at,%s) WHERE run_id=%s",
                        (outcome, _now(), run_id))
            return run_id
        finally:
            conn.close()
    except Exception:
        traceback.print_exc()
        return None
        return None


def on_post(prediction_key, hp_now, actual, percentile, actual_turns=None, game_over=False, act=None, floor=None):
    """Fill in the settlement for the fight created at fightstart. Returns fight_id or None."""
    try:
        key = str(prediction_key or "")
        if not key:
            return None
        conn = _connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT fight_id, run_id, settled_at FROM fights WHERE prediction_key=%s", (key,))
            row = cur.fetchone()
            if not row:
                return None
            fight_id, run_id = int(row[0]), int(row[1])
            # A late/duplicate POST must not overwrite a fight that is already
            # settled (e.g. the final boss finishing after a long prediction).
            if row[2] is not None:
                return fight_id
            cur.execute(
                "UPDATE fights SET settled_at=%s, hp_after=%s, actual_damage=%s, percentile=%s, actual_turns=%s "
                "WHERE fight_id=%s",
                (_now(), hp_now, actual, percentile, actual_turns, fight_id))
            if game_over:
                outcome = "death" if (hp_now is not None and int(hp_now) <= 0) else "victory"
                cur.execute("UPDATE runs SET ended_at=%s, outcome=%s, end_floor=COALESCE(%s,end_floor), "
                            "end_act=COALESCE(%s,end_act) WHERE run_id=%s",
                            (_now(), outcome, floor, act, run_id))
            return fight_id
        finally:
            conn.close()
    except Exception:
        traceback.print_exc()
        return None


def on_boss(fight_id, bossres):
    """Record the act-boss win-rate check tied to a settled fight."""
    try:
        if not fight_id or not isinstance(bossres, dict) or "error" in bossres:
            return
        conn = _connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT run_id FROM fights WHERE fight_id=%s", (int(fight_id),))
            row = cur.fetchone()
            if not row:
                return
            cur.execute(
                "INSERT INTO boss_checks(fight_id, run_id, checked_at, boss_id, boss_name, trials, win_rate, "
                "median_damage, p90_damage) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON DUPLICATE KEY UPDATE checked_at=VALUES(checked_at), boss_id=VALUES(boss_id), "
                "boss_name=VALUES(boss_name), trials=VALUES(trials), win_rate=VALUES(win_rate), "
                "median_damage=VALUES(median_damage), p90_damage=VALUES(p90_damage)",
                (int(fight_id), int(row[0]), _now(), str(bossres.get("id") or ""),
                 str(bossres.get("display") or ""), bossres.get("trials"), bossres.get("win_rate"),
                 bossres.get("median"), bossres.get("p90")))
        finally:
            conn.close()
    except Exception:
        traceback.print_exc()
