"""wallet × 1 週の窓 [s, e) を取り、sealed・hold・unlinked を捨てた市場ごとの行にまとめる。
★ 生の約定はメモリの上だけで扱い、どこにも書かない。返すのは市場ごとの合計だけ。"""
import collections

OVERLAP = 120     # API の時刻はチェーンより数秒遅い。前の窓の終わりから 120 秒重ねて取り、前の窓の分は落とす
KEEP = ("open", "valid")


def _key(r):
    return (r["transaction_hash"], r["token_id"], r["side"], round(float(r["size"]), 6))


def window(cli, mk, w, s, e, pos_prev, open_snapshot=False):
    """返す物：markets（token ごとの合計）、rebates、dropped（印ごとの捨てた行の数）、pos_prev の更新"""
    allr = cli.pages("/trades", user=w, start=s - OVERLAP, end=e, taker_only="false", limit=1000)
    tk = cli.pages("/trades", user=w, start=s - OVERLAP, end=e, taker_only="true", limit=1000)
    inwin = lambda r: s <= int(r["timestamp"]) < e
    allr = [r for r in allr if inwin(r)]
    seen, uniq = set(), []
    for r in allr:                                   # 同じ行が 2 度返っても 1 度だけ数える
        k = (_key(r), r["timestamp"], r.get("outcome_index"))
        if k not in seen: seen.add(k); uniq.append(r)
    allr = uniq
    tks = collections.Counter(_key(r) for r in tk if inwin(r))
    unmatched_taker = sum(tks.values())
    for r in allr:
        k = _key(r)
        r["role"] = "taker" if tks[k] > 0 else "maker"
        if tks[k] > 0: tks[k] -= 1; unmatched_taker -= 1
    pos = []
    for st in ("CLOSED", "OPEN"):
        pos += [p | {"_st": st} for p in cli.pages("/positions", user=w, status=st, start=s, end=e, limit=500)]
    snap = cli.pages("/positions", user=w, status="OPEN", limit=500) if open_snapshot else None
    reb = []
    for ty in ("MAKER_REBATE", "TAKER_REBATE"):
        reb += [r for r in cli.pages("/activity", user=w, type=ty, start=s - OVERLAP, end=e, limit=500) if inwin(r)]
    mk.ensure([r["token_id"] for r in allr] + [p.get("token_id") for p in pos + (snap or [])])

    drop = collections.Counter()
    M = collections.defaultdict(lambda: collections.defaultdict(float))
    for r in allr:
        lab = mk.get(r["token_id"])
        if lab["mark"] not in KEEP:
            drop[lab["mark"]] += 1; continue                    # ★ 書く前に捨てる
        a = M[lab["c"]]; usd = float(r["size"]) * float(r["price"]); t = int(r["timestamp"])
        a["n"] += 1; a["vol"] += usd
        a["buy" if r["side"] == "BUY" else "sell"] += usd
        if r["role"] == "maker": a["mk_n"] += 1; a["mk_vol"] += usd
        if lab["game"] and lab["st"]:
            ph = "pre" if t < lab["st"] else ("post" if lab["end"] and t > lab["end"] else "in")
            a["ph_" + ph] += usd
        a["_tok"] = r["token_id"]
    for p in pos:
        tok = p.get("token_id"); lab = mk.get(tok)
        if lab["mark"] not in KEEP:
            drop[lab["mark"]] += 1; continue
        rp, fe = float(p.get("realized_pnl") or 0), float(p.get("entry_fees_usdc") or 0)
        prev = pos_prev.get(tok, [0.0, 0.0])
        if abs(rp - prev[0]) > 1e-9 or abs(fe - prev[1]) > 1e-9:
            a = M[lab["c"]]; a["rpnl"] += rp - prev[0]; a["fees"] += fe - prev[1]; a["_tok"] = tok
            pos_prev[tok] = [rp, fe]
        if p["_st"] == "CLOSED":
            M[lab["c"]]["closed"] = 1; M[lab["c"]]["_tok"] = tok
    open_cost = None
    if snap is not None:
        open_cost = 0.0
        for p in snap:
            if mk.get(p.get("token_id"))["mark"] in KEEP:
                open_cost += float(p.get("total_cost_usdc") or p.get("entry_cost_usdc") or 0)
            else:
                drop[mk.get(p.get("token_id"))["mark"]] += 1
    rebs = collections.Counter()
    for r in reb:
        rebs[r["type"]] += float(r.get("usdc_size") or 0)
    return {"markets": M, "rebates": dict(rebs), "dropped": dict(drop), "open_cost": open_cost,
            "rows": len(allr), "unmatched_taker": unmatched_taker}
