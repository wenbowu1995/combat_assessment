#!/usr/bin/env python3
"""Single-run curve statistics from the WarReport MySQL view v_run_curve.

Usage (with the sts2-pycli venv python, which has PyMySQL + Pillow):
    python war_curve.py --run latest
    python war_curve.py --run 59 --out-dir E:\\...\\artifacts\\sts2

Outputs run<N>-curve.png, run<N>-curve.csv (Excel-friendly UTF-8 BOM) and
run<N>-curve.json into --out-dir.  Data comes only from the view; the view
owns the two-source BOSS win-rate semantics:
  post_fight  this fight's post-fight "current act boss" evaluation (30 starts)
  boss_entry  this fight IS a boss fight, its own opening prediction (30 starts)
  curve_win_pct  post_fight if present, else boss_entry (when the fight is a boss)
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pymysql
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import war_db as DB  # noqa: E402

INK = "#1f2328"
MUTED = "#58616a"
GRID = "#d5dce4"
BLUE = "#2f6fb0"
RED = "#c0392b"
GREEN = "#1e8449"
ROOM_COLOR = {"Monster": "#4a7fb5", "Elite": "#e09a1f", "Boss": "#c0392b"}
ROOM_LIGHT = {"Monster": "#9fbcdd", "Elite": "#efc47f", "Boss": "#e18b7e"}
ROOM_ZH = {"Monster": "普通", "Elite": "精英", "Boss": "BOSS"}


def fnum(v):
    if v is None:
        return None
    return float(v)


def font(size, bold=False):
    p = os.environ.get("WAR_CURVE_FONT", r"C:\Windows\Fonts\msyh.ttc")
    if bold:
        bp = os.path.join(os.path.dirname(p), "msyhbd.ttc")
        if os.path.exists(bp):
            p = bp
    return ImageFont.truetype(p, size)


def fetch(run_arg):
    conn = DB._connect()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            if str(run_arg).lower() in ("latest", "last"):
                cur.execute("SELECT MAX(run_id) AS run_id FROM fights WHERE settled_at IS NOT NULL")
                row = cur.fetchone()
                run_id = row["run_id"] if row else None
            else:
                run_id = int(run_arg)
            if run_id is None:
                raise SystemExit("no settled fights in the database")
            cur.execute("SELECT * FROM v_run_summary WHERE run_id=%s", (run_id,))
            summary = cur.fetchone()
            if not summary:
                raise SystemExit("run %s not found in v_run_summary" % run_id)
            cur.execute("SELECT * FROM v_run_curve WHERE run_id=%s ORDER BY node_no", (run_id,))
            rows = cur.fetchall()
    finally:
        conn.close()
    if not rows:
        raise SystemExit("run %s has no settled fights in v_run_curve" % run_id)
    return int(run_id), summary, rows


def room_stats(rows):
    out = {}
    for r in rows:
        rt = r.get("room_type") or "?"
        e = out.setdefault(rt, {"n": 0, "damage": 0.0, "pct_sum": 0.0, "pct_n": 0})
        e["n"] += 1
        e["damage"] += fnum(r.get("actual_damage")) or 0.0
        if r.get("percentile") is not None:
            e["pct_sum"] += float(r["percentile"])
            e["pct_n"] += 1
    for e in out.values():
        e["pct"] = e["pct_sum"] / e["pct_n"] if e["pct_n"] else None
    return out


def fmt_int(v):
    return "%.0f" % (fnum(v) or 0.0)


def fmt_pct(v):
    if v is None:
        return ""
    s = ("%.1f" % v).rstrip("0").rstrip(".")
    return s + "%"


def fit_font(d, text, max_w, size, bold=False):
    while size > 11:
        f = font(size, bold)
        if d.textlength(text, font=f) <= max_w:
            return f
        size -= 1
    return font(11, bold)


def draw_chart(run_id, summary, rows, out_path):
    W, H = 1920, 1420
    img = Image.new("RGB", (W, H), "#f7f8fa")
    d = ImageDraw.Draw(img)
    left, right = 176, 1852
    n = len(rows)
    step = (right - left) / n

    def cx(i):
        return left + (i + 0.5) * step

    title = "run%d · %s · %s A%s · %s：单局曲线统计" % (
        run_id, summary.get("seed") or "?", summary.get("character_id") or "?",
        summary.get("ascension"), {"victory": "胜利", "death": "死亡", "abandoned": "放弃",
                                   "unknown": "进行中"}.get(str(summary.get("outcome")), str(summary.get("outcome"))))
    d.text((48, 20), title, font=font(40, True), fill=INK)

    all100 = sum(1 for r in rows if fnum(r.get("fight_win_pct")) == 100.0)
    sub1 = "总净掉血 %s · 总回合 %s · 平均百分位 %s · %d 场已结算 / SL %d · 本场遭遇预测胜率 100%%：%d/%d 场" % (
        fmt_int(summary.get("total_actual_damage")), fmt_int(summary.get("total_actual_turns")),
        "%.1f" % (fnum(summary.get("avg_percentile")) or 0.0), int(summary.get("settled_fights") or n),
        int(summary.get("sl_count") or 0), all100, n)
    d.text((48, 84), sub1, font=fit_font(d, sub1, W - 96, 19), fill=MUTED)
    sub2 = ("曲线：post_fight = 该场战后对本幕 BOSS 的评估（30 起手）；该场没有术后评估时（刚打完 BOSS 等）"
            "用 boss_entry = 本场开战预测补位（30 起手）")
    d.text((48, 114), sub2, font=fit_font(d, sub2, W - 96, 18), fill=MUTED)
    st = room_stats(rows)
    parts = []
    for rt in ("Monster", "Elite", "Boss"):
        if rt in st:
            e = st[rt]
            parts.append("%s %s / %d 场 / 平均百分位 %s" % (
                ROOM_ZH[rt], fmt_int(e["damage"]), e["n"],
                "%.1f" % e["pct"] if e["pct"] is not None else "—"))
    sub3 = "按房间类型（净掉血 / 场数 / 平均百分位）：" + " · ".join(parts)
    d.text((48, 144), sub3, font=fit_font(d, sub3, W - 96, 18), fill=MUTED)

    # Act groups (rows are in fight_id order).
    groups = []
    for i, r in enumerate(rows):
        a = r.get("act")
        if not groups or groups[-1][0] != a:
            groups.append([a, i, i])
        else:
            groups[-1][2] = i

    top1, bot1 = 238, 520
    top2, bot2 = 604, 838
    top3, bot3 = 924, 1140

    # alternating act bands behind everything
    for a, i0, i1 in groups:
        if a is not None and int(a) % 2 == 0:
            d.rectangle([left + i0 * step, top1, left + (i1 + 1) * step, bot3], fill="#eef2f7")

    # ---------------- panel 1: BOSS win-rate curve ----------------
    y1 = lambda v: bot1 - (v / 100.0) * (bot1 - top1)
    for v in (0, 25, 50, 75, 100):
        yy = y1(v)
        d.line([(left, yy), (right, yy)], fill=GRID, width=1)
        t = "%d%%" % v
        d.text((left - 12 - d.textlength(t, font=font(16)), yy - 10), t, font=font(16), fill=MUTED)
    d.text((left, top1 - 58), "① 曲线胜率（本幕 BOSS 评估 / BOSS 战开战预测，30 起手）",
           font=font(20, True), fill=INK)
    # legend, right aligned on the same row
    leg_font = font(15)
    items = [("line", BLUE, "post_fight：战后本幕 BOSS 评估（30 起手）"),
             ("diamond", RED, "红菱形：BOSS 战开战预测（30 起手）")]
    leg_w = sum(32 + d.textlength(lb, font=leg_font) + 28 for _, _, lb in items)
    lx = right - leg_w
    for kind, color, lb in items:
        if kind == "line":
            d.line([(lx, top1 - 48), (lx + 26, top1 - 48)], fill=color, width=3)
            d.ellipse([lx + 9, top1 - 54, lx + 21, top1 - 42], fill=color, outline="white", width=2)
        else:
            d.polygon([(lx + 13, top1 - 56), (lx + 21, top1 - 48), (lx + 13, top1 - 40), (lx + 5, top1 - 48)],
                      fill=color, outline="white")
        d.text((lx + 32, top1 - 58), lb, font=leg_font, fill=MUTED)
        lx += 32 + d.textlength(lb, font=leg_font) + 28
    # act labels
    for a, i0, i1 in groups:
        names = []
        for r in rows[i0:i1 + 1]:
            nm = r.get("boss_name")
            if nm and nm not in names:
                names.append(nm)
        lab = "第%s幕" % a + (" · 对 " + " → ".join(names) if names else "")
        fnt = fit_font(d, lab, (i1 - i0 + 1) * step - 6, 15, True)
        d.text(((left + i0 * step + left + (i1 + 1) * step) / 2 - d.textlength(lab, font=fnt) / 2, top1 - 28),
               lab, font=fnt, fill=MUTED)
    # unified curve line (break at missing values)
    seg = []
    for i, r in enumerate(rows):
        v = fnum(r.get("curve_win_pct"))
        if v is None:
            if len(seg) >= 2:
                d.line(seg, fill=BLUE, width=3)
            seg = []
        else:
            seg.append((cx(i), y1(v)))
    if len(seg) >= 2:
        d.line(seg, fill=BLUE, width=3)
    # markers
    for i, r in enumerate(rows):
        v = fnum(r.get("curve_win_pct"))
        if v is None:
            continue
        x, yy = cx(i), y1(v)
        if r.get("curve_source") == "boss_entry":
            d.polygon([(x, yy - 9), (x + 9, yy), (x, yy + 9), (x - 9, yy)], fill=RED, outline="white")
        else:
            d.ellipse([x - 6, yy - 6, x + 6, yy + 6], fill=BLUE, outline="white", width=2)
        # The boss's own opening forecast is always drawn at its own value.
        # When it differs from the unified point (a boss fight that also has a
        # post-fight check for the NEXT boss, e.g. A10 act 3), draw it as a
        # separate diamond instead of outlining the unified point.
        be = fnum(r.get("boss_entry_win_pct"))
        if r.get("room_type") == "Boss" and r.get("curve_source") != "boss_entry" and be is not None:
            ybe = y1(be)
            if abs(be - v) < 1e-6:
                pts = [(x, yy - 11), (x + 11, yy), (x, yy + 11), (x - 11, yy), (x, yy - 11)]
                d.line(pts, fill=RED, width=3)
            else:
                d.polygon([(x, ybe - 9), (x + 9, ybe), (x, ybe + 9), (x - 9, ybe)],
                          fill=RED, outline="white")
                if be < 100.0:
                    txt2 = fmt_pct(be)
                    tw2 = d.textlength(txt2, font=font(13, True))
                    d.text((x - tw2 / 2, ybe + 12), txt2, font=font(13, True), fill=RED)
        if v < 100.0:
            txt = fmt_pct(v)
            tw = d.textlength(txt, font=font(14, True))
            ly = yy + 12 if v >= 85.0 else yy - 26
            d.text((x - tw / 2, ly), txt, font=font(14, True),
                   fill=RED if r.get("curve_source") == "boss_entry" else "#1f4e79")

    # ---------------- panel 2: actual damage bars + cumulative ----------------
    vals = [fnum(r.get("actual_damage")) or 0.0 for r in rows]
    vmax, vmin = max(0.0, max(vals)), min(0.0, min(vals))
    ymax = max(10, int(math.ceil((vmax + 1) / 10.0) * 10))
    ymin = -max(10, int(math.ceil((abs(vmin) + 1) / 10.0) * 10)) if vmin < 0 else 0
    y2 = lambda v: bot2 - (v - ymin) / (ymax - ymin) * (bot2 - top2)
    tick = 20 if (ymax - ymin) <= 120 else 50
    t0 = int(math.ceil(ymin / tick) * tick)
    for v in range(t0, ymax + 1, tick):
        yy = y2(v)
        d.line([(left, yy), (right, yy)], fill=GRID, width=1)
        t = "%d" % v
        d.text((left - 12 - d.textlength(t, font=font(16)), yy - 10), t, font=font(16), fill=MUTED)
    d.line([(left, y2(0)), (right, y2(0))], fill="#9aa3ad", width=2)
    d.text((left, top2 - 28), "② 每场实际掉血（柱，净 HP 变化；负值 = 回血）+ 累计净掉血（深色线，右轴）",
           font=font(20, True), fill=INK)
    bw = step * 0.56
    for i, r in enumerate(rows):
        v = vals[i]
        if v == 0:
            continue
        rt = r.get("room_type") or "?"
        x0, x1 = cx(i) - bw / 2, cx(i) + bw / 2
        yv = y2(v)
        d.rectangle([x0, min(y2(0), yv), x1, max(y2(0), yv)], fill=ROOM_COLOR.get(rt, "#8a94a0"))
        txt = "%+d" % int(v) if v != int(v) else ("%+d" % int(v))
        tw = d.textlength(txt, font=font(13, True))
        ly = yv - 20 if v > 0 else y2(0) - 20
        d.text((cx(i) - tw / 2, ly), txt, font=font(13, True), fill=INK)
    cum, s = [], 0.0
    for v in vals:
        s += v
        cum.append(s)
    cmax = max(cum + [0.0])
    rmax = max(10.0, float(math.ceil(cmax / 50.0) * 50))

    def ry(c):
        return min(bot2, max(top2, bot2 - (max(0.0, c) / rmax) * (bot2 - top2)))

    d.line([(cx(i), ry(c)) for i, c in enumerate(cum)], fill="#263238", width=2)
    for i, c in enumerate(cum):
        d.ellipse([cx(i) - 3, ry(c) - 3, cx(i) + 3, ry(c) + 3], fill="#263238")
    for frac in (0.0, 0.5, 1.0):
        t = "%.0f" % (rmax * frac)
        d.text((right + 8, ry(rmax * frac) - 9), t, font=font(14), fill="#263238")
    d.text((right + 8, top2 - 22), "累计", font=font(14, True), fill="#263238")

    # ---------------- panel 3: percentile ----------------
    y3 = lambda v: bot3 - (v / 100.0) * (bot3 - top3)
    for v in (0, 25, 50, 75, 100):
        yy = y3(v)
        d.line([(left, yy), (right, yy)], fill=GRID, width=1)
        t = str(v)
        d.text((left - 12 - d.textlength(t, font=font(16)), yy - 10), t, font=font(16), fill=MUTED)
    d.line([(left, y3(50)), (right, y3(50))], fill="#b8c2cc", width=1)
    d.text((left, top3 - 28), "③ 每场实际掉血百分位（0–100，越低越好；50 = 中位）",
           font=font(20, True), fill=INK)
    for i, r in enumerate(rows):
        v = fnum(r.get("percentile"))
        if v is None:
            continue
        rt = r.get("room_type") or "?"
        x0, x1 = cx(i) - bw / 2, cx(i) + bw / 2
        d.rectangle([x0, y3(v), x1, bot3], fill=ROOM_LIGHT.get(rt, "#c7ced6"))
        txt = "%.0f" % v
        tw = d.textlength(txt, font=font(13))
        ly = y3(v) - 18
        if ly < top3 + 2:
            ly = top3 + 3
        d.text((cx(i) - tw / 2, ly), txt, font=font(13), fill=INK)

    # ---------------- x labels (encounter / monster-group names) ----------------
    lab_font = font(14)
    for i, r in enumerate(rows):
        text = "f%s %s" % (r.get("floor"), r.get("encounter_name") or r.get("encounter_id") or "?")
        tmp = Image.new("RGBA", (int(lab_font.getlength(text)) + 16, lab_font.size + 18), (0, 0, 0, 0))
        ImageDraw.Draw(tmp).text((8, 4), text, font=lab_font, fill="#333b43")
        rot = tmp.rotate(45, expand=True, resample=Image.BICUBIC)
        img.paste(rot, (int(cx(i) - rot.width + 14), bot3 + 14), rot)

    # ---------------- footer ----------------
    foot1 = ("数据：MySQL 视图 v_run_curve（run%d；%d 场已结算；节点按 fight_id 顺序，标签为遭遇/怪物组合名）。"
             "胜率：post_fight = 战后本幕 BOSS 的 30 起手评估；boss_entry = BOSS 战本场 30 起手开战预测；"
             "统一曲线优先 post_fight、缺则 boss_entry。" % (run_id, n))
    foot2 = ("掉血为净变化（含战后回血）。百分位 = 模拟掉血 < 实际 的比例，越低越好。"
             "胜率 100% 是 30 个起手的生存率，不等于低掉血；本场预测胜率（普通 10 / 精英 30 / BOSS 30 起手）"
             "与 BOSS 曲线不是同一指标。")
    d.text((48, H - 66), foot1, font=fit_font(d, foot1, W - 96, 14), fill=MUTED)
    d.text((48, H - 38), foot2, font=fit_font(d, foot2, W - 96, 14), fill=MUTED)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")


CSV_COLS = ["node_no", "act", "floor", "room_type", "encounter_name", "curve_win_pct", "curve_source",
            "boss_name", "boss_check_win_pct", "boss_check_trials", "boss_entry_win_pct", "fight_win_pct",
            "fight_trials", "actual_damage", "actual_turns", "percentile", "hp_before", "hp_after",
            "is_sl", "attempt_no", "fight_id"]


def write_csv(rows, path):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            out = {}
            for c in CSV_COLS:
                v = r.get(c)
                if isinstance(v, Decimal):
                    v = float(v)
                out[c] = v
            w.writerow(out)


def _json_default(o):
    if isinstance(o, Decimal):
        return float(o)
    if isinstance(o, (datetime, date)):
        return o.isoformat(sep=" ")
    return str(o)


def write_json(run_id, summary, rows, path, png_path):
    data = {"view": "v_run_curve", "run_id": run_id, "summary": summary, "rows": rows,
            "png": png_path.name}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, default=_json_default)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Draw one WarReport run from the v_run_curve MySQL view")
    ap.add_argument("--run", default="latest", help="run_id or 'latest' (default)")
    ap.add_argument("--out-dir", default=str(HERE.parents[1] / "artifacts" / "sts2"),
                    help="directory for run<N>-curve.png/.csv/.json")
    args = ap.parse_args(argv)
    run_id, summary, rows = fetch(args.run)
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    png = out_dir / ("run%d-curve.png" % run_id)
    csvp = out_dir / ("run%d-curve.csv" % run_id)
    jsonp = out_dir / ("run%d-curve.json" % run_id)
    draw_chart(run_id, summary, rows, png)
    write_csv(rows, csvp)
    write_json(run_id, summary, rows, jsonp, png)
    print("wrote", png)
    print("wrote", csvp)
    print("wrote", jsonp)


if __name__ == "__main__":
    main()
