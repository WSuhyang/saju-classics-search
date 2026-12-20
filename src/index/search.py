"""사주 고전 색인 검색 CLI (규칙은 query.py — 사이트 서버와 공유).

  .venv/Scripts/python.exe src/index/search.py "양인 겁재" -k 10
  .venv/Scripts/python.exe src/index/search.py "羊刃駕殺" --book 삼명통회
  .venv/Scripts/python.exe src/index/search.py "용신" --field saju --json
  .venv/Scripts/python.exe src/index/search.py --explain "양인"          # 질의 확장(용어·동의어·간번체) 결과만 보기
  .venv/Scripts/python.exe src/index/search.py "七杀" --era 명             # 간체 질의·시대 필터
"""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

PROJ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJ / "src/index"))
from query import IDX, build_match, expand, load_terms  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query", nargs="?")
    ap.add_argument("-k", type=int, default=10)
    ap.add_argument("--book", default="", help="책 이름(한글·한자·slug) 부분 일치")
    ap.add_argument("--field", default="", help="분야 코드(saju / zimei-doushu / liuyao)")
    ap.add_argument("--era", default="", help="시대 부분 일치(송·명·청·당·한·민국…)")
    ap.add_argument("--topic", default="", help="주제 id (예: geugok, sinsal, yongsin — 목록은 index/topics.json)")
    ap.add_argument("--list-topics", action="store_true", help="주제 목록 보기")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--full", action="store_true", help="번역 전문 출력")
    ap.add_argument("--explain", action="store_true", help="질의 확장만 보기")
    ap.add_argument("--raw-hanja", action="store_true", help="확장 없이 입력 그대로만 검색")
    a = ap.parse_args()
    if not a.query:
        ap.error("질의를 주세요")
    if a.list_topics:
        for t in json.loads((IDX / "topics.json").read_text(encoding="utf-8")):
            print(f"{t['id']:14s} {t['label']:14s} {'[' + t['field'] + ']' if t['field'] else ''}  예: {' '.join(t['han'][:5])}")
        return
    terms = {} if a.raw_hanja else load_terms()
    match, words = build_match(a.query, terms, raw=a.raw_hanja)
    if a.topic:
        match += f' AND terms:"T{a.topic}"'
    if a.explain:
        for w in words:
            print(w, "→", expand(w, terms))
        print("MATCH:", match)
        return
    con = sqlite3.connect(IDX / "segments.sqlite")
    con.row_factory = sqlite3.Row
    where = ["fts MATCH ?"]
    params = [match]
    if a.book:
        where.append("(s.book_ko LIKE ? OR s.book_hanja LIKE ? OR s.book LIKE ?)")
        params += [f"%{a.book}%", f"%{a.book}%", f"%{a.book}%"]
    if a.field:
        where.append("s.field = ?"); params.append(a.field)
    if a.era:
        where.append("s.era LIKE ?"); params.append(f"%{a.era}%")
    sql = f"""SELECT s.*, bm25(fts, 1.0, 0.6, 2.0, 0.3) AS score,
                     CASE WHEN s.status='done' THEN 0 ELSE 1 END AS st
              FROM fts JOIN segments s ON s.id = fts.rowid
              WHERE {' AND '.join(where)}
              ORDER BY st, score LIMIT ?"""
    params.append(a.k)
    rows = con.execute(sql, params).fetchall()
    if a.json:
        print(json.dumps([dict(r) for r in rows], ensure_ascii=False, indent=1))
        return
    print(f"질의: {a.query!r} → {len(rows)}건 (MATCH {match})\n")
    for r in rows:
        flag = "" if r["status"] == "done" else f" ⚠{r['status']}"
        print(f"[{r['id']}] {r['book_ko']}({r['book_hanja']}) · {r['era'] or ''} · {r['section']} · 청크{r['chunk']}/{r['seg']}{flag}  score={r['score']:.2f}")
        print(f"    원문: {r['src'][:160]}")
        if r["note"]:
            print(f"    주석: {r['note'][:120]}")
        print(f"    번역: {r['trans'] if a.full else r['trans'][:200]}{'…' if not a.full and len(r['trans']) > 200 else ''}")
    con.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
