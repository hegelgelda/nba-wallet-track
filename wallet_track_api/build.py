"""市場ごとの表の書き込みと、サイト用 JSON・検査。
site/m/<週>.json        … その週の市場の共通の表（c・t・slug・cat・mark・st）。行を足すだけ
site/w/<addr>/<週>.json … wallet × 週の市場ごとの合計。市場は共通の表の番号 i で引く
site/w/<addr>.json・watch.json・overview.json・ledger.json・manifest.json … 毎回作り直す"""
import csv, datetime as dt, glob, hashlib, json, os, collections
from . import store
from .client import DROP

KEEP = ("open", "valid")
NUM = ("n", "vol", "mk_n", "mk_vol", "buy", "sell", "ph_pre", "ph_in", "ph_post", "rpnl", "fees")


def merge_week(a, week, got, mk):
    mpath = f"site/m/{week}.json"
    M = store.read(mpath, {"week": week, "markets": []})
    idx = {m["c"]: i for i, m in enumerate(M["markets"])}
    rows = []
    for c, v in got["markets"].items():
        lab = mk.get(v["_tok"])
        if lab["mark"] not in KEEP: continue
        if c not in idx:
            idx[c] = len(M["markets"])
            M["markets"].append({k: lab.get(k) for k in ("c", "t", "slug", "cat", "sp", "mark", "st", "game")})
        r = {"i": idx[c], **{k: round(v[k], 2) for k in NUM if v.get(k)}}
        if v.get("closed"): r["closed"] = 1
        rows.append(r)
    store.write(mpath, M)
    store.write(f"site/w/{a}/{week}.json", {"week": week, "rows": rows, "reb": {k: round(x, 2) for k, x in got["rebates"].items()},
                                            "open_cost": None if got["open_cost"] is None else round(got["open_cost"], 2)})


def _week_summary(W, M):
    mk = {i: m for i, m in enumerate(M["markets"])}
    s = collections.defaultdict(float); cats = collections.defaultdict(float)
    for r in W["rows"]:
        m = mk[r["i"]]
        for k in NUM: s[k] += r.get(k, 0)
        cats[m["cat"]] += r.get("vol", 0)
        if m["mark"] == "valid": s["valid_vol"] += r.get("vol", 0)
    n, vol = s["n"], s["vol"]; ph = s["ph_pre"] + s["ph_in"] + s["ph_post"]
    return {"week": W["week"], "vol": round(vol, 2), "n": int(n), "mkts": sum(1 for r in W["rows"] if r.get("n")),
            "avg": round(vol / n, 2) if n else 0, "maker": round(s["mk_n"] / n, 3) if n else None,
            "maker_usd": round(s["mk_vol"] / vol, 3) if vol else None, "rpnl": round(s["rpnl"], 2), "fees": round(s["fees"], 2),
            "open_cost": W.get("open_cost"),
            "ph": {k: round(s["ph_" + k] / ph, 3) for k in ("pre", "in", "post")} if ph else None,
            "reb": round(sum((W.get("reb") or {}).values()), 2), "valid_vol": round(s["valid_vol"], 2),
            "cats": {c: round(v, 2) for c, v in sorted(cats.items(), key=lambda x: -x[1]) if v}}


def _flags(ws):
    if len(ws) < 2: return []
    last, prev = ws[-1], ws[-5:-1]
    f = []
    pavg = sum(x["vol"] for x in prev) / len(prev)
    if last["vol"] == 0 and pavg > 0: f.append(["idle", "今週は動きなし"])
    if pavg == 0 and last["vol"] > 0: f.append(["back", "前の週に動きが無かった"])
    old = set().union(*[set(x["cats"]) for x in prev])
    new = set(last["cats"]) - old
    if new and old: f.append(["cat", "新しい分野: " + ", ".join(sorted(new))])
    pa = [x["avg"] for x in prev if x["avg"]]
    if last["avg"] and pa and last["avg"] > 2 * sum(pa) / len(pa): f.append(["size", "1 約定が前の週の平均の 2 倍超"])
    pm = [x["maker"] for x in prev if x["maker"] is not None]
    if last["maker"] is not None and pm and abs(last["maker"] - sum(pm) / len(pm)) > .2: f.append(["maker", "maker の割合が 20 ポイント超動いた"])
    return f


def publish(S, wl, summary, st):
    out = {}
    Mw = {os.path.basename(p)[:-5]: json.load(open(p, encoding="utf-8")) for p in glob.glob(str(store.path("site/m/*.json")))}
    weeks_all = sorted(Mw)
    lbs = sorted(glob.glob(str(store.path("state/lb/*.json.gz"))))
    lb_last = store.read("state/lb/" + os.path.basename(lbs[-1]), {}) if lbs else {}
    lb_asof = os.path.basename(lbs[-1])[:10] if lbs else None
    pnl_all = collections.defaultdict(dict)
    for p in lbs:
        for a, v in store.read("state/lb/" + os.path.basename(p), {}).items():
            for pt in v.get("pnl", []): pnl_all[a][pt[0]] = pt[1]
    watch, ov_vol, ov_act, ov_tot = [], collections.defaultdict(lambda: [0.0] * len(weeks_all)), \
        collections.defaultdict(lambda: [0] * len(weeks_all)), [0] * len(weeks_all)
    for r in wl:
        a = r["address"]
        ws = []
        for wk in weeks_all:
            W = store.read(f"site/w/{a}/{wk}.json")
            if W is None: continue
            x = _week_summary(W, Mw[wk]); ws.append(x)
            k = weeks_all.index(wk)
            for c, v in x["cats"].items(): ov_vol[c][k] += v; ov_act[c][k] += 1
            if x["vol"]: ov_tot[k] += 1
        L = lb_last.get(a, {})
        pts = sorted(pnl_all[a].items())
        out[f"site/w/{a}.json"] = {"a": a, "status": r["status"], "registered_on": r["registered_on"], "source": r["source"],
                                   "removed_on": r.get("removed_on") or None, "end": st.get(a, {}).get("end"), "weeks": ws,
                                   "lb_asof": lb_asof, "lb": L.get("lb", []), "pm_stats": L.get("stats", {}),
                                   "pm_pnl": [[dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat(), v] for t, v in pts if v is not None]}
        last = ws[-1] if ws else None
        watch.append({"a": a, "status": r["status"], "week": last["week"] if last else None,
                      "vol_w": last["vol"] if last else 0, "vol_all": round(sum(x["vol"] for x in ws), 2),
                      "n_w": last["n"] if last else 0, "maker": last["maker"] if last else None,
                      "rpnl_w": last["rpnl"] if last else 0, "rpnl_all": round(sum(x["rpnl"] for x in ws), 2),
                      "fees_all": round(sum(x["fees"] for x in ws), 2), "reb_w": last["reb"] if last else 0,
                      "top": next(iter(last["cats"]), None) if last else None, "cats_w": last["cats"] if last else {},
                      "flags": _flags(ws), "spark": [x["vol"] for x in ws[-8:]]})
    cats = sorted(ov_vol, key=lambda c: -sum(ov_vol[c]))
    out["site/overview.json"] = {"weeks": weeks_all, "cats": cats, "vol": {c: [round(v, 2) for v in ov_vol[c]] for c in cats},
                                 "active": {c: ov_act[c] for c in cats}, "active_total": ov_tot}
    out["site/watch.json"] = {"week": weeks_all[-1] if weeks_all else None, "rows": watch}
    runs = store.read_lines("ledger/runs.jsonl") + [summary]
    with open(store.path("ledger/hypotheses.csv"), encoding="utf-8") as f: hyp = list(csv.DictReader(f))
    out["site/ledger.json"] = {
        "rules": store.read_lines("ledger/rules.jsonl"),
        "runs": [{"run_id": x["run_id"], "until": x["until"], "windows": x["windows"], "calls": x["calls"], "rows": x["rows"],
                  "dropped": x["dropped"], "stopped": x.get("stopped"), "checks": x.get("checks", "—"), "minutes": x.get("minutes")} for x in runs],
        "openings": store.read_lines("ledger/seal_openings.jsonl"), "hypotheses": hyp,
        "watch_changes": [{"date": r["registered_on"], "a": r["address"], "action": "登録", "reason": r["reason"]} for r in wl] +
                         [{"date": r["removed_on"], "a": r["address"], "action": "外した", "reason": ""} for r in wl if r.get("removed_on")],
        "seal": {"seal": S["seal_utc"], "valid": S["valid_utc"]}}
    if not store.path("site/reports.json").exists(): out["site/reports.json"] = []

    # ---- 検査 ----
    act = [r["address"] for r in wl if r["status"] == "active"]
    behind = [a for a in act if st.get(a, {}).get("end", 0) < st.get("_until_target", 0)]
    checks = []
    # 取り直しが尽きた呼び出しは、Gamma なら割って引き直し、wallet の週ならその週を書かずに次の回へ回す。
    # どちらにも当たらない失敗が残っていたら NG
    loose = summary["failed_calls"] - summary.get("gamma_split", 0) - summary.get("wallet_errors", 0)
    checks.append({"name": "期間", "ok": loose <= 0,
                   "detail": f"取り直しが尽きた呼び出し {summary['failed_calls']}（Gamma で割った {summary.get('gamma_split', 0)}・書かずに次へ回した週 {summary.get('wallet_errors', 0)}）。続きが残る wallet {sum(1 for a in act if summary['until'] > (dt.datetime.fromtimestamp(st.get(a, {}).get('end', 0), dt.timezone.utc).date().isoformat()))}"
                             + (f"（{summary['stopped']} の上限で止めた。次の回に続ける）" if summary["stopped"] else "")})
    dup = 0
    for p in glob.glob(str(store.path("site/w/*/*.json"))):
        ii = [r["i"] for r in json.load(open(p, encoding="utf-8"))["rows"]]; dup += len(ii) - len(set(ii))
    checks.append({"name": "重なり", "ok": dup == 0, "detail": f"同じ市場が 2 度出た行 {dup}"})
    seal_ts = dt.datetime.fromisoformat(S["seal_utc"].replace("Z", "+00:00")).timestamp()
    from .markets import SEAL_SPORTS, HOLD_SPORTS
    def _bad(m):
        parts = set((m.get("sp") or "").split("+"))
        if m["mark"] not in KEEP or parts & HOLD_SPORTS: return True
        if parts & SEAL_SPORTS and (m.get("st") is None and m.get("game") or (m.get("st") or 0) >= seal_ts): return True
        return False
    bad = sum(1 for M in Mw.values() for m in M["markets"] if _bad(m))
    checks.append({"name": "封印", "ok": bad == 0, "detail": f"sealed・hold・unlinked に当たる市場 {bad}"})
    snap = summary.get("snap")
    checks.append({"name": "分野", "ok": snap is None or all(snap.get(c, 0) > 0 for c in S["leaderboard_categories"]),
                   "detail": "この回は写しを取っていない" if snap is None else f"leaderboard 12 分野の行の数の最小 {min(snap.values())}"})
    checks.append({"name": "回数", "ok": summary.get("initial") or summary["calls_7d"] <= S["calls_per_7days"],
                   "detail": (f"初回の取り直し（上限の外）この回 {summary['calls']}" if summary.get("initial") else
                              f"この回 {summary['calls']}・直近 7 日 {summary['calls_7d']}（上限 {S['calls_per_7days']}）")})
    txt = json.dumps(out, ensure_ascii=False) + "".join(json.dumps(M, ensure_ascii=False) for M in Mw.values())
    names = [k for k in DROP if f'"{k}":' in txt]
    checks.append({"name": "名前の欄", "ok": not names, "detail": f"表示名などの欄 {len(names)}"})
    if not all(c["ok"] for c in checks):
        return checks                                   # ★ 落ちたら書かない
    for k, v in out.items(): store.write(k, v)
    body = b"".join(store.path(k).read_bytes() for k in sorted(out)) + b"".join(
        open(p, "rb").read() for p in sorted(glob.glob(str(store.path("site/[mw]/*.json")))))
    store.write("site/manifest.json", {
        "v": hashlib.sha1(body).hexdigest()[:8], "mock": False,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "run_id": summary["run_id"],
        "range": {"start": weeks_all[0] if weeks_all else None, "end": summary["until"]}, "weeks": weeks_all,
        "wallets": {"active": len(act), "removed": len(wl) - len(act)}, "checks": checks,
        "calls": {"week": summary["calls_7d"], "limit": S["calls_per_7days"]}})
    return checks
