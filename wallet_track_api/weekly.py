"""週次の処理。python -m wallet_track_api.weekly [--wallets N] [--dry]
1. Polymarket の合計の写し（leaderboard・user-pnl・user-stats、候補探しの順位）
2. wallet ごとに、前回の続きから直近の月曜 00:00（米国東部）まで、1 週ずつ集める
3. サイト用 JSON を作り、検査に通ったら書く
★ 出力に出すのは数だけ。上限（7 日で 1 万回）の手前で止まり、続きは次の回。"""
import argparse, csv, datetime as dt, glob, gzip, json, os, sys, time, collections
from zoneinfo import ZoneInfo
from . import store
from .client import Client, Budget, DATA
from .markets import Markets, ts
from .collect import window
from . import build

DAY, WEEK = 86400, 7 * 86400


ET = ZoneInfo("America/New_York")     # 週の区切りは米国東部の月曜 00:00（依頼者の決定、2026-12-13）。夏時間も自動で合う


def monday(t):
    """t 以前でいちばん近い、米国東部の月曜 00:00"""
    d = dt.datetime.fromtimestamp(t, ET).date()
    m = d - dt.timedelta(days=d.weekday())
    return int(dt.datetime(m.year, m.month, m.day, tzinfo=ET).timestamp())


def next_monday(t):
    d = dt.datetime.fromtimestamp(t, ET).date() + dt.timedelta(days=7)
    m = d - dt.timedelta(days=d.weekday())
    return int(dt.datetime(m.year, m.month, m.day, tzinfo=ET).timestamp())


def iso(t):
    """週の名前は米国東部の月曜の日付"""
    return dt.datetime.fromtimestamp(t, ET).date().isoformat()


def watchlist():
    with open(store.path("config/watchlist.csv"), encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["address"] = r["address"].strip().lower()
        assert len(r["address"]) == 42 and r["address"].startswith("0x"), "アドレスの形が違う"
    ex = {a.lower() for a in json.loads(os.environ.get("WT_EXCLUDE", "[]"))}
    if ex & {r["address"] for r in rows}:
        raise SystemExit("除くべきアドレスが一覧に入っている")
    return rows


def used_last7(now):
    n = 0
    for f in glob.glob(str(store.path("ledger/calls/*.jsonl.gz"))):
        if os.path.basename(f).startswith("init-"): continue          # 初回の取り直しは上限の外（依頼者の決定、2026-12-13）
        for l in gzip.open(f, "rt", encoding="utf-8"):
            if json.loads(l)["t"] >= now - WEEK: n += 1
    return n


def snapshots(cli, S, wl, week):
    """合計の写し。封印の外（規則 1）。名前の欄は client が捨てる"""
    cand = {}
    for c in S["leaderboard_categories"]:
        for per in S["candidate_periods"]:
            for so in S["candidate_sorts"]:
                rows = cli.pages("/leaderboard", max_rows=S["candidate_top"], category=c, time_period=per, sort_by=so, limit=S["candidate_top"])
                cand[f"{c}|{per}|{so}"] = [[r.get("user_id"), r.get("rank"), round(r.get("pnl") or 0), round(r.get("volume") or 0)] for r in rows[:S["candidate_top"]]]
    per_w = {}
    for r in wl:
        if r["status"] != "active": continue
        a = r["address"]; lb = []
        for c in S["leaderboard_categories"]:
            for per in S["leaderboard_periods"]:
                d = cli.one("/leaderboard", user=a, category=c, time_period=per)
                if isinstance(d, dict):
                    lb.append({"cat": c, "period": per, "pnl": d.get("pnl"), "vol": d.get("volume"),
                               "rank_pnl": d.get("rank_pnl"), "rank_vol": d.get("rank_volume")})
        pnl = cli.one("/user-pnl", user=a, interval="1m", fidelity="1d")
        st = cli.one("/user-stats", user=a)
        per_w[a] = {"lb": lb, "pnl": [[p["timestamp"], p.get("economic_pnl"), p.get("realized_pnl"), p.get("fees_paid"),
                                       p.get("maker_rebate"), p.get("taker_rebate"), p.get("volume")]
                                      for p in (pnl or {}).get("points", [])],
                    "stats": {k: (st or {}).get(k) for k in ("trades", "biggest_win", "join_date", "all_time_pnl")}}
    store.write(f"state/cand/{week}.json.gz", cand)
    store.write(f"state/lb/{week}.json.gz", per_w)
    return cand


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wallets", type=int, default=0, help="試し：先頭の N 件だけ")
    ap.add_argument("--until", default="", help="試し：この日（月曜）までで止める")
    ap.add_argument("--no-snap", action="store_true")
    ap.add_argument("--max-min", type=float, default=330)
    ap.add_argument("--initial", action="store_true", help="初回の取り直し。呼び出しの上限を使わない")
    ap.add_argument("--snap-only", action="store_true", help="合計の写しだけ取る（wallet は集めない）")
    ap.add_argument("--skip-file", default="", help="この回で取り直しが尽きた wallet（同じ回では飛ばす）")
    ap.add_argument("--max-wallets", type=int, default=0, help="続きが残る wallet を N 件だけ進める（1 なら 1 wallet ずつ上げる）")
    A = ap.parse_args()
    S = store.read("config/settings.json")
    now = int(time.time()); t0 = time.time()
    run_id = dt.datetime.now(dt.timezone.utc).strftime("r%Y%m%dT%H%M%SZ")
    seal, valid, season = (ts(S[k]) for k in ("seal_utc", "valid_utc", "season_start_utc"))
    cap = 10 ** 9 if A.initial else S["calls_per_7days"]
    cli = Client(cap, 0 if A.initial else used_last7(now), gap=S["min_gap_sec"])
    if A.initial: run_id = "init-" + run_id
    wl = watchlist()
    if A.wallets: wl = wl[:A.wallets]
    until = monday(now) if not A.until else monday(ts(A.until + "T12:00:00Z"))
    st = store.read("state/wallets.json", {})
    mk = Markets(cli, seal, valid, store.read("state/markets.json.gz", {}))
    summary = {"run_id": run_id, "until": iso(until), "windows": 0, "rows": 0, "dropped": collections.Counter(),
               "unmatched_taker": 0, "stopped": None, "snap": None, "wallet_errors": 0, "wallets": 0}
    try:
        if not A.no_snap and st.get("_snap") != iso(until):
            cand = snapshots(cli, S, wl, iso(until))
            summary["snap"] = {k.split("|")[0]: 0 for k in cand}
            for k, v in cand.items(): summary["snap"][k.split("|")[0]] += len(v)
            st["_snap"] = iso(until)
        order = sorted([r for r in wl if r["status"] == "active" and st.get(r["address"], {}).get("end", season) < until],
                       key=lambda r: (st.get(r["address"], {}).get("end", season), r["address"]))
        skip = set(open(A.skip_file).read().split()) if A.skip_file and os.path.exists(A.skip_file) else set()
        order = [r for r in order if r["address"] not in skip]
        if A.snap_only: order = []
        if A.max_wallets: order = order[:A.max_wallets]
        summary["wallets"] = len(order)
        for r in order:
            a = r["address"]; end = st.get(a, {}).get("end", season)
            pos_prev = store.read(f"state/pos/{a}.json.gz", {})
            while end < until:
                if cli.left() < S["calls_reserve"] or (time.time() - t0) / 60 > A.max_min:
                    raise Budget("calls" if cli.left() < S["calls_reserve"] else "time")
                s, e = end, min(next_monday(end), until)
                try:
                    got = window(cli, mk, a, s, e, pos_prev, open_snapshot=(e == until))
                except Budget:
                    raise
                except Exception:
                    # 1 件の wallet で取り直しが尽きても全体は止めない。この週は書かず、次の回にこの週から続ける
                    summary["wallet_errors"] += 1
                    if A.skip_file:
                        with open(A.skip_file, "a") as f: f.write(a + "\n")
                    break
                build.merge_week(a, iso(s), got, mk)
                end = e; st.setdefault(a, {})["end"] = end
                store.write(f"state/pos/{a}.json.gz", pos_prev)
                summary["windows"] += 1; summary["rows"] += got["rows"]; summary["dropped"].update(got["dropped"])
                summary["unmatched_taker"] += got["unmatched_taker"]
    except Budget as b:
        summary["stopped"] = str(b)
    finally:
        store.write("state/wallets.json", st)
        store.write("state/markets.json.gz", mk.cache)
        calls = cli.ledger
        if calls:
            p = store.path(f"ledger/calls/{run_id}.jsonl.gz"); p.parent.mkdir(parents=True, exist_ok=True)
            with gzip.open(p, "wt", encoding="utf-8") as f:
                for c in calls: f.write(json.dumps(c) + "\n")
    summary["dropped"] = dict(summary["dropped"]); summary["calls"] = cli.calls
    summary["calls_7d"] = cli.used_before + cli.calls; summary["initial"] = A.initial; summary["minutes"] = round((time.time() - t0) / 60, 1)
    summary["left"] = sum(1 for r in wl if r["status"] == "active" and st.get(r["address"], {}).get("end", season) < until)
    summary["failed_calls"] = cli.gave_up; summary["gamma_split"] = mk.gamma_split
    res = build.publish(S, wl, summary, st)
    summary["checks"] = "ok" if all(c["ok"] for c in res) else "failed"
    store.append_lines("ledger/runs.jsonl", [summary])
    print(json.dumps({k: summary[k] for k in ("run_id", "until", "wallets", "left", "windows", "rows", "dropped", "calls", "calls_7d", "stopped", "wallet_errors", "minutes", "checks")}, ensure_ascii=False))
    for c in res: print(("ok  " if c["ok"] else "NG  ") + c["name"])
    if summary["checks"] != "ok": sys.exit(1)


if __name__ == "__main__":
    main()
