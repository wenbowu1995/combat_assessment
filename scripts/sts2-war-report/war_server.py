#!/usr/bin/env python3
"""Local HTTP service for the WarReport in-game mod (port 8765).

Endpoints (all local, 127.0.0.1:8765):
  GET  /api/war/health                 -> {"ok": true, "db": bool, "db_error": str|null,
                                            "sim_auto": bool, "sim_fast": bool}
  POST /api/war/candidates  {state}    -> {"nodes":[... player-visible candidates ...]}
  POST /api/war/simulate    {state, encounter, trials}
                                        -> {win_rate, mean, median, p90, ...}
  POST /api/war/auto        {state}    -> candidates + MCTS for ALL of them
                                          (manual refresh; fast backend 127.0.0.1:8078)
                                          trials by node type: Monster 10, Elite 30, Boss 30
  POST /api/war/fightstart  {state}    -> auto record the actual fight forecast (fast auto
                                          backend 8077); writes fight_active.json + fought history
  POST /api/war/post        {state[, hp_now]} -> immediate settlement: actual HP change
                                          + candidate win_rate/median/p90/percentile
  POST /api/war/boss        {state}    -> this act's boss win rate (30 MCTS deals, fast backend), separate
                                          background request after the settlement is shown

Run with the sts2-pycli venv python (needs simlab + the workbench servers):
  .venv\\Scripts\\python.exe scripts\\sts2-war-report\\war_server.py
"""
from __future__ import annotations

import json
import os
import socket
import sys
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import war_report as W  # noqa: E402
import war_db as DB  # noqa: E402

BOSS_TRIALS = max(1, int(os.environ.get("WAR_BOSS_TRIALS", "30")))  # BOSS 预测/本幕BOSS评估的起手数
TRIALS_FOR = {"Monster": 10, "Elite": 30, "Boss": BOSS_TRIALS}
FAST_SIM = "http://127.0.0.1:8078"   # manual F3 refresh and boss predictions use the fast backend
BOSS_BASE = os.environ.get("WAR_BOSS_BASE", FAST_SIM)
FIGHT_ACTIVE = W.ROOT / "tmp" / "sts2-war-report" / "fight_active.json"


def _port_open(url, timeout=0.4):
    """True when the workbench port in a http://127.0.0.1:NNNN base answers."""
    try:
        port = int(str(url).rsplit(":", 1)[-1].strip("/"))
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except Exception:
        return False


def _download(st, enc, trials, out):
    rs = st["run_state"]
    return {
        "when": time.strftime("%Y-%m-%d %H:%M:%S"),
        "state_path": None,
        "act": st.get("act"), "act_name": st.get("act_name"), "floor": st.get("floor"),
        "run_seed": st.get("seed"),
        "encounter": enc, "hp_before": int(rs["hp"]), "max_hp": int(rs["max_hp"]),
        "trials": trials, **out,
    }


def _brief(enc, disp, r):
    return {"encounter": enc, "display": disp, "win_rate": r.get("win_rate"), "median": r.get("median"),
            "p90": r.get("p90"), "mean": r.get("mean"), "max": r.get("max"),
            "turns": r.get("turns"), "wall_s": r.get("wall_s"), "trials": r.get("n")}


def _boss_diag(st, body, reason):
    """Temporary diagnostic for missing/failed act-boss checks."""
    try:
        base = W.ROOT / "tmp" / "sts2-war-report"
        base.mkdir(parents=True, exist_ok=True)
        mp = st.get("map") if isinstance(st, dict) else None
        rs = st.get("run_state") if isinstance(st, dict) else None
        rec = {
            "when": time.strftime("%Y-%m-%d %H:%M:%S"), "reason": str(reason)[:500],
            "fight_id": body.get("fight_id"), "boss_id_req": body.get("boss_id"),
            "advice_for": st.get("advice_for") if isinstance(st, dict) else None,
            "floor": st.get("floor") if isinstance(st, dict) else None,
            "act": st.get("act") if isinstance(st, dict) else None,
            "map_keys": list(mp.keys()) if isinstance(mp, dict) else None,
            "map_boss": mp.get("boss") if isinstance(mp, dict) else None,
            "awaiting_second_boss": rs.get("awaiting_second_boss") if isinstance(rs, dict) else None,
            "is_last_act": rs.get("is_last_act") if isinstance(rs, dict) else None,
            "state_keys": list(st.keys()) if isinstance(st, dict) else None,
        }
        with open(base / "boss_diag.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        (base / "boss_diag_state.json").write_text(json.dumps(st, ensure_ascii=False)[:400000], encoding="utf-8")
    except Exception:
        pass


class Handler(BaseHTTPRequestHandler):
    # HTTP/1.1 keep-alive.  BaseHTTPRequestHandler defaults to HTTP/1.0, which
    # closes the socket after every response; the MOD's static .NET HttpClient
    # occasionally hit a just-closed socket on the very next request (the boss
    # check right after /post) and failed with "An error occurred while sending
    # the request." / HttpIOException ResponseEnded.  Every response goes
    # through _json(), which sets Content-Length, so HTTP/1.1 framing is sound.
    protocol_version = "HTTP/1.1"
    timeout = 60  # idle keep-alive connections are closed instead of leaking threads

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        try:
            self.wfile.write(b)
        except Exception:
            pass

    def do_GET(self):
        if self.path == "/api/war/health":
            # ok stays true as long as this API answers. db / sim_* tell the
            # in-game MOD whether results can actually be stored or predicted.
            db_ok, db_err = DB.ping()
            self._json(200, {"ok": True, "db": bool(db_ok), "db_error": db_err,
                             "sim_auto": _port_open(W.BASE), "sim_fast": _port_open(FAST_SIM)})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except Exception:
            self._json(400, {"error": "bad json"})
            return
        try:
            if self.path == "/api/war/candidates":
                st = body.get("state", body)
                cands, names = W.player_candidates(st)
                self._json(200, {"nodes": cands})
                return

            if self.path == "/api/war/simulate":
                st = body["state"]
                enc = body["encounter"]
                trials = int(body.get("trials", 100))
                out = W.run_mcts(st, enc, trials)
                pend = W.load_pending()
                pend.append(_download(st, enc, trials, out))
                W.save_pending(pend)
                self._json(200, out)
                return

            if self.path == "/api/war/fightstart":
                # Called automatically when a combat starts: the actual encounter is
                # known (top-level encounter_id) -> one forecast, right trials count.
                st = body["state"]
                enc = body.get("encounter") or st.get("encounter_id")
                if not enc:
                    self._json(400, {"error": "no encounter_id"})
                    return
                rt = str(st.get("room_type") or "Monster")
                # All BOSS predictions use the 30-start budget (not the old
                # 50 that the installed MOD may still request).
                trials = BOSS_TRIALS if rt == "Boss" else int(body.get("trials") or TRIALS_FOR.get(rt, 10))
                group_id = str(int(time.time() * 1000))
                try:
                    names, _ = W._catalog_names_and_pools(st)
                except Exception:
                    names = {}
                display = names.get(enc) or W.EVENT_ENCOUNTER_DISPLAY.get(enc, enc)
                fight_id = None
                try:
                    # Reserve the run/fight BEFORE the (sometimes very slow)
                    # prediction.  A boss 50-start sweep can finish after the
                    # run's victory; inserting first keeps the fight attached
                    # to the correct run instead of creating a new run_id.
                    fight_id = DB.on_fightstart(st, {
                        "group_id": group_id, "node_type": rt, "encounter": enc,
                        "encounter_display": display, "trials": 0,
                    }, {})
                except Exception:
                    traceback.print_exc()
                out = {}
                pred_error = None
                try:
                    sim_base = BOSS_BASE if rt == "Boss" else None
                    try:
                        out = W.run_mcts(st, enc, trials, base=sim_base)
                    except (Exception, SystemExit):
                        if sim_base is not None:
                            traceback.print_exc()
                            out = W.run_mcts(st, enc, trials)
                        else:
                            raise
                    rec = _download(st, enc, trials, out)
                    if fight_id:
                        try:
                            DB.update_fight_prediction(fight_id, rec, out)
                        except Exception:
                            traceback.print_exc()
                except (Exception, SystemExit) as exc:
                    pred_error = f"{type(exc).__name__}: {exc}"
                    traceback.print_exc()
                    try:
                        rec = _download(st, enc, trials, {})
                    except Exception:
                        rs = st.get("run_state") or {}
                        rec = {"when": time.strftime("%Y-%m-%d %H:%M:%S"), "state_path": None,
                               "act": st.get("act"), "act_name": st.get("act_name"),
                               "floor": st.get("floor"), "run_seed": st.get("seed"),
                               "encounter": enc, "hp_before": int(rs.get("hp") or 0),
                               "max_hp": int(rs.get("max_hp") or 0),
                               "trials": 0, "values": []}
                rec["group_id"] = group_id
                rec["node_type"] = rt
                rec["encounter_display"] = display
                if pred_error:
                    rec["prediction_error"] = pred_error
                try:
                    hist = W.load_pending()
                    hist.append({"fought": True, "run_seed": st.get("seed"), "act": st.get("act"),
                                 "act_name": st.get("act_name"), "floor": st.get("floor"),
                                 "encounter": enc, "encounter_display": rec["encounter_display"],
                                 "node_type": rt, "when": rec["when"], "group_id": rec["group_id"]})
                    W.save_pending(hist)
                except Exception:
                    traceback.print_exc()
                FIGHT_ACTIVE.parent.mkdir(parents=True, exist_ok=True)
                FIGHT_ACTIVE.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
                if not fight_id:
                    try:
                        DB.on_fightstart(st, rec, out)
                    except Exception:
                        traceback.print_exc()
                resp = _brief(enc, rec["encounter_display"], out)
                if pred_error:
                    resp["error"] = pred_error
                self._json(200, resp)
                return

            if self.path == "/api/war/auto":
                st = body.get("state", body)
                nodes, names = W.player_candidates(st)
                plans, order = {}, []
                for nd in nodes:
                    t = TRIALS_FOR.get(nd["type"], 10)
                    for eid in nd["candidates"]:
                        if eid not in plans:
                            plans[eid] = t
                            order.append(eid)
                t0 = time.time()
                res_map = W.run_mcts_multi(st, [(e, plans[e]) for e in order], base=FAST_SIM) if order else {}
                wall = round(time.time() - t0, 1)
                group_id = str(int(time.time() * 1000))
                rs = st["run_state"]
                hp_before = int(rs["hp"])
                max_hp = int(rs["max_hp"])
                pend = W.load_pending()
                out_nodes = []
                for nd in nodes:
                    t = TRIALS_FOR.get(nd["type"], 10)
                    results = []
                    for eid in nd["candidates"]:
                        r = res_map.get(eid)
                        if not r:
                            continue
                        disp = names.get(eid, eid)
                        rec = {"when": time.strftime("%Y-%m-%d %H:%M:%S"), "group_id": group_id,
                               "node_type": nd["type"], "encounter": eid, "encounter_display": disp,
                               "act": st.get("act"), "act_name": st.get("act_name"), "floor": st.get("floor"),
                               "run_seed": st.get("seed"),
                               "hp_before": hp_before, "max_hp": max_hp, "trials": t, **r}
                        pend.append(rec)
                        results.append(_brief(eid, disp, r))
                    out_nodes.append({"index": nd["index"], "type": nd["type"], "why": nd["why"],
                                      "trials": t, "results": results})
                if order:
                    W.save_pending(pend)
                self._json(200, {"group_id": group_id, "wall_s": wall, "nodes": out_nodes})
                return

            if self.path == "/api/war/post":
                st = body.get("state", body)
                # game_over screens carry no run_state; the mod sends hp_now
                # explicitly there (0 on death, remaining HP on a win).
                if body.get("hp_now") is not None:
                    hp_now = int(body["hp_now"])
                else:
                    hp_now = int(st["run_state"]["hp"])
                pend = W.load_pending()
                if not pend:
                    self._json(400, {"error": "没有待结算的战前预测"})
                    return
                used_fa = False
                group = None
                if FIGHT_ACTIVE.exists():
                    try:
                        fa = json.loads(FIGHT_ACTIVE.read_text(encoding="utf-8"))
                    except Exception:
                        fa = None
                    if fa and fa.get("encounter"):
                        group = [fa]
                        used_fa = True
                if group is None:
                    last = pend[-1]
                    gid = last.get("group_id")
                    group = [r for r in pend if r.get("group_id") == gid] if gid is not None else [last]
                hp_before = int(group[0]["hp_before"])
                actual = hp_before - hp_now
                cands = []
                for r in group:
                    vals = r.get("values", [])
                    lt = sum(1 for v in vals if v < actual)
                    pct = round(100 * lt / len(vals)) if vals else None
                    r["consumed"] = True
                    cands.append({"encounter": r["encounter"],
                                  "display": r.get("encounter_display") or r["encounter"],
                                  "median": r.get("median"), "p90": r.get("p90"),
                                  "mean": r.get("mean"), "win_rate": r.get("win_rate"),
                                  "percentile": pct, "trials": len(vals)})
                if used_fa:
                    try:
                        FIGHT_ACTIVE.unlink()
                    except Exception:
                        pass
                else:
                    W.save_pending(pend)
                fight_id_db = None
                try:
                    if used_fa and group and group[0].get("group_id"):
                        fight_id_db = DB.on_post(
                            group[0].get("group_id"), hp_now, actual,
                            cands[0].get("percentile") if cands else None,
                            actual_turns=body.get("actual_turns"),
                            game_over=bool(body.get("game_over")),
                            act=group[0].get("act"), floor=group[0].get("floor"))
                except Exception:
                    traceback.print_exc()
                self._json(200, {"hp_before": hp_before, "hp_now": hp_now, "actual": actual,
                                 "candidates": cands, "fight_id": fight_id_db})
                return

            if self.path == "/api/war/runend":
                st = body.get("state") if isinstance(body, dict) else None
                seed = (body.get("seed") if isinstance(body, dict) else None) or (st.get("seed") if isinstance(st, dict) else None)
                outcome = str(body.get("outcome") or "")
                if outcome not in ("death", "victory", "abandoned") or (not seed and outcome != "abandoned"):
                    self._json(400, {"error": "bad runend"})
                    return
                run_id = DB.end_run(seed, outcome)
                self._json(200, {"ok": bool(run_id), "run_id": run_id, "outcome": outcome})
                return

            if self.path == "/api/war/boss":
                # Separate request: the post-battle settlement returns at once,
                # the act-boss win rate is computed afterwards and appended.
                st = body.get("state", body)
                fight_id_req = body.get("fight_id")
                bid = body.get("boss_id") if isinstance(body, dict) else None
                try:
                    mp = st.get("map") if isinstance(st, dict) else None
                    if not bid and isinstance(mp, dict) and isinstance(mp.get("boss"), dict):
                        bid = mp["boss"].get("id")
                except Exception:
                    bid = None
                if not bid:
                    _boss_diag(st, body, "no_boss_id")
                    self._json(400, {"error": "no boss id"})
                    return
                if not isinstance(st.get("run_state"), dict):
                    _boss_diag(st, body, "no_run_state")
                    self._json(400, {"error": "no run_state"})
                    return
                try:
                    try:
                        br = W.run_mcts(st, bid, BOSS_TRIALS, base=BOSS_BASE)
                    except (Exception, SystemExit):
                        traceback.print_exc()
                        br = W.run_mcts(st, bid, BOSS_TRIALS)
                    try:
                        names, _ = W._catalog_names_and_pools(st)
                    except Exception:
                        names = {}
                    bossres = {"id": bid, "display": names.get(bid, bid),
                               "win_rate": br.get("win_rate"), "median": br.get("median"),
                               "p90": br.get("p90"), "trials": br.get("n")}
                    try:
                        if fight_id_req:
                            DB.on_boss(int(fight_id_req), bossres)
                    except Exception as e:
                        traceback.print_exc()
                        _boss_diag(st, body, "db_on_boss: " + repr(e))
                    self._json(200, bossres)
                except Exception as e:
                    traceback.print_exc()
                    _boss_diag(st, body, "error: " + repr(e))
                    self._json(500, {"error": repr(e)})
                return

            self._json(404, {"error": "not found"})
        except Exception as e:
            traceback.print_exc()
            self._json(500, {"error": repr(e)})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128  # default is 5; more headroom for bursty keep-alive/boss requests


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    print("war_server on http://127.0.0.1:%d" % port, flush=True)
    Server(("127.0.0.1", port), Handler).serve_forever()
