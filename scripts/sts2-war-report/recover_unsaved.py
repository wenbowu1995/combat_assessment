#!/usr/bin/env python3
"""Recover WarReport runs that never reached MySQL.

Data sources (all local, read-only):
  * <workspace>/tmp/sts2-war-report/pending.json     every automatic /fightstart
      (run_seed, act, floor, encounter, node_type, when, group_id).  group_id is
      the exact prediction_key the DB writer would have used.
  * <workspace>/tools/spire-mentor/sts2-pycli/results/simlab/
      2026MMDD-HHMMSS-war-report-<ENCOUNTER>-<trials>/
      rows.jsonl -> win_rate / median / p90 / mean / turns and start HP.
  * SpireMentor snapshots (%LOCALAPPDATA%/SpireMentor/snapshots/<run-start>/)
      index.json (post-combat timestamps) and the first 0000_*.run.json
      (history baseline for a Retry that resumes in the middle of a run).
  * Game run history (%APPDATA%/SlayTheSpire2/steam/*/modded/profile1/saves/
      history/<run-start>.run) - the authoritative final run record.  It is
      written for wins AND losses and includes the fatal fight (turns_taken,
      damage_taken, killed_by_encounter, win, was_abandoned), which the
      snapshots do not keep for a death.

Reconstruction rules (validated against already-saved run87/run88):
  * history fights = map_point_history nodes whose room has ENCOUNTER.*
  * a run that is not a win/death at 0 HP: actual_damage = damage_taken - 6
    (Burning Blood heals 6 after an Ironclad fight; HP after = hp_before -
    actual).  hp_before is the MCTS start HP in the matching sweep rows.
  * fatal fight: actual_damage = hp_before, hp_after = 0, turns from history.
  * settled_at comes from the post-combat snapshot timestamp at that floor;
    the fatal fight has no post-combat snapshot -> estimated from the pending
    time and the turn count.
  * pending entries that never completed (SL / quit mid-fight) are inserted
    as unsettled attempts, exactly how the live DB writer would have left
    them; attempt_no / is_sl / retry_of are derived in insertion order.
  * 534T1YJLGGW8 was restarted by Retry the Spire at floor 14: the second
    snapshot directory contains the first 7 fights again in its history, so
    its baseline fights are removed and only the 17 new fights are restored.

Usage (run with the sts2-pycli venv python; set WARREPORT_DB_PORT for a test
instance, default 3306):
    python recover_unsaved.py plan  --out tmp/recovery/plan.json
    python recover_unsaved.py apply --plan tmp/recovery/plan.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def find_root():
    env = os.environ.get("WAR_WORKSPACE")
    if env:
        return Path(env)
    p = Path(__file__).resolve()
    for q in [p.parent, *p.parents]:
        if (q / "tools" / "spire-mentor" / "sts2-pycli").is_dir():
            return q
    raise SystemExit("workspace root not found (set WAR_WORKSPACE)")


ROOT = find_root()
sys.path.insert(0, str(ROOT / "scripts" / "sts2-war-report"))
import war_db  # noqa: E402

SNAP_ROOT = Path(os.path.expandvars(r"%LOCALAPPDATA%\SpireMentor\snapshots"))
APPDATA = Path(os.path.expandvars(r"%APPDATA%"))
PENDING = ROOT / "tmp" / "sts2-war-report" / "pending.json"
SIMLAB = ROOT / "tools" / "spire-mentor" / "sts2-pycli" / "results" / "simlab"
TRIALS_FOR = {"Monster": 10, "Elite": 30, "Boss": 30}
SWEEP_RE = re.compile(r"^(\d{8}-\d{6})-war-report-(.+)-(\d+)$")


def history_root():
    hits = sorted(APPDATA.glob("SlayTheSpire2/steam/*/modded/profile1/saves/history"))
    return hits[0] if hits else None


HIST_ROOT = history_root()


def parse_when(s):
    return dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S")


def epoch(when_str):
    return int(parse_when(when_str).timestamp())


def iso_utc_to_local(s):
    s = s.rstrip("Z")
    frac = 0
    if "." in s:
        s, f = s.split(".", 1)
        frac = int((f + "000000")[:6])
    d = dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc, microsecond=frac)
    return d.astimezone().replace(tzinfo=None)


def flatten_history(mph):
    """All map-history nodes and the fights (ENCOUNTER rooms) in order."""
    nodes, fights = [], []
    for ai, act in enumerate(mph or []):
        for node in act:
            st = (node.get("player_stats") or [{}])[0]
            nodes.append({"act": ai + 1, "type": node.get("map_point_type"), "hp": st.get("current_hp"),
                          "max_hp": st.get("max_hp")})
            for r in node.get("rooms") or []:
                mid = r.get("model_id") or ""
                if not mid.startswith("ENCOUNTER."):
                    continue
                fights.append({
                    "act": ai + 1, "enc": mid[len("ENCOUNTER."):], "room_type": (r.get("room_type") or "").lower(),
                    "turns": r.get("turns_taken"), "hp": st.get("current_hp"), "max_hp": st.get("max_hp"),
                    "dt": st.get("damage_taken"), "healed": st.get("hp_healed"),
                    "prev_hp": nodes[-2]["hp"] if len(nodes) >= 2 else None,
                })
    return nodes, fights


# ---------------------------------------------------------------- sweeps
def _build_sweep_index():
    out = []
    if not SIMLAB.is_dir():
        return out
    for d in os.listdir(SIMLAB):
        m = SWEEP_RE.match(d)
        if not m or not os.path.isdir(SIMLAB / d):
            continue
        try:
            ts = dt.datetime.strptime(m.group(1), "%Y%m%d-%H%M%S")
        except ValueError:
            continue
        out.append({"ts": ts, "enc": m.group(2), "trials": int(m.group(3)), "dir": SIMLAB / d, "name": d})
    out.sort(key=lambda x: x["ts"])
    return out


SWEEPS = _build_sweep_index()
_SWEEP_CACHE = {}


def sweep_rows(path):
    """Rows from rows.jsonl, or None if the sweep is still incomplete."""
    p = Path(path) / "rows.jsonl"
    if not p.is_file():
        return None
    rows = []
    try:
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
    except Exception:
        return None
    return rows


def agg_rows(rows):
    vals = sorted(float(r["dmg_taken"]) for r in rows)
    n = len(rows)
    wins = sum(1 for r in rows if r.get("victory"))
    turns = sum(float(r.get("turns") or 0) for r in rows)

    def q(p):
        return vals[min(n - 1, max(0, round(p * (n - 1))))] if n else None

    hp_starts = sorted({int(r.get("hp_start")) for r in rows if r.get("hp_start") is not None})
    return {"n": n, "win_rate": round(wins / n, 4) if n else None,
            "mean": round(sum(vals) / n, 2) if n else None,
            "median": q(0.5), "p90": q(0.9),
            "turns": round(turns / n, 2) if n else None,
            "values": vals, "hp_starts": hp_starts}


def sweep_agg(sw):
    key = sw["name"]
    if key not in _SWEEP_CACHE:
        rows = sweep_rows(sw["dir"])
        _SWEEP_CACHE[key] = agg_rows(rows) if rows else None
    return _SWEEP_CACHE[key]


def match_sweep(enc, trials, when, *, max_hp=None, hp_hint=None, fatal=False, dmg=None, window_s=900):
    """Latest completed sweep with the same encounter/trials that finished
    no later than the pending record (and within the window)."""
    lo = when - dt.timedelta(seconds=window_s)
    hi = when + dt.timedelta(seconds=2)
    cands = [s for s in SWEEPS if lo <= s["ts"] <= hi and s["enc"] == enc and s["trials"] == trials]
    chosen = None
    for sw in reversed(cands):
        a = sweep_agg(sw)
        if not a or a["n"] != trials:
            continue
        hs = a["hp_starts"]
        if len(hs) != 1:
            continue
        hp0 = hs[0]
        if max_hp is not None and hp0 > max_hp:
            continue
        if hp_hint is not None and hp0 != hp_hint:
            continue
        if fatal and dmg is not None and hp0 != dmg:
            continue
        chosen = (sw, a)
        break
    if chosen is None:
        return None
    sw, a = chosen
    return sw, a


# ----------------------------------------------------------- run discovery
def load_pending():
    return json.load(open(PENDING, encoding="utf-8"))


def latest_snapshot_file(d):
    fs = sorted(f for f in os.listdir(d) if f.endswith(".run.json"))
    return (d / fs[0], d / fs[-1]) if fs else (None, None)


def snapshot_info(d):
    first, last = latest_snapshot_file(d)
    if not first:
        return None
    jf = json.load(open(first, encoding="utf-8"))
    jl = json.load(open(last, encoding="utf-8"))
    pl = (jf.get("players") or [{}])[0]
    idx = json.load(open(d / "index.json", encoding="utf-8")) if (d / "index.json").is_file() else []
    pcs = [{"seq": e["Seq"], "floor": e.get("Floor"), "act": e.get("Act"), "ts": iso_utc_to_local(e["Ts"])}
           for e in idx if e.get("PostCombat") and e.get("Ts")]
    return {"dir": d, "first": first, "last": last, "jf": jf, "jl": jl, "idx": idx, "pcs": pcs,
            "seed": (jl.get("rng") or {}).get("seed"), "start_time": int(jf.get("start_time") or 0),
            "run_time": jl.get("run_time"), "win_time": jl.get("win_time"),
            "character": str(pl.get("character_id") or pl.get("character") or ""),
            "ascension": jf.get("ascension"), "num_reloads": jf.get("num_reloads")}


def load_runs_db(seed=None):
    conn = war_db._connect()
    try:
        cur = conn.cursor()
        if seed is None:
            cur.execute("SELECT run_id, seed, character_id, ascension, game_version, started_at, ended_at, outcome, "
                        "end_floor, end_act FROM runs ORDER BY run_id")
        else:
            cur.execute("SELECT run_id, seed, character_id, ascension, game_version, started_at, ended_at, outcome, "
                        "end_floor, end_act FROM runs WHERE seed=%s ORDER BY run_id", (seed,))
        cols = [c[0] for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        cur.execute("SELECT run_id, prediction_key, fight_id, settled_at FROM fights")
        fcols = [c[0] for c in cur.description]
        fights = [dict(zip(fcols, r)) for r in cur.fetchall()]
        return rows, fights
    finally:
        conn.close()


def db_fights_of(run_id):
    conn = war_db._connect()
    try:
        cur = conn.cursor()
        cur.execute("SELECT fight_id, prediction_key, act, floor, encounter_id, attempt_no, is_sl, settled_at "
                    "FROM fights WHERE run_id=%s ORDER BY fight_id", (run_id,))
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]
    finally:
        conn.close()


def build_plan():
    pending_all = load_pending()
    by_seed = defaultdict(list)
    for i, e in enumerate(pending_all):
        e2 = dict(e)
        e2["_order"] = i
        e2["_when"] = parse_when(e["when"])
        by_seed[e.get("run_seed")].append(e2)
    for v in by_seed.values():
        v.sort(key=lambda e: (e["_when"], e["_order"]))

    db_runs, db_fights = load_runs_db()
    # Only look at the DB gap: snapshots that started before the latest run
    # already present in MySQL cannot be missing (they belong to saved runs).
    latest_started = max((r["started_at"] for r in db_runs if r["started_at"]), default=None)
    cutoff_epoch = (latest_started.timestamp() - 300) if latest_started else 0
    runs_by_seed = defaultdict(list)
    for r in db_runs:
        runs_by_seed[r["seed"]].append(r)
    settled_by_run = defaultdict(list)
    for f in db_fights:
        if f["settled_at"] is not None:
            settled_by_run[f["run_id"]].append(f)

    # snapshot dirs for this seed, in start-time order
    snap_dirs = []
    for d in sorted(SNAP_ROOT.iterdir(), key=lambda p: p.name):
        if not d.is_dir() or not (d / "index.json").is_file():
            continue
        try:
            int(d.name)  # run start epoch used as folder name
        except ValueError:
            continue
        snap_dirs.append(d)
    dirs_by_seed = defaultdict(list)
    infos = {}
    for d in snap_dirs:
        try:
            if int(d.name) < cutoff_epoch:
                continue
        except ValueError:
            continue
        inf = snapshot_info(d)
        if inf and inf["seed"]:
            infos[d.name] = inf
            dirs_by_seed[inf["seed"]].append(inf)

    plans = []
    skipped = []
    for seed, infs in dirs_by_seed.items():
        infs.sort(key=lambda x: x["start_time"])
        for k, inf in enumerate(infs):
            d = inf["dir"]
            hist_path = (HIST_ROOT / (d.name + ".run")) if HIST_ROOT else None
            if not hist_path or not hist_path.is_file():
                continue
            try:
                hj = json.load(open(hist_path, encoding="utf-8"))
            except Exception as ex:
                skipped.append((d.name, "history unreadable: %s" % ex))
                continue
            hnodes, hfights_all = flatten_history(hj.get("map_point_history"))
            base_encs = [f["enc"] for f in flatten_history(inf["jf"].get("map_point_history"))[1]]
            baseline = len(base_encs) if base_encs else 0
            hfights = hfights_all[baseline:]
            if not hfights:
                continue
            next_start = infs[k + 1]["start_time"] if k + 1 < len(infs) else None
            # pending "when" is written after the prediction finishes, i.e.
            # after the run started.  A small tolerance covers clock jitter.
            lo_epoch = inf["start_time"] - 5
            pend = [e for e in by_seed.get(seed, [])
                    if epoch(e["when"]) >= lo_epoch and (next_start is None or epoch(e["when"]) < next_start)]
            if not pend:
                skipped.append((d.name, "no pending fightstart records (older than pending history)"))
                continue
            # first sweep time is what the DB writer used for runs.started_at
            first_sweep = None
            for e in pend:
                trials = TRIALS_FOR.get(str(e.get("node_type") or "Monster"), 10)
                got = match_sweep(e["encounter"], trials, e["_when"])
                if got:
                    first_sweep = got[0]["ts"]
                    break
            expected_start = first_sweep or (pend[0]["_when"] - dt.timedelta(seconds=30))
            # find the DB run matching this attempt (same seed, started_at nearby)
            candidates = [r for r in runs_by_seed.get(seed, [])
                          if r["started_at"] and abs((r["started_at"] - expected_start).total_seconds()) <= 180]
            db_run = max(candidates, key=lambda r: r["run_id"]) if candidates else None
            if db_run and db_run["outcome"] != "unknown" and len(settled_by_run[db_run["run_id"]]) >= len(hfights):
                skipped.append((d.name, "already saved (run_id %s, %s, %d settled)" % (
                    db_run["run_id"], db_run["outcome"], len(settled_by_run[db_run["run_id"]]))))
                continue

            # ---- match history fights to pending entries (latest first)
            pair = {}
            used = set()
            j = len(pend) - 1
            missing = []
            for hi in range(len(hfights) - 1, -1, -1):
                h = hfights[hi]
                while j >= 0:
                    p = pend[j]
                    if (str(p.get("encounter")) == h["enc"]
                            and str(p.get("node_type") or "").lower() == (h["room_type"] or "").lower()
                            and int(p.get("act") or 0) == h["act"]):
                        break
                    j -= 1
                if j < 0:
                    missing.append({"act": h["act"], "enc": h["enc"], "turns": h["turns"]})
                    continue
                pair[hi] = j
                used.add(j)
                j -= 1
            fatal_idx = None
            for hi, h in enumerate(hfights):
                if h["hp"] == 0 and h["turns"]:
                    fatal_idx = hi
            outcome = "victory" if hj.get("win") else ("abandoned" if hj.get("was_abandoned") else "death")

            # ---- sweep match for each pending entry
            entry_info = {}
            for i, p in enumerate(pend):
                trials = TRIALS_FOR.get(str(p.get("node_type") or "Monster"), 10)
                hi = next((k for k, v in pair.items() if v == i), None)
                h = hfights[hi] if hi is not None else None
                hp_hint = None
                if h is None:
                    # failed attempt: same (act,floor,encounter) as the next
                    # successful/failed attempt later in this run starts from
                    # the same saved state -> that attempt's hp_before is the hint
                    for jj in range(i + 1, len(pend)):
                        p2 = pend[jj]
                        if (p2.get("act") == p.get("act") and p2.get("floor") == p.get("floor")
                                and p2.get("encounter") == p.get("encounter")):
                            got2 = match_sweep(p2["encounter"], TRIALS_FOR.get(str(p2.get("node_type") or "Monster"), 10), p2["_when"])
                            if got2 and len(got2[1]["hp_starts"]) == 1:
                                hp_hint = got2[1]["hp_starts"][0]
                            break
                fatal = (hi == fatal_idx)
                got = match_sweep(p["encounter"], trials, p["_when"], max_hp=(h or {}).get("max_hp"),
                                  hp_hint=hp_hint, fatal=fatal, dmg=(h or {}).get("dt"))
                entry_info[i] = {"sweep": got[0] if got else None, "agg": got[1] if got else None}
                if got:
                    # sanity: hp_before should not be below the previous room's HP
                    hp0 = got[1]["hp_starts"][0]
                    if h is not None and h.get("prev_hp") is not None and not fatal and hp0 < h["prev_hp"]:
                        entry_info[i]["warn"] = "hp_start %s < prev_hp %s" % (hp0, h["prev_hp"])

            # ---- build fight rows for ALL pending entries of this run
            new_fights = []
            for i, p in enumerate(pend):
                hi = next((k for k, v in pair.items() if v == i), None)
                h = hfights[hi] if hi is not None else None
                fatal = (hi is not None and hi == fatal_idx)
                info = entry_info[i]
                sw, agg = info["sweep"], info["agg"]
                hp_before = agg["hp_starts"][0] if agg and len(agg["hp_starts"]) == 1 else None
                hp_source = "sweep.hp_start" if hp_before is not None else None
                if hp_before is None and h is not None and h.get("prev_hp") is not None:
                    hp_before = h["prev_hp"]
                    hp_source = "fallback prev room HP"
                hp_after = actual = turns = percentile = None
                settled = h is not None
                if h is not None:
                    turns = int(h["turns"]) if h["turns"] is not None else None
                    if fatal:
                        if hp_before is None:
                            hp_before = h["dt"]
                            hp_source = "fatal damage_taken"
                        actual = int(hp_before)
                        hp_after = 0
                    elif outcome == "victory" and hi == len(hfights) - 1:
                        # The victory screen posts the real remaining HP (the
                        # game has already applied end-of-fight healing).  The
                        # mid-fight formula damage_taken-6 can exceed hp_before
                        # on the last boss (e.g. YA073 AEONGLASS: 43 HP, 53
                        # damage, final HP 9).  run88's final fight validates
                        # this: hp_before 61 -> final HP 8 -> actual 53.
                        hp_after = int(h["hp"]) if h["hp"] is not None else None
                        actual = int(hp_before) - hp_after if hp_before is not None and hp_after is not None else None
                    else:
                        actual = int(h["dt"]) - 6
                        hp_after = int(hp_before) - actual if hp_before is not None else None
                    if agg and agg["values"] and actual is not None:
                        vals = agg["values"]
                        percentile = round(100 * sum(1 for v in vals if v < actual) / len(vals))
                rec = {
                    "prediction_key": str(p.get("group_id") or ""),
                    "pending_index": i,
                    "pending_when": p["when"],
                    "act": int(p.get("act")), "floor": int(p.get("floor")),
                    "room_type": str(p.get("node_type") or ""),
                    "encounter_id": str(p.get("encounter") or ""),
                    "encounter_name": str(p.get("encounter_display") or p.get("encounter") or ""),
                    "trials": int(agg["n"]) if agg else 0,
                    "win_rate": agg["win_rate"] if agg else None,
                    "median_damage": agg["median"] if agg else None,
                    "p90_damage": agg["p90"] if agg else None,
                    "mean_damage": agg["mean"] if agg else None,
                    "predicted_turns": agg["turns"] if agg else None,
                    "hp_before": int(hp_before) if hp_before is not None else None,
                    "hp_source": hp_source,
                    "settled": settled,
                    "hp_after": hp_after, "actual_damage": actual, "actual_turns": turns, "percentile": percentile,
                    "sweep_id": sw["name"] if sw else None,
                    "sweep_ts": sw["ts"].strftime("%Y-%m-%d %H:%M:%S") if sw else None,
                    "fatal": bool(fatal),
                    "warning": info.get("warn"),
                }
                new_fights.append(rec)

            # ---- started_at / settled_at
            # times: sweep submission time for started_at (matches the live DB
            # within ~2s); post-combat snapshot for settled_at.
            pcs = inf["pcs"]
            pc_i = 0
            for rec in new_fights:
                sw_ts = rec.pop("sweep_ts")
                rec["started_at"] = sw_ts or (parse_when(rec["pending_when"]) - dt.timedelta(seconds=20)).strftime("%Y-%m-%d %H:%M:%S")
                rec["started_at_source"] = "sweep time" if sw_ts else "pending time - 20s (estimate)"
                if not rec["settled"]:
                    continue
                found = None
                for k in range(pc_i, len(pcs)):
                    e = pcs[k]
                    if e["floor"] == rec["floor"] and e["act"] == rec["act"]:
                        found = (k, e)
                        break
                if found and found[1]["ts"] >= parse_when(rec["pending_when"]):
                    pc_i = found[0] + 1
                    rec["settled_at"] = found[1]["ts"].strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                    rec["settled_at_source"] = "post-combat snapshot"
                elif rec["fatal"]:
                    est = parse_when(rec["pending_when"]) + dt.timedelta(seconds=max(25, int(rec["actual_turns"] or 1) * 8))
                    rec["settled_at"] = est.strftime("%Y-%m-%d %H:%M:%S")
                    rec["settled_at_source"] = "estimated (fatal fight, pending time + turns*8s)"
                elif found:
                    pc_i = found[0] + 1
                    rec["settled_at"] = found[1]["ts"].strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                    rec["settled_at_source"] = "post-combat snapshot"
                else:
                    est = parse_when(rec["pending_when"]) + dt.timedelta(seconds=40)
                    rec["settled_at"] = est.strftime("%Y-%m-%d %H:%M:%S")
                    rec["settled_at_source"] = "estimated (no post-combat snapshot)"
            # ---- run-level fields
            last_settled = [r for r in new_fights if r["settled"]]
            end_rec = last_settled[-1] if last_settled else new_fights[-1]
            end_at = None
            if last_settled:
                end_at = _dt(last_settled[-1]["settled_at"])
                if outcome == "victory":
                    end_at = end_at + dt.timedelta(seconds=4)
            run_plan = {
                "snapshot_id": d.name,
                "seed": seed,
                "character_id": normalize_char(inf["character"]),
                "ascension": int(inf["ascension"] or 0),
                "game_version": hj.get("build_id") or "v0.115.0",
                "existing_run_id": db_run["run_id"] if db_run else None,
                "outcome": outcome,
                "started_at": (db_run["started_at"].strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] if db_run
                               else (first_sweep or (pend[0]["_when"] - dt.timedelta(seconds=30))).strftime("%Y-%m-%d %H:%M:%S")),
                "ended_at": end_at.strftime("%Y-%m-%d %H:%M:%S") if end_at else None,
                "end_floor": int(end_rec["floor"]), "end_act": int(end_rec["act"]),
                "baseline_encounters": baseline,
                "history_fights": len(hfights),
                "history_unmatched": missing,
                "pending_entries": len(pend),
                "fights": new_fights,
                "run_start_epoch": inf["start_time"],
            }
            plans.append(run_plan)

    plans.sort(key=lambda r: r["run_start_epoch"])
    return plans, skipped


def normalize_char(ch):
    s = str(ch or "").upper()
    if "IRONCLAD" in s:
        return "IRONCLAD"
    if "SILENT" in s:
        return "SILENT"
    return s.replace("CHARACTER.", "") or "IRONCLAD"


# ---------------------------------------------------------------- apply
def _dt(s):
    if s is None:
        return None
    s = str(s)
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            return dt.datetime.strptime(s, fmt)
        except ValueError:
            pass
    return dt.datetime.fromisoformat(s)


def apply_plan(plan):
    conn = war_db._connect()
    cur = conn.cursor()
    summary = []
    # existing prediction keys
    cur.execute("SELECT fight_id, prediction_key FROM fights WHERE prediction_key IS NOT NULL")
    existing_key = {str(k): int(i) for i, k in cur.fetchall()}
    for run in plan["runs"]:
        run_id = run.get("existing_run_id")
        if run_id is None:
            cur.execute("SELECT run_id FROM runs WHERE seed=%s AND started_at=%s",
                        (run["seed"], _dt(run["started_at"])))
            row = cur.fetchone()
            if row:
                run_id = int(row[0])
            else:
                cur.execute(
                    "INSERT INTO runs(seed, character_id, ascension, game_version, started_at, ended_at, outcome, end_floor, end_act) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (run["seed"], run["character_id"], run["ascension"], run.get("game_version") or "v0.115.0",
                     _dt(run["started_at"]), _dt(run.get("ended_at")), run["outcome"], run.get("end_floor"), run.get("end_act")))
                run_id = int(cur.lastrowid)
        cur.execute("UPDATE runs SET outcome=%s, ended_at=COALESCE(%s, ended_at), end_floor=%s, end_act=%s WHERE run_id=%s",
                    (run["outcome"], _dt(run.get("ended_at")), run.get("end_floor"), run.get("end_act"), run_id))
        # attempt counters from current DB state (existing rows included)
        key_lists = defaultdict(list)
        cur.execute("SELECT fight_id, act, floor, encounter_id, attempt_no, prediction_key FROM fights WHERE run_id=%s ORDER BY fight_id", (run_id,))
        rows = cur.fetchall()
        existing_by_key = {}
        for fid, act, floor, enc, attempt, pkey in rows:
            key_lists[(int(act or 0), int(floor or 0), str(enc))].append(int(fid))
            if pkey:
                existing_by_key[str(pkey)] = int(fid)
        inserted = skipped_existing = updated_existing = 0
        for f in run["fights"]:
            pk = f["prediction_key"]
            if pk and pk in existing_by_key:
                skipped_existing += 1
                continue
            key = (int(f["act"] or 0), int(f["floor"] or 0), str(f["encounter_id"]))
            prior = key_lists[key]
            attempt_no = len(prior) + 1
            is_sl = 1 if prior else 0
            retry_of = prior[-1] if prior else None
            cur.execute(
                "INSERT INTO fights(run_id, prediction_key, started_at, settled_at, act, floor, room_type, encounter_id, "
                "encounter_name, hp_before, hp_after, actual_damage, actual_turns, trials, win_rate, median_damage, "
                "p90_damage, mean_damage, predicted_turns, percentile, attempt_no, is_sl, retry_of_fight_id) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (run_id, pk or None, _dt(f.get("started_at")), _dt(f.get("settled_at")), f["act"], f["floor"],
                 f.get("room_type"), f["encounter_id"], f.get("encounter_name") or f["encounter_id"], f.get("hp_before"),
                 f.get("hp_after"), f.get("actual_damage"), f.get("actual_turns"), f.get("trials"), f.get("win_rate"),
                 f.get("median_damage"), f.get("p90_damage"), f.get("mean_damage"), f.get("predicted_turns"),
                 f.get("percentile"), attempt_no, is_sl, retry_of))
            fid = int(cur.lastrowid)
            key_lists[key].append(fid)
            if pk:
                existing_key[pk] = fid
            inserted += 1
        summary.append({"run_id": run_id, "seed": run["seed"], "snapshot": run["snapshot_id"], "outcome": run["outcome"],
                        "inserted_fights": inserted, "existing_skipped": skipped_existing})
        print("run %s %s (%s): inserted %d, skipped-existing %d" % (
            run_id, run["seed"], run["outcome"], inserted, skipped_existing))
    conn.close()
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["plan", "apply"])
    ap.add_argument("--out", default=str(ROOT / "tmp" / "recovery" / "plan.json"))
    ap.add_argument("--plan", default=None)
    args = ap.parse_args()
    if args.action == "plan":
        plans, skipped = build_plan()
        out = {"generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
               "pending_file": str(PENDING), "sweeps_dir": str(SIMLAB),
               "runs": plans}
        outp = Path(args.out)
        outp.parent.mkdir(parents=True, exist_ok=True)
        outp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print("wrote", outp)
        print("runs to recover:", len(plans), "| new fights:", sum(len(r["fights"]) for r in plans))
        for r in plans:
            print("  %s seed=%s existing_run=%s outcome=%s fights(history)=%d pending=%d baseline=%d" % (
                r["snapshot_id"], r["seed"], r["existing_run_id"], r["outcome"], r["history_fights"],
                r["pending_entries"], r["baseline_encounters"]))
            for f in r["fights"]:
                print("    #%s %s f%s %s %s hp=%s act=%s turns=%s pct=%s sweep=%s %s%s" % (
                    f["pending_index"], f["room_type"][:1], f["floor"], f["encounter_id"][:32],
                    "SETTLED" if f["settled"] else "open", f["hp_before"], f["actual_damage"], f["actual_turns"],
                    f["percentile"], (f["sweep_id"] or "-")[:46],
                    f["settled_at_source"] if f["settled"] else "", (" WARN:" + f["warning"]) if f.get("warning") else ""))
            if r["history_unmatched"]:
                print("    UNMATCHED HISTORY FIGHTS:", r["history_unmatched"])
        print("skipped dirs:", len(skipped))
        for s in skipped:
            print("  ", s[0], "-", s[1])
    else:
        p = Path(args.plan) if args.plan else Path(args.out)
        plan = json.load(open(p, encoding="utf-8"))
        summary = apply_plan(plan)
        outp = Path(args.plan).with_name(Path(args.plan).stem + ".applied.json")
        outp.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
        print("wrote", outp)


if __name__ == "__main__":
    main()
