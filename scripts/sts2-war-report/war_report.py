#!/usr/bin/env python3
"""战损仪表：战前 MCTS 预测 + 战后掉血对照（WarReport 的核心逻辑）。

用法（用 sts2-pycli 的 venv python）:
  python war_report.py pre  <state.json> [--node N|elite|monster] [--trials 100] [--encounter ID]
  python war_report.py post <state.json>

输入是用 SpireMentor 的 Ctrl+Shift+C 复制/保存的 state 文件
(%LOCALAPPDATA%\\SpireMentor\\state-*.json)。pre 按“玩家可见规则”（幕池、
weak 阶段、无放回袋、不连续、本局已打记录）列出候选遭遇，不读隐藏的预生成
队列；再对选中的遭遇用当前状态跑 MCTS，给出胜率/中位/P90 等。
post 对比实际 HP 变化与待结算预测。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

try:  # Windows consoles/pipes may default to GBK; keep Chinese output UTF-8.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parents[2]
PYCLI = ROOT / "tools" / "spire-mentor" / "sts2-pycli"
sys.path.insert(0, str(PYCLI / "python"))

BASE = "http://127.0.0.1:8077"
PENDING = ROOT / "tmp" / "sts2-war-report" / "pending.json"
NUM_WEAK = {1: 3, 2: 2, 3: 2}
CHAR = {"IRONCLAD": "Ironclad", "SILENT": "Silent", "DEFECT": "Defect",
        "REGENT": "Regent", "NECROBINDER": "Necrobinder", "THE_FOOL": "The Fool"}

# Event fights are not in the scenario builder's encounter registry.  Give the
# builder an explicit monster roster, using a harmless normal encounter as the
# (ignored) placeholder so the builder still runs.  The roster mirrors
# sts2-content's event combat bridge.
EVENT_ENCOUNTER_MONSTERS = {
    "BATTLEWORN_DUMMY_EVENT_ENCOUNTER": ["BattleFriendV1"],
    "BATTLEWORN_DUMMY_EVENT_V1_ENCOUNTER": ["BattleFriendV1"],
    "BATTLEWORN_DUMMY_EVENT_V2_ENCOUNTER": ["BattleFriendV2"],
    "BATTLEWORN_DUMMY_EVENT_V3_ENCOUNTER": ["BattleFriendV3"],
    "DENSE_VEGETATION_EVENT_ENCOUNTER": ["DenseVegetationWriggler"] * 4,
    "MYSTERIOUS_KNIGHT_EVENT_ENCOUNTER": ["MysteriousKnight"],
    "FAKE_MERCHANT_EVENT_ENCOUNTER": ["FakeMerchantMonster"],
}
EVENT_ENCOUNTER_DISPLAY = {
    "BATTLEWORN_DUMMY_EVENT_ENCOUNTER": "历战假人",
    "BATTLEWORN_DUMMY_EVENT_V1_ENCOUNTER": "历战假人",
    "BATTLEWORN_DUMMY_EVENT_V2_ENCOUNTER": "历战假人",
    "BATTLEWORN_DUMMY_EVENT_V3_ENCOUNTER": "历战假人",
    "DENSE_VEGETATION_EVENT_ENCOUNTER": "扭动虫",
    "MYSTERIOUS_KNIGHT_EVENT_ENCOUNTER": "神秘骑士",
    "FAKE_MERCHANT_EVENT_ENCOUNTER": "商人？？？",
    "PUNCH_OFF_EVENT_ENCOUNTER": "拳击构装体",
}
EVENT_ENCOUNTER_PLACEHOLDER = "SEAPUNK_WEAK"


def deck_str(c: dict) -> str:
    s = c["id"]
    if c.get("upgrade_level"):
        s += "+%d" % c["upgrade_level"]
    if c.get("enchantment"):
        s += "@%s:%d" % (c["enchantment"], c.get("enchantment_amount", 1))
    return s


def get_json(path: str, base=None):
    with urllib.request.urlopen((base or BASE) + path, timeout=120) as r:
        return json.loads(r.read())


def req(path: str, payload=None, base=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    r = urllib.request.Request((base or BASE) + path, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=600) as resp:
            b = resp.read()
            return resp.status, json.loads(b) if b else None
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "ignore")


def summarize_state(st: dict) -> dict:
    rs = st["run_state"]
    print("状态: %s A%s · 第%d幕 %s · 第%d层 · HP %d/%d · 金币 %s · 牌 %d 张 · 遗物 %d · 药水 %d 瓶 · 游戏 %s"
          % (rs.get("character"), rs.get("ascension"), st.get("act"), st.get("act_name"),
             st.get("floor"), rs.get("hp"), rs.get("max_hp"), rs.get("gold"),
             len(rs.get("master_deck", [])), len(rs.get("relics", [])),
             len([p for p in rs.get("potions", []) if not p.get("empty")]),
             st.get("game_version")))
    return rs


def visited_counts(st: dict):
    types = {(n["col"], n["row"]): n["type"] for n in st.get("map", {}).get("nodes", [])}
    out = {}
    for v in st.get("map", {}).get("visited", []):
        t = types.get((v["col"], v["row"]), "?")
        out[t] = out.get(t, 0) + 1
    return out


def _catalog_names_and_pools(st: dict):
    cat = get_json("/api/simlab/catalog?game_version=" + urllib.parse.quote(str(st.get("game_version", ""))))
    act_name = str(st.get("act_name", "")).lower()
    names = {e["id"]: e.get("display") or e["id"] for e in cat.get("encounters", [])}
    # Prefer the game's own Simplified-Chinese title (vendor_localization --lang zhs)
    try:
        ver = str(st.get("game_version") or "")
        zh_path = PYCLI / ("localization_zhs_" + ver) / "encounters.json"
        if not zh_path.exists():
            zh_path = PYCLI / "localization_zhs_v0.115.0" / "encounters.json"
        if zh_path.exists():
            zh = json.loads(zh_path.read_text(encoding="utf-8"))
            for k, v in zh.items():
                if k.endswith(".title") and isinstance(v, str):
                    names[k[:-6]] = v
    except Exception:
        pass
    pools = {"Weak": [], "Normal": [], "Elite": [], "Boss": []}
    for e in cat.get("encounters", []):
        if str(e.get("actName", "")).lower() == act_name and e.get("tier") in pools:
            pools[e["tier"]].append(e["id"])
    return names, pools


def _history_for_act(st: dict):
    """Encounters already fought this act in THIS run, from the tool's own records."""
    act_name = st.get("act_name")
    seed = st.get("seed")
    out = []
    for r in load_pending():
        if r.get("act_name") != act_name or not r.get("encounter"):
            continue
        if not r.get("fought"):
            continue
        if seed is not None and r.get("run_seed") != seed:
            continue
        out.append(r["encounter"])
    return out


def player_candidates(st: dict):
    """下一节点在“玩家可见规则”下的候选遭遇（不读隐藏的预生成队列）。

    Rules modelled: act pool; the first NUM_WEAK monster rooms come from the
    Weak pool, the rest from Normal; a bag is drawn without replacement and
    refilled when empty; the immediately previous encounter is excluded.
    History = the fights this tool has recorded (post-confirmation).  If a
    fight was not recorded, the candidates are wider (conservative), never
    narrower than reality.
    """
    names, pools = _catalog_names_and_pools(st)
    tier_of = {eid: t for t, ids in pools.items() for eid in ids}
    seen = _history_for_act(st)
    cnt = visited_counts(st)
    act = int(st.get("act", 1))
    weak_n = NUM_WEAK.get(act, 3)

    def strip_seen(pool, seen_tier, drawn, last):
        if not pool:
            return []
        k = drawn % len(pool)
        cycle = seen_tier[-k:] if k else []
        out = [x for x in pool if x not in cycle]
        if last:
            out = [x for x in out if x != last]
        return out or list(pool)  # engine falls back to an unconstrained grab

    out = []
    for n in st.get("nodes", []):
        typ = n.get("type")
        cands, why = [], ""
        if typ == "Elite":
            seen_t = [x for x in seen if tier_of.get(x) == "Elite"]
            n_el = cnt.get("Elite", 0)
            cands = strip_seen(pools["Elite"], seen_t, n_el, seen_t[-1] if seen_t else None)
            why = "本幕已进精英 %d 次；无放回袋 + 不连续" % n_el
        elif typ == "Monster":
            seen_all = [x for x in seen if tier_of.get(x) in ("Weak", "Normal")]
            n_mon = cnt.get("Monster", 0)
            if n_mon < weak_n:
                seen_t = [x for x in seen_all if tier_of.get(x) == "Weak"]
                cands = strip_seen(pools["Weak"], seen_t, n_mon, seen_t[-1] if seen_t else None)
                why = "本幕已打怪物房 %d 次（< %d，弱怪池）" % (n_mon, weak_n)
            else:
                seen_t = [x for x in seen_all if tier_of.get(x) == "Normal"]
                m = n_mon - weak_n
                cands = strip_seen(pools["Normal"], seen_t, m, seen_t[-1] if seen_t else None)
                why = "本幕已打怪物房 %d 次（弱怪阶段已过，普通池）" % n_mon
        elif typ == "Boss":
            boss_id = None
            try:
                boss_id = (st.get("map") or {}).get("boss", {}).get("id")
            except Exception:
                boss_id = None
            if not boss_id and pools["Boss"]:
                boss_id = pools["Boss"][0]
            cands = [boss_id] if boss_id else []
            why = "Boss 固定（地图上已显示）"
        else:
            why = "未知房/事件，不预测具体遭遇"
        out.append({"index": n.get("index"), "type": typ, "row": n.get("row"), "col": n.get("col"),
                    "candidates": cands, "display": [names.get(c, c) for c in cands], "why": why})
    # The same node type can appear several times on one map screen (e.g. two
    # Monster nodes / two Elite nodes): they share the same pool, show once.
    seen_types = set()
    uniq = []
    for c in out:
        if c["type"] in seen_types:
            continue
        seen_types.add(c["type"])
        uniq.append(c)
    return uniq, names


def agg_results(results: dict):
    vals, wins, n, turns, err = [], 0.0, 0, 0.0, 0
    for b in results.get("buckets", {}).values():
        vals.extend(b.get("dmg_values") or [])
        n += b.get("n", 0)
        wins += b.get("win_rate", 0) * b.get("n", 1)
        turns += b.get("mean_turns", 0) * b.get("n", 1)
        err += b.get("errors", 0)
    vals.sort()

    def q(p):
        return vals[min(len(vals) - 1, max(0, round(p * (len(vals) - 1))))] if vals else None

    return {"n": n, "win_rate": round(wins / n, 4) if n else None,
            "mean": round(sum(vals) / len(vals), 2) if vals else None,
            "median": q(0.5), "p10": q(0.1), "p90": q(0.9),
            "max": max(vals) if vals else None,
            "turns": round(turns / n, 2) if n else None, "errors": err, "values": vals}


def build_start_wire(character, encounter, ascension, seed, hp, max_hp, deck, relics, potions, game_version=None):
    """Build a fresh turn-1 combat like simlab.position.new_position, but resolve
    start-of-turn relic choices first (e.g. Gambling Chip's discard mulligan).

    Those choices are pending_choice steps on the in-memory engine state; the
    wire round-trip loses them, leaving phase=PlayerTurnStart ("PlayerDraw")
    with only end_turn legal -> MCTS loops at the action cap and every
    prediction is 0.  We answer the choice (skip / select nothing when offered)
    and emit the wire at PlayerPlayPhase.
    """
    import sts2_rs

    build_encounter = encounter
    build_monsters = None
    if encounter in EVENT_ENCOUNTER_MONSTERS:
        # Use the real event roster but a valid placeholder encounter id; the
        # scenario builder ignores the placeholder encounter when monsters is
        # supplied.  DenseVegetation's per-slot spawn args are not preserved
        # here, so its four wrigglers use their default slot behavior.
        build_encounter = EVENT_ENCOUNTER_PLACEHOLDER
        build_monsters = list(EVENT_ENCOUNTER_MONSTERS[encounter])

    deck = list(deck)
    relics = list(relics)
    potions = list(potions)
    dropped: list[str] = []
    cs = None
    # The scenario builder's runtime-id table is older than the live state:
    # e.g. DOWSING_ROD (a Neow relic that just adds the DOWSING quest card)
    # is not in it.  Dropping such an entry is far better than failing every
    # forecast of the run; the real card is still in the deck.
    for _ in range(96):
        try:
            cs = sts2_rs.build_scenario_state(
                seed=int(seed), character=character, deck=deck, hp=int(hp), max_hp=int(max_hp),
                relics=relics, encounter=build_encounter, ascension=int(ascension),
                potions=potions, monsters=build_monsters, game_version=game_version)
            break
        except ValueError as ex:
            msg = str(ex)
            m = re.search(r'unknown relic id "([^"]+)"', msg)
            if m and m.group(1) in relics:
                dropped.append("遗物 " + m.group(1))
                relics.remove(m.group(1))
                continue
            m = re.search(r'unknown potion id "([^"]+)"', msg)
            if m and m.group(1) in potions:
                dropped.append("药水 " + m.group(1))
                potions.remove(m.group(1))
                continue
            m = re.search(r'(?:unknown card id|no card spec for) "([^"]+)"', msg)
            if m:
                name = m.group(1)
                hit = next((i for i, c in enumerate(deck)
                            if c == name or c.split("+")[0].split("@")[0] == name), None)
                if hit is not None:
                    dropped.append("卡牌 " + deck[hit])
                    deck.pop(hit)
                    continue
            raise
    if cs is None:
        raise RuntimeError("build_scenario_state failed after dropping unsupported ids")
    if dropped:
        print("[WarReport] 模拟器不认识，本次预测已忽略: " + ", ".join(dropped), flush=True)
    for _ in range(16):
        sd = sts2_rs.state_to_dict(cs)
        if sd.get("phase") == "PlayerPlayPhase":
            break
        la = cs.legal_actions()
        choose = [a for a in la if a.get("action") == "choose"]
        if not choose:
            break
        # skip / select nothing when the choice offers it (Gambling Chip)
        pick = next((a for a in choose if not a.get("selection")), choose[0])
        cs.apply(pick)
    return sts2_rs.state_to_dict(cs)


def run_mcts(st: dict, enc: str, trials: int, base=None):

    rs = st["run_state"]
    deck = [deck_str(c) for c in rs["master_deck"]]
    relics = [r["id"] for r in rs.get("relics", [])]
    potions = [p["id"] for p in rs.get("potions", []) if not p.get("empty")]
    char = CHAR.get(str(rs.get("character", "")).upper(), "Ironclad")
    starts = []
    for seed in range(1, trials + 1):
        wire = build_start_wire(char, enc, int(rs["ascension"]), seed, int(rs["hp"]), int(rs["max_hp"]),
                                deck, relics, potions, st.get("game_version"))
        starts.append([f"{enc}_{seed:04d}", json.dumps(wire)])
    spec = {"name": f"war-report-{enc}-{trials}", "encounters": [], "ascensions": [], "decks": [],
            "strategies": ["mcts"], "n_seeds": 1, "start_states": starts}
    t0 = time.time()
    s, res = req("/api/sweeps", spec, base=base)
    if s != 200:
        raise SystemExit("submit failed: %s %s" % (s, str(res)[:500]))
    sid = res["sweep_id"]
    for _ in range(600):
        s, stt = req("/api/sweeps/" + urllib.parse.quote(sid), base=base)
        if s == 200 and stt.get("status") in ("done", "error", "cancelled"):
            break
        time.sleep(2)
    else:
        raise SystemExit("sweep timeout: " + sid)
    if stt.get("status") != "done":
        raise SystemExit("sweep failed: %s" % stt)
    s, results = req("/api/sweeps/" + urllib.parse.quote(sid) + "/results", base=base)
    if s != 200:
        raise SystemExit("results failed: %s" % str(results)[:300])
    out = agg_results(results)
    out["wall_s"] = round(time.time() - t0, 1)
    out["sweep_id"] = sid
    return out


def load_pending():
    if PENDING.exists():
        try:
            return json.loads(PENDING.read_text(encoding="utf-8"))
        except Exception:
            return []
    return []


def run_mcts_multi(st: dict, plans, base=None):
    """One sweep for several (encounter, trials) plans: seed=1..trials per
    encounter, all start_states together (12 workers).  Returns
    {encounter: stats}.  Used by /api/war/auto (trials 10 normal / 30 elite /
    50 boss)."""
    rs = st["run_state"]
    deck = [deck_str(c) for c in rs["master_deck"]]
    relics = [r["id"] for r in rs.get("relics", [])]
    potions = [p["id"] for p in rs.get("potions", []) if not p.get("empty")]
    char = CHAR.get(str(rs.get("character", "")).upper(), "Ironclad")
    starts = []
    for enc, trials in plans:
        for seed in range(1, trials + 1):
            wire = build_start_wire(char, enc, int(rs["ascension"]), seed, int(rs["hp"]), int(rs["max_hp"]),
                                    deck, relics, potions, st.get("game_version"))
            starts.append(["%s~%04d" % (enc, seed), json.dumps(wire)])
    spec = {"name": "war-auto-" + time.strftime("%H%M%S"), "encounters": [], "ascensions": [], "decks": [],
            "strategies": ["mcts"], "n_seeds": 1, "start_states": starts}
    t0 = time.time()
    s, res = req("/api/sweeps", spec, base=base)
    if s != 200:
        raise RuntimeError("submit failed: %s %s" % (s, str(res)[:400]))
    sid = res["sweep_id"]
    for _ in range(600):
        s, stt = req("/api/sweeps/" + urllib.parse.quote(sid), base=base)
        if s == 200 and stt.get("status") in ("done", "error", "cancelled"):
            break
        time.sleep(1)
    else:
        raise RuntimeError("sweep timeout " + sid)
    if stt.get("status") != "done":
        raise RuntimeError("sweep failed: %s" % stt)
    s, results = req("/api/sweeps/" + urllib.parse.quote(sid) + "/results", base=base)
    if s != 200:
        raise RuntimeError("results failed: %s" % str(results)[:300])
    per = {}
    for k, b in results.get("buckets", {}).items():
        parts = k.split("/")
        label = parts[2] if len(parts) > 2 else k
        enc = label.split("~")[0]
        d = per.setdefault(enc, {"vals": [], "wins": 0.0, "n": 0, "turns": 0.0, "err": 0})
        d["vals"].extend(b.get("dmg_values") or [])
        d["n"] += b.get("n", 0)
        d["wins"] += b.get("win_rate", 0) * b.get("n", 1)
        d["turns"] += b.get("mean_turns", 0) * b.get("n", 1)
        d["err"] += b.get("errors", 0)
    out = {}
    wall = round(time.time() - t0, 1)
    for enc, d in per.items():
        vals = sorted(d["vals"])
        if not vals:
            continue

        def q(p):
            return vals[min(len(vals) - 1, max(0, round(p * (len(vals) - 1))))]

        out[enc] = {"n": d["n"], "win_rate": round(d["wins"] / d["n"], 4) if d["n"] else None,
                    "mean": round(sum(vals) / len(vals), 2), "median": q(0.5), "p10": q(0.1),
                    "p90": q(0.9), "max": max(vals), "turns": round(d["turns"] / d["n"], 2) if d["n"] else None,
                    "errors": d["err"], "values": vals, "wall_s": wall, "sweep_id": sid}
    return out


def save_pending(p):
    PENDING.parent.mkdir(parents=True, exist_ok=True)
    PENDING.write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")


def cmd_pre(args):
    st = json.loads(Path(args.state).read_text(encoding="utf-8"))
    rs = summarize_state(st)
    if args.encounter:
        enc = args.encounter
    else:
        cands, names = player_candidates(st)
        print("下一步节点（按玩家可见规则推算的候选遭遇，不读隐藏队列）：")
        for c in cands:
            print("  [%s] %-8s (%s,%s)  %s  %s" % (c["index"], c["type"], c["col"], c["row"],
                                                    c["why"], "、".join(c["display"]) or "—"))
            for cid, disp in zip(c["candidates"], c["display"]):
                print("        - %s  (%s)" % (disp, cid))
        if args.node is None:
            print("\n用 --node 序号（或 elite/monster）选节点；候选不唯一时再用 --encounter 选具体的")
            return
        pick = None
        for c in cands:
            if str(c["index"]) == str(args.node) or c["type"].lower() == str(args.node).lower():
                pick = c
                break
        if pick is None or not pick["candidates"]:
            raise SystemExit("该节点没有可模拟的候选遭遇")
        if len(pick["candidates"]) == 1:
            enc = pick["candidates"][0]
            print("选定（唯一候选）：%s → %s" % (pick["type"], enc))
        else:
            print("候选不唯一，用 --encounter <ID> 选一个；例如：--encounter " + pick["candidates"][0])
            return
    out = run_mcts(st, enc, args.trials)
    print("MCTS %d 个起手：胜率 %.1f%% · 平均 %.2f · 中位 %s · P90 %s · 最差 %s · %.1f 回合/场 · %.1f 秒"
          % (args.trials, (out["win_rate"] or 0) * 100, out["mean"] or 0, out["median"], out["p90"],
             out["max"], out["turns"] or 0, out["wall_s"]))
    pend = load_pending()
    pend.append({"when": time.strftime("%Y-%m-%d %H:%M:%S"), "state_path": args.state,
                 "act": st.get("act"), "act_name": st.get("act_name"), "floor": st.get("floor"),
                 "run_seed": st.get("seed"),
                 "encounter": enc, "hp_before": int(rs["hp"]), "max_hp": int(rs["max_hp"]),
                 "trials": args.trials, **out})
    save_pending(pend)
    print("已记录一条待结算的战前预测（tmp/sts2-war-report/pending.json）")


def cmd_post(args):
    st = json.loads(Path(args.state).read_text(encoding="utf-8"))
    rs = summarize_state(st)
    pend = load_pending()
    if not pend:
        print("没有待结算的战前预测。")
        return
    rec = pend[-1]
    actual = rec["hp_before"] - int(rs["hp"])
    vals = rec.get("values", [])
    le = sum(1 for v in vals if v <= actual)
    lt = sum(1 for v in vals if v < actual)
    pct = round(100 * lt / len(vals)) if vals else None
    print("战前预测：%s（%s）转 %d 个起手，胜率 %.1f%% · 均值 %.2f · 中位 %s · P90 %s"
          % (rec["encounter"], rec.get("act_name") or "", rec["trials"], (rec.get("win_rate") or 0) * 100,
             rec.get("mean") or 0, rec.get("median"), rec.get("p90")))
    sign = "掉" if actual >= 0 else "回"
    print("实际：HP %d → %d（%s %d）" % (rec["hp_before"], rs["hp"], sign, abs(actual)))
    print("落在模拟分布第 %s 百分位（%d/%d 个模拟起手掉得比这少；越低越好）" % (pct, lt, len(vals)))
    print("注意：这是跟「战前 100 个随机起手」的 MCTS 基准比，含牌运；不是纯操作评分。扣掉同起手牌运要战斗开始时另存状态。")
    rec["consumed"] = True
    save_pending(pend)


def main(argv=None):
    ap = argparse.ArgumentParser(description="战损仪表盘（战前预测 / 战后对照，基于 MCTS 推演）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("pre", help="战前：按规则列出下一场遭遇并跑 MCTS")
    p1.add_argument("state")
    p1.add_argument("--node", default=None, help="下一步节点序号或类型（elite/monster）")
    p1.add_argument("--trials", type=int, default=100)
    p1.add_argument("--encounter", default=None, help="直接指定遭遇 id（跳过节点规则）")
    p1.set_defaults(func=cmd_pre)
    p2 = sub.add_parser("post", help="战后：读新状态，对比上一条战前预测")
    p2.add_argument("state")
    p2.set_defaults(func=cmd_post)
    args = ap.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
