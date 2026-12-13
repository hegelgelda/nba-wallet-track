"""銘柄（token）→ 市場の印と分野。段 1 の wt_markets.py（2026-12-13）の label と同じ決まり。
dRPC・pyarrow は使わない（この追跡では鍵も外の部品も要らない）。

印（group）：
- sealed：NBA・NCAAB（ncaab・cbb・ncaa_other）で、開始（gameStartTime、無ければ eventStartTime）が
  2026-11-27 12:00 UTC 以降。試合でない市場も開始の時刻で寄せる。開始の無い試合も sealed（慎重な側）
- hold：NCAAB で sealed でない物（試合でなくても）。取らない
- valid：NBA で開始が 2026-11-11 00:00 以降・封印の前
- unlinked：市場に結べない、またはタグの無い V2 の市場で競技が分からない
- open：ほか。大学女子バスケ（cwbb）は線の外（12-13 の決定）
分野：スポーツは競技のまとめ（basketball など）、スポーツ外は elections → politics → crypto → finance →
geopolitics（iran を含む）→ tech → pop-culture → economy → weather、どれにも当たらなければ other。
★ sealed・hold・unlinked は保存しない（銘柄の番号も残さない）。この回のメモリだけで扱う。"""
import json, datetime as dt

SEAL_DEFAULT = int(dt.datetime(2026, 11, 27, 12, tzinfo=dt.timezone.utc).timestamp())
GAME_TAG = "100639"
NCAAB_TAGS = {"100149", "101178", "101954", "102114"}
CWBB_TAGS = {"102780"}
HOLD_SPORTS = {"ncaab", "cbb", "ncaa_other"}
SEAL_SPORTS = {"nba", "ncaab", "cbb", "ncaa_other"}
FAMILY = {"28": "basketball", "100350": "soccer", "864": "tennis", "64": "esports", "517": "cricket",
          "100088": "hockey", "102193": "rugby", "102883": "volleyball", "103767": "table_tennis",
          "102897": "handball", "434": "motorsport", "678": "baseball"}
BY_SPORT = {"nba": "basketball", "ncaab": "basketball", "cbb": "basketball", "cwbb": "basketball", "wnba": "basketball",
            "ncaa_other": "basketball", "nfl": "american_football", "cfb": "american_football", "mlb": "baseball",
            "nhl": "hockey", "ufc": "mma"}
CATS = ["elections", "politics", "crypto", "finance", "geopolitics", "tech", "pop-culture", "economy", "weather"]
CAT_ALIAS = {"iran": "geopolitics"}
KEEP = ("open", "valid")


def _jl(x):
    if isinstance(x, str):
        try: return json.loads(x)
        except Exception: return []
    return x or []


def ts(s):
    if not s: return None
    s = str(s).replace("Z", "+00:00").replace(" ", "T")
    try:
        d = dt.datetime.fromisoformat(s)
        return int((d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)).timestamp())
    except Exception:
        return None


class Markets:
    def __init__(self, cli, seal, valid, cache=None):
        self.cli, self.seal, self.valid = cli, seal, valid
        self.cache = cache or {}           # token → 情報。open・valid だけ（保存する）
        self.tmp = {}                      # sealed・hold・unlinked。この回だけ
        self.sp = None
        self.gamma_split = 0               # Gamma で割って引き直した回数

    # ---- /sports ----
    def load_sports(self):
        if self.sp is not None: return
        res = self.cli.get("https://gamma-api.polymarket.com", "/sports", {})
        self.sp = res
        freq = {}
        for x in res:
            for t in str(x.get("tags", "")).split(","):
                if t: freq[t] = freq.get(t, 0) + 1
        self.spec = {}
        for x in res:
            tg = [t for t in str(x.get("tags", "")).split(",") if t and t not in ("1", GAME_TAG)]
            if tg: self.spec.setdefault(min(tg, key=lambda t: (freq[t], t)), set()).add(x["sport"])
        self.sport_names = {x["sport"] for x in res}
        self.sport_tags = {t for x in res for t in str(x.get("tags", "")).split(",") if t} | {"1"}
        self.fam_of_sport = {}
        for x in res:
            tg = str(x.get("tags", "")).split(",")
            self.fam_of_sport[x["sport"]] = BY_SPORT.get(x["sport"]) or next((FAMILY[t] for t in tg if t in FAMILY), None) or x["sport"]

    # ---- 市場の行 ----
    @staticmethod
    def _from_gamma(m):
        tags = [[str(t.get("id")), t.get("slug")] for t in _jl(m.get("tags")) if isinstance(t, dict)]
        ev = (m.get("events") or [{}])[0] or {}
        return {"src": "ctf", "c": (m.get("conditionId") or "").lower(), "slug": m.get("slug"), "t": (m.get("question") or "")[:160],
                "tags": tags, "smt": m.get("sportsMarketType"), "gst": ts(m.get("gameStartTime")) or ts(m.get("eventStartTime")),
                "end": ts(ev.get("finishedTimestamp")), "v2_sport": None}

    def _from_lookup(self, r):
        slug = r.get("market_slug") or ""
        p = slug.split("-")
        sp = p[1] if len(p) > 1 and p[0] == "polyv2" and p[1] in self.sport_names else None
        gst = ts("-".join(p[-3:]) + "T00:00:00Z") if len(p) >= 4 else None
        return {"src": "v2lookup", "c": str(r.get("condition_id") or "").lower(), "slug": slug, "t": slug[:160], "tags": [],
                "smt": None, "gst": gst, "end": None, "v2_sport": sp or "sports_unknown"}

    def sport_of(self, mk):
        if mk["src"] == "v2lookup": return mk["v2_sport"]
        ids = {t[0] for t in mk["tags"]}
        if not (ids & self.sport_tags): return None
        if ids & NCAAB_TAGS: return "ncaab"
        if ids & CWBB_TAGS: return "cwbb"
        if "100396" in ids and "28" in ids: return "ncaab"
        hit = set()
        for t in ids: hit |= self.spec.get(t, set())
        if "cbb" in hit and "ncaab" in hit: hit = (hit - {"cbb", "ncaab"}) | {"ncaab"}
        if len(hit) == 1: return next(iter(hit))
        if hit: return "+".join(sorted(hit))
        fam = next((t for t in ids if t in FAMILY), None)
        if fam: return "fam:" + fam
        if "100396" in ids: return "ncaa_other"
        return "sports_unknown"

    def label(self, mk):
        if mk["src"] == "v2lookup" and mk["v2_sport"] == "sports_unknown":
            return {"mark": "unlinked"}
        sp = self.sport_of(mk)
        ids = {t[0] for t in mk["tags"]}
        game = (GAME_TAG in ids) or bool(mk["smt"]) or (mk["src"] == "v2lookup" and mk["gst"] is not None)
        g = mk["gst"]
        if sp is None:
            slugs = {CAT_ALIAS.get(s, s) for _, s in mk["tags"]}
            mark, cat = "open", next((c for c in CATS if c in slugs), "other")
        else:
            base = sp.split("+")[0]
            fam = FAMILY[sp[4:]] if sp.startswith("fam:") else self.fam_of_sport.get(base, BY_SPORT.get(base, base))
            cat = "sports:" + fam
            parts = set(sp.split("+"))
            if parts & SEAL_SPORTS and ((g is not None and g >= self.seal) or (g is None and game)): mark = "sealed"
            elif parts & HOLD_SPORTS: mark = "hold"
            elif "nba" in parts and g is not None and g >= self.valid: mark = "valid"
            else: mark = "open"
        if mark not in KEEP:
            return {"mark": mark}
        return {"mark": mark, "cat": cat, "sp": sp, "game": game, "st": g, "end": mk["end"] if game else None,
                "c": mk["c"], "t": mk["t"], "slug": mk["slug"]}

    def _put(self, token, info):
        (self.cache if info["mark"] in KEEP else self.tmp)[token] = info

    def ensure(self, tokens):
        self.load_sports()
        need = sorted({t for t in tokens if t and t not in self.cache and t not in self.tmp})
        found = set()
        for i in range(0, len(need), 40):
            for m in self._gamma(need[i:i + 40]):
                info = self.label(self._from_gamma(m))
                for t in set(map(str, _jl(m.get("clobTokenIds")))) | set(map(str, _jl(m.get("positionIds")))):   # V2 は clobTokenIds が positionId
                    self._put(t, info); found.add(t)
        rest = [t for t in need if t not in found]
        for i in range(0, len(rest), 50):                     # Gamma に無い V2 の銘柄だけ、Data API の v2/tokens で引く
            b = self.cli.get("https://data-api.polymarket.com/v2", "/tokens", {"token_id": ",".join(rest[i:i + 50])})
            for r in (b or {}).get("data", []) if isinstance(b, dict) else []:
                self._put(str(r.get("token_id")), self.label(self._from_lookup(r)))

    def _gamma(self, chunk):
        """Gamma が同じ組で 500 を返し続けることがある（2026-12-13 の初回）。半分に割って引き直し、
        1 件でも通らない銘柄は v2/tokens に回す（捨てない）"""
        try:
            return self.cli.get("https://gamma-api.polymarket.com", "/markets",
                                [("clob_token_ids", t) for t in chunk] + [("closed", "any"), ("include_tag", "true"), ("limit", "100")],
                                tries=4) or []
        except RuntimeError as e:
            if "gave up" not in str(e): raise
            self.gamma_split += 1
            if len(chunk) == 1: return []
            h = len(chunk) // 2
            return self._gamma(chunk[:h]) + self._gamma(chunk[h:])

    def get(self, token):
        return self.cache.get(token) or self.tmp.get(token) or {"mark": "unlinked"}
