"""RAG 검색용 창(window) 빌드 — 절(청크) 안의 구절을 ~1,200토큰 창으로 묶는다.

창 = {id, book, book_ko, book_hanja, era, section, chunk, seg_from, seg_to, topics, terms, src(원문 이어붙임), trans(번역 이어붙임), pairs}
LLM에 넘길 때 pairs([[원문, 번역], …])를 그대로 인용 가능한 형태로 쓴다. 검색은 구절 단위(segments)로 하고, 상위 구절이 속한 창을 함께 넘긴다.
실행: .venv/Scripts/python.exe src/index/build_rag.py  → index/rag_windows.jsonl + index/rag_windows.sqlite(창 단위 FTS)
"""
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

PROJ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJ / "src/index"))
from query import IDX, norm, spaced  # noqa: E402

MAX_TOKENS = 1200


def est_tokens(src: str, trans: str) -> int:
    return len(norm(src)) + int(len(trans) * 0.7)


def main():
    con = sqlite3.connect(IDX / "segments.sqlite")
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT * FROM segments ORDER BY book, chunk, seg").fetchall()
    books = {r["slug"]: dict(r) for r in con.execute("SELECT * FROM books")}
    windows = []
    cur = None
    for r in rows:
        seg = dict(r)
        if cur is None or cur["chunk"] != seg["chunk"] or cur["book"] != seg["book"] or cur["tokens"] + est_tokens(seg["src"], seg["trans"]) > MAX_TOKENS:
            if cur:
                windows.append(cur)
            cur = dict(book=seg["book"], book_ko=seg["book_ko"], book_hanja=seg["book_hanja"], era=seg["era"], section=seg["section"],
                       chunk=seg["chunk"], seg_from=seg["seg"], seg_to=seg["seg"], topics=set(), terms=seg["terms"], pairs=[], tokens=0)
        cur["seg_to"] = seg["seg"]
        cur["topics"].update(t for t in (seg["topics"] or "").split(",") if t)
        cur["pairs"].append([seg["src"], seg["trans"]] + ([seg["note"]] if seg["note"] else []))
        cur["tokens"] += est_tokens(seg["src"], seg["trans"])
    if cur:
        windows.append(cur)
    for i, w in enumerate(windows, 1):
        w["id"] = i
        w["topics"] = sorted(w["topics"])
        w["src"] = "\n".join(p[0] for p in w["pairs"])
        w["trans"] = "\n".join(p[1] for p in w["pairs"])
        w["n_pairs"] = len(w["pairs"])
        w["author"] = books.get(w["book"], {}).get("author", "")
        w["year"] = books.get(w["book"], {}).get("year", "")
    with (IDX / "rag_windows.jsonl").open("w", encoding="utf-8") as f:
        for w in windows:
            f.write(json.dumps(w, ensure_ascii=False) + "\n")
    db = IDX / "rag_windows.sqlite"
    if db.exists():
        db.unlink()
    c2 = sqlite3.connect(db)
    c2.executescript("""CREATE TABLE windows(id INTEGER PRIMARY KEY, book, book_ko, book_hanja, era, year, author, section, chunk, seg_from, seg_to, topics, terms, n_pairs, tokens);
                        CREATE VIRTUAL TABLE fts USING fts5(src_tokens, trans, terms, content='', tokenize='unicode61 remove_diacritics 2');""")
    c2.executemany("INSERT INTO windows VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   [(w["id"], w["book"], w["book_ko"], w["book_hanja"], w["era"], w["year"], w["author"], w["section"], w["chunk"], w["seg_from"], w["seg_to"],
                     ",".join(w["topics"]), w["terms"], w["n_pairs"], w["tokens"]) for w in windows])
    c2.executemany("INSERT INTO fts(rowid, src_tokens, trans, terms) VALUES (?,?,?,?)",
                   [(w["id"], spaced(norm(w["src"])), w["trans"], " ".join("T" + t for t in w["topics"]) + " " + w["terms"]) for w in windows])
    c2.commit(); c2.close()
    toks = sum(w["tokens"] for w in windows)
    print(f"[OK] 창 {len(windows):,}개 · 평균 {toks/len(windows):.0f}토큰 · 최대 {max(w['tokens'] for w in windows)} · 총 {toks:,}토큰 → {IDX/'rag_windows.jsonl'}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
