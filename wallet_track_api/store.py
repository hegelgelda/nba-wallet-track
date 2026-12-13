"""置き場の読み書き。state/（続きの情報）・site/（サイト用 JSON）・ledger/（台帳）。"""
import gzip, json, os, pathlib

ROOT = pathlib.Path(os.environ.get("WT_ROOT", pathlib.Path(__file__).resolve().parents[1]))


def path(*a):
    return ROOT.joinpath(*a)


def read(rel, default=None):
    p = path(rel)
    if not p.exists(): return default
    b = p.read_bytes()
    return json.loads(gzip.decompress(b) if rel.endswith(".gz") else b)


def write(rel, obj):
    p = path(rel); p.parent.mkdir(parents=True, exist_ok=True)
    b = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
    p.write_bytes(gzip.compress(b, mtime=0) if rel.endswith(".gz") else b)


def append_lines(rel, rows):
    p = path(rel); p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        for r in rows: f.write(json.dumps(r, ensure_ascii=False) + "\n")


def read_lines(rel):
    p = path(rel)
    if not p.exists(): return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
