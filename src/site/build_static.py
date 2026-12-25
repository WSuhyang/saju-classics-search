"""정적 사이트 빌드 — GitHub Pages 등 호스트 없이 되는 검색 사이트(dist/).

색인(SQLite)에서 다음을 뽑는다.
  meta.json, books.json, sections/<book>.json, terms.json(용어 사전), syn.json(동의어)
  segs/<book>-<i>.json   구절 저장(책별·4,000구절 분할, id 오름차순) — [id, chunk, seg, status, src, trans, note]
  idx/<k>.json           역색인 샤드 32개: token → id 목록(오름차순)
                          token = 한자 유니그램·바이그램(src_norm) + 한글 어절(trans·terms·note, 길이≥2)
검색은 브라우저(app.js)에서: 질의 확장(용어·동의어·간번체는 빌드 시 미리 정규화된 토큰 기준) → 샤드 fetch → 교집합 → 책 파일 fetch → 표시.
실행: .venv/Scripts/python.exe src/site/build_static.py [--out dist]
"""
import argparse
import hashlib
import json
import re
import shutil
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

PROJ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJ / "src/index"))
from query import IDX, norm, spaced, TERM, SYNONYMS, HAN_ANY  # noqa: E402

HERE = Path(__file__).resolve().parent
CFG = json.loads((HERE / "site_config.json").read_text(encoding="utf-8"))
SHARDS = 32
SEGS_PER_FILE = 1000
KO = re.compile(r"[\uac00-\ud7af]{2,}")


def shard_of(token: str) -> int:
    """FNV-1a 32비트 — app.js가 같은 함수로 샤드를 찾는다."""
    h = 0x811C9DC5
    for b in token.encode("utf-8"):
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h % SHARDS


def ko_tokens(run: str):
    """한글 연속열 자체 + 길이 2~4 접두(조사·어미가 붙은 형태: '겁재와' → 겁재, 겁재와)."""
    yield run
    for L in (2, 3, 4):
        if len(run) > L:
            yield run[:L]


def export_normalizers(out: Path):
    """브라우저용 정규화 표: 간체→번체(한 글자 단위, opencc) + 이체자 통일(translate_pipeline.VARIANTS + query.VARIANTS2)."""
    import translate_pipeline as tp
    from query import _S2T
    s2t = {}
    for cp in list(range(0x3400, 0xA000)) + list(range(0xF900, 0xFB00)):
        ch = chr(cp)
        try:
            t = _S2T(ch) if _S2T else ch
        except Exception:
            t = ch
        if len(t) == 1 and t != ch:
            s2t[ch] = t
    var = dict(tp.VARIANTS)
    import query as q
    var.update(q.VARIANTS2_TABLE)
    (out / "norm.json").write_text(json.dumps({"s2t": s2t, "variants": var}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(PROJ / "dist"))
    a = ap.parse_args()
    out = Path(a.out)
    if out.exists():
        shutil.rmtree(out)
    for d in ("segs", "idx", "sections"):
        (out / d).mkdir(parents=True)
    con = sqlite3.connect(IDX / "segments.sqlite")
    con.row_factory = sqlite3.Row
    meta = {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM meta")}
    topics = json.loads((IDX / "topics.json").read_text(encoding="utf-8")) if (IDX / "topics.json").exists() else []
    meta.update(title=CFG["title"], subtitle=CFG["subtitle"], report_email=CFG.get("report_email", ""),
                eras=sorted({r[0] for r in con.execute("SELECT DISTINCT era FROM books") if r[0]}),
                topics=[{"id": t["id"], "label": t["label"], "field": t["field"]} for t in topics],
                repo="WSuhyang/saju-classics-search",
                static=True, shards=SHARDS, segs_per_file=SEGS_PER_FILE)
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    books = defaultdict(list)
    import book_info
    for r in con.execute("SELECT * FROM books ORDER BY field, era, book_ko"):
        d = dict(r); info = book_info.get(r["slug"])
        d.update(importance=info["importance"], focus=info["focus"], desc=info["desc"])
        books[r["field_ko"]].append(d)
    (out / "books.json").write_text(json.dumps(books, ensure_ascii=False), encoding="utf-8")
    titles = json.loads((IDX / "section_titles.json").read_text(encoding="utf-8")) if (IDX / "section_titles.json").exists() else {}
    authors_ko = json.loads((IDX / "authors_ko.json").read_text(encoding="utf-8")) if (IDX / "authors_ko.json").exists() else {}
    for v in books.values():
        for b in v:
            if b.get("author") in authors_ko:
                b["author_ko"] = authors_ko[b["author"]]
    (out / "books.json").write_text(json.dumps(books, ensure_ascii=False), encoding="utf-8")
    (out / "titles.json").write_text(json.dumps(titles, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    meta["titles_translated"] = len(titles)
    shutil.copy(IDX / "terms.json", out / "terms.json")
    export_normalizers(out)
    syn = sorted({w for g in SYNONYMS for w in g})
    syn_groups = [[norm(w) for w in g] for g in SYNONYMS]
    (out / "syn.json").write_text(json.dumps({"groups": syn_groups}, ensure_ascii=False), encoding="utf-8")
    # 절 목록
    for slug in {r["slug"] for r in con.execute("SELECT slug FROM books")}:
        rows = con.execute("SELECT chunk, MIN(section) AS section, COUNT(*) AS n FROM segments WHERE book=? GROUP BY chunk ORDER BY chunk", (slug,)).fetchall()
        (out / "sections" / f"{slug}.json").write_text(json.dumps([dict(r, title=titles.get(r["section"], r["section"])) for r in rows], ensure_ascii=False), encoding="utf-8")
    # 구절 저장 + 역색인
    post = defaultdict(list)
    ranges = []          # (lo, hi, file)
    buf, lo = [], None
    cur_book, part = None, 0

    def flush():
        nonlocal buf, lo, cur_book, part
        if not buf:
            return
        fn = f"segs/{cur_book}-{part}.json"
        (out / fn).write_text(json.dumps(buf, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        ranges.append([lo, buf[-1][0], fn, cur_book])
        buf = []

    rows = con.execute("""SELECT s.id, s.book, s.chunk, s.seg, s.status, s.src, s.src_norm, s.trans, s.note, s.terms, s.topics
                          FROM segments s ORDER BY s.id""")
    n = 0
    for r in rows:
        if r["book"] != cur_book:
            flush(); cur_book = r["book"]; part = 0
        if len(buf) >= SEGS_PER_FILE:
            flush(); part += 1
        if lo is None or not buf:
            lo = r["id"]
        buf.append([r["id"], r["chunk"], r["seg"], r["status"], r["src"], r["trans"], r["note"] or "", [t for t in (r["topics"] or "").split(",") if t]])
        i = r["id"]
        h = r["src_norm"] or ""
        toks = set()
        for t in (r["topics"] or "").split(","):
            if t:
                toks.add("T" + t)
        for ch in h:
            toks.add(ch)
        for k in range(len(h) - 1):
            toks.add(h[k:k + 2])
        text = r["trans"] or ""
        if r["note"]:
            text += " " + r["note"]
        if r["terms"]:
            text += " " + r["terms"]
        toks.update(KO.findall(text))
        for run in KO.findall(text):
            toks.update(t for t in ko_tokens(run) if len(t) >= 2)
        for t in toks:
            post[t].append(i)
        n += 1
    flush()
    (out / "segs" / "manifest.json").write_text(json.dumps({"ranges": ranges, "n": n}, ensure_ascii=False), encoding="utf-8")
    shards = [dict() for _ in range(SHARDS)]
    for t, ids in post.items():
        ids.sort()
        shards[shard_of(t)][t] = [ids[0]] + [ids[i] - ids[i - 1] for i in range(1, len(ids))]   # 델타 부호화(전송량 절반)
    for k, sh in enumerate(shards):
        (out / "idx" / f"{k}.json").write_text(json.dumps(sh, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    # 정적 에셋
    for f in ("index.html", "app.js", "style.css"):
        if (HERE / "static" / f).exists():
            shutil.copy(HERE / "static" / f, out / f)
    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    print(f"[OK] 구절 {n:,} · 토큰 {len(post):,} · 파일 {sum(1 for _ in out.rglob('*') if _.is_file())}개 · {size/1e6:.1f}MB → {out}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
