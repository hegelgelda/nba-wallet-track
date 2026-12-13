"""銘柄（token）→ 市場の印と分野。Gamma の /markets と /sports から決める。
印：sealed・hold・valid・open・unlinked（要件定義 §3.2）。
- NBA・NCAA の試合で、予定の開始が封印の線以降、または開始が分からない → sealed
- NCAA の市場（試合でも試合でなくても）で上に当たらない → hold（取らない）
- NBA の試合で、予定の開始が valid の線以降 → valid
- タグが無く競技も分からない → unlinked
- ほか → open
sealed・hold・unlinked は保存の前に捨てる。"""
import json, datetime as dt

COMMON = {"1", "100639"}                 # sports・games（どの競技にも付く）
NCAA = ("ncaa", "cbb", "cfb")
CAT_ORDER = ["elections", "politics", "crypto", "finance", "geopolitics", "iran", "tech",
             "pop-culture", "economy", "weather"]


def ts(s):
    if not s: return None
    try:
        return int(dt.datetime.fromisoformat(str(s).replace("Z", "+00:00").replace(" ", "T")).timestamp())
    except ValueError:
        return None


class Markets:
    def __init__(self, cli, seal, valid, cache=None):
        self.cli, self.seal, self.valid = cli, seal, valid
        self.cache = cache or {}           # token → 情報。open・valid だけ（保存する）
        self.tmp = {}                      # sealed・hold・この回だけ
        self.sp = None

    def sports(self):
        if self.sp is None:
            S = self.cli.get("https://gamma-api.polymarket.com", "/sports", {})
            self.sp = [{"sport": s["sport"], "primary": str(s.get("primaryTagId") or ""),
                        "tags": {t for t in str(s.get("tags") or "").split(",") if t and t not in COMMON}} for s in S]
        return self.sp

    def sport_of(self, tags, slugs):
        cands = [s for s in self.sports() if s["primary"] and s["primary"] in tags]
        if not cands:
            cands = [s for s in self.sports() if s["tags"] and s["tags"] <= tags]
        ncaa = any(s["sport"].startswith(NCAA) for s in cands) or any("ncaa" in x or "college" in x for x in slugs)
        if not cands:
            return None, ncaa
        pick = [s for s in cands if s["sport"] in ("ncaab", "cbb")] or [s for s in cands if s["sport"].startswith(NCAA)] or \
               [s for s in cands if s["sport"] == "nba"] or sorted(cands, key=lambda s: (-len(s["tags"] & tags), s["sport"]))
        return pick[0]["sport"], ncaa

    def label(self, m):
        tags = {str(t["id"]) for t in m.get("tags") or []}
        slugs = [t.get("slug") or "" for t in m.get("tags") or []]
        sport, ncaa = self.sport_of(tags, slugs)
        ev = (m.get("events") or [{}])[0]
        game = bool(m.get("sportsMarketType") or m.get("gameStartTime") or "games" in slugs)
        start = (ts(m.get("gameStartTime")) or ts(ev.get("startTime"))) if game else None
        end = ts(ev.get("finishedTimestamp")) if game else None
        if game and (sport == "nba" or ncaa) and (start is None or start >= self.seal): mark = "sealed"
        elif ncaa: mark = "hold"
        elif game and sport == "nba" and start >= self.valid: mark = "valid"
        elif not tags and not sport: mark = "unlinked"
        else: mark = "open"
        if sport: cat = "sports:" + sport
        elif "1" in tags or "sports" in slugs: cat = "sports:?"
        else:
            cat = next((c for c in CAT_ORDER if c in slugs), "other")
            cat = "geopolitics" if cat == "iran" else cat
        return {"mark": mark, "cat": cat, "game": game, "st": start, "end": end,
                "c": m.get("conditionId"), "t": (m.get("question") or "")[:160], "slug": m.get("slug")}

    def ensure(self, tokens):
        need = sorted({t for t in tokens if t and t not in self.cache and t not in self.tmp})
        for i in range(0, len(need), 40):
            chunk = need[i:i + 40]
            ms = self.cli.get("https://gamma-api.polymarket.com", "/markets",
                              [("clob_token_ids", t) for t in chunk] + [("closed", "any"), ("include_tag", "true"), ("limit", "100")])
            for m in ms or []:
                info = self.label(m)
                for t in json.loads(m.get("clobTokenIds") or "[]"):
                    if info["mark"] in ("open", "valid"):
                        self.cache[t] = info
                    else:
                        self.tmp[t] = {"mark": info["mark"]}   # sealed・hold はこの回のメモリだけ。保存しない（銘柄の番号も残さない）

    def get(self, token):
        return self.cache.get(token) or self.tmp.get(token) or {"mark": "unlinked"}
