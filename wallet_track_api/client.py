"""Polymarket の公開 API の呼び出し。毎秒 1 回まで・取り直し・cursor・台帳・名前の欄を捨てる。
★ 表示に出すのは数と状態の番号だけ（Actions のログは公開）。"""
import json, time, urllib.request, urllib.error, urllib.parse

DATA = "https://data-api.polymarket.com/v2"
GAMMA = "https://gamma-api.polymarket.com"
DROP = {"name", "pseudonym", "bio", "profile_image", "profile_image_optimized", "user_name",
        "x_username", "profileImage", "icon", "image", "verified"}


class Budget(Exception):
    """呼び出しの上限の手前で止まる"""


class Client:
    def __init__(self, cap, used_before, gap=1.0, tries=8):
        self.cap, self.used_before, self.gap, self.tries = cap, used_before, gap, tries
        self.last, self.calls, self.ledger, self.gave_up = 0.0, 0, [], 0

    def left(self):
        return self.cap - self.used_before - self.calls

    def _log(self, path, params, st, rows, k):
        p = {}
        for key, v in (params.items() if isinstance(params, dict) else params):
            if key == "cursor": continue
            if key == "clob_token_ids": p["n_tokens"] = p.get("n_tokens", 0) + 1; continue
            p[key] = (v[:8] if key == "user" else v)            # アドレスは頭だけ
        self.ledger.append({"t": int(self.last), "ep": path, "p": p, "st": st, "rows": rows, "try": k})

    def get(self, base, path, params, tries=None):
        url = f"{base}{path}?{urllib.parse.urlencode(params, doseq=True)}"
        for k in range(tries or self.tries):
            if self.left() <= 0:
                raise Budget("calls")
            w = self.gap - (time.time() - self.last)
            if w > 0: time.sleep(w)
            self.last = time.time(); self.calls += 1
            st, body, ra = None, None, None
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "wallet-track"}), timeout=60) as r:
                    st, body = r.status, json.loads(r.read() or b"null")
            except urllib.error.HTTPError as e:
                st, ra = e.code, e.headers.get("Retry-After")
            except Exception:
                st = -1
            rows = len(body["data"]) if isinstance(body, dict) and isinstance(body.get("data"), list) else \
                (len(body) if isinstance(body, list) else None)
            self._log(path, params, st, rows, k)
            if st == 200:
                return body
            if st in (429, -1) or (st or 0) >= 500:
                time.sleep(float(ra) if ra and ra.isdigit() else min(60, 2 ** k))   # 1・2・4・8・16・32・60 秒（計 約 2 分。503 は 30 秒ほど続くことがある）
                continue
            raise RuntimeError(f"{path} HTTP {st}")              # 4xx は「済み」にしない
        self.gave_up += 1
        raise RuntimeError(f"{path} gave up")

    @staticmethod
    def strip(r):
        return {k: v for k, v in r.items() if k not in DROP} if isinstance(r, dict) else r

    def pages(self, path, max_rows=None, **params):
        out, cur = [], None
        while True:
            p = dict(params)
            if cur: p["cursor"] = cur                             # 条件は毎ページ送り直す
            b = self.get(DATA, path, p)
            data = b["data"] if isinstance(b, dict) else b
            out += [self.strip(r) for r in (data if isinstance(data, list) else [data])]
            pg = b.get("pagination") or {} if isinstance(b, dict) else {}
            if not pg.get("has_more") or (max_rows and len(out) >= max_rows):
                return out[:max_rows] if max_rows else out
            cur = pg["next_cursor"]

    def one(self, path, **params):
        b = self.get(DATA, path, params)
        d = b.get("data") if isinstance(b, dict) and "data" in b else b
        return self.strip(d)
