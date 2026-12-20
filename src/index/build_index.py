"""사주 고전 RAG 색인 — 번역 구절 단위 색인(SQLite FTS5) + JSONL + 책 메타(시대·저자).

단위: 번역 청크의 구절(segments: src 원문 / trans 번역 / note 주석) + 책·권(절) 정보.
정규화(색인·질의 공통, `query.norm`):
  1) 한자만 남기고 고서 이체자(㐫=凶 등) → 표준 글자(translate_pipeline.norm_han)
  2) 간체 → 번체(opencc s2t, 프로젝트 .venv)  — 코퍼스가 번체·간체·명간본 속자가 섞여 있음
  3) 색인 열은 글자마다 공백 분리(unicode61 토크나이저 → 구절 검색 = 인접 글자 구간 검색)
질의 확장: 한글 어절 ↔ 한자 용어 사전(번역 산출물 '핵심 용어' + 시드), 동의어 묶음(羊刃=陽刃=擎羊 등).
실행: .venv/Scripts/python.exe src/index/build_index.py   (opencc 없으면 2)만 생략되고 경고)
"""
import datetime
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

PROJ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJ / "src/translate"))
sys.path.insert(0, str(PROJ / "src/index"))
import translate_pipeline as tp  # noqa: E402
from query import norm, spaced, TERM, SEED_TERMS, SYNONYMS, IDX  # noqa: E402
import topics as TP  # noqa: E402

COMPILED = TP.compile_topics(norm)

ROOT = tp.OUT
IDX = PROJ / "index"
HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")

# 책 메타(시대·연대·저자) — 성립 시점 기준, 판본은 BOOKS의 edition 참고
BOOK_META = {
    "ditiansui-jiyao": ("청", "17세기", "陳素庵 輯"), "ditiansui-wonmun-wonju": ("명", "14세기(題 劉基)", "劉基 原注"),
    "ditiansui-chanwei": ("청", "19세기", "任鐵樵 增注"), "ziping-zhenquan-wonmun": ("청", "18세기", "沈孝瞻"),
    "qiongtong-baojian": ("명·청", "17세기", "편자 미상"), "lixuzhong-mingshu": ("당", "9세기", "李虛中 (宋 편)"),
    "luoluzi-sanming-xiaoxifu": ("송", "10~11세기", "珞琭子 賦 · 注"), "yuzhao-dingzhenjing": ("송", "題 晉", "題 郭璞"),
    "mingli-yueyan": ("청", "17세기", "陳素庵"), "yuanhai-ziping": ("명", "16세기", "明刊본"),
    "yuanhai-ziping-buchong": ("명", "16세기", "淵海子平 格局(보충)"), "ziping-zhenquan": ("청·민국", "18세기 / 20세기 평주", "沈孝瞻 / 徐樂吾 評注"),
    "shenfeng-tongkao": ("명", "16~17세기", "張楠"), "wuxing-jingji": ("송", "1190년대", "廖中"),
    "sanming-tonghui": ("명", "1578", "萬民英"), "zengshan-buyi": ("청", "17세기", "野鶴老人"),
    "huozhulin": ("송", "題 宋", "題 麻衣道者"), "jiaoshi-yilin": ("한", "기원전 1세기", "焦延壽"),
    "busuan-zhengzong": ("청", "17세기", "王洪緒"), "ziwei-doushu-quanshu": ("명", "16세기", "羅洪先 刊"),
    "sanche-ilan": ("남송", "13세기", "方謙 編"), "xingping-zonghui": ("명", "萬曆 간본", "편자 미상"),
    "lantai-miaoxuan": ("명", "16세기", "西窗老人"), "sanming-zhimi-fu": ("송", "13세기", "岳珂"),
    "yuzhao-shenying-zhenjing": ("송", "題 晉", "題 郭璞"), "ziwei-doushu-quanji": ("명", "萬曆 續道藏", "편자 미상"),
    "eungcheon-geo": ("송", "13세기", "郭去非 撰註"),
}


def book_meta(folder_ko: str, field_ko: str):
    for field, slug, ko, fld, hanja, edition in tp.BOOKS:
        if ko == folder_ko and fld == field_ko:
            era, year, author = BOOK_META.get(slug, ("", "", ""))
            return dict(slug=slug, field=field, field_ko=fld, book_ko=ko, book_hanja=hanja, edition=edition, era=era, year=year, author=author)
    return dict(slug=folder_ko, field=field_ko, field_ko=field_ko, book_ko=folder_ko, book_hanja=folder_ko, edition="", era="", year="", author="")


def load_segments():
    rows = []
    files = {}
    for prog in sorted(ROOT.rglob("PROGRESS.json")):
        st = json.loads(prog.read_text(encoding="utf-8"))
        meta = book_meta(prog.parent.name, prog.parent.parent.name)
        for c in st["chunks"]:
            files[(meta["slug"], c["n"])] = c.get("file")
            cj = prog.parent / "chunks" / f"{c['n']:04d}.json"
            if c.get("status", "").startswith("제외") or not cj.exists():
                continue
            D = json.loads(cj.read_text(encoding="utf-8"))
            for s in D.get("segments", []):
                src = s.get("src", "").strip(); trans = s.get("trans", "").strip()
                if not HAN.search(src) or not trans:
                    continue
                rows.append(dict(
                    id=len(rows), field=meta["field"], field_ko=meta["field_ko"], book=meta["slug"], book_ko=meta["book_ko"],
                    book_hanja=meta["book_hanja"], era=meta["era"], edition=meta["edition"], section=c["section"], chunk=c["n"], seg=s["n"],
                    status=c.get("status"), src=src, src_norm=norm(src), trans=trans, note=s.get("note", ""),
                    terms=D.get("terms", ""), commentary=D.get("commentary", ""), file=files.get((meta["slug"], c["n"])),
                ))
                rows[-1]["topics"] = ",".join(TP.tag(rows[-1]["src_norm"], trans, D.get("terms", ""), COMPILED, meta["field"]))
    return rows


def build_terms(rows):
    terms = defaultdict(Counter)
    for h, k in SEED_TERMS.items():
        terms[norm(h)][k] += 1000
    for r in rows:
        for text in (r["terms"], r["trans"], r["commentary"]):
            for h, k in TERM.findall(text):
                terms[norm(h)][k] += 1
    return {h: [k for k, _ in c.most_common(3)] for h, c in terms.items()}


def build():
    IDX.mkdir(exist_ok=True)
    rows = load_segments()
    terms = build_terms(rows)
    (IDX / "terms.json").write_text(json.dumps(terms, ensure_ascii=False, indent=0), encoding="utf-8")
    (IDX / "topics.json").write_text(json.dumps(COMPILED, ensure_ascii=False), encoding="utf-8")
    tagged = sum(1 for r in rows if r["topics"])
    print(f"주제 태그: {tagged:,}/{len(rows):,} 구절")
    with (IDX / "segments.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    db = IDX / "segments.sqlite"
    if db.exists():
        db.unlink()
    con = sqlite3.connect(db)
    con.execute("PRAGMA journal_mode=OFF")
    con.executescript("""
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE books(slug TEXT PRIMARY KEY, field TEXT, field_ko TEXT, book_ko TEXT, book_hanja TEXT, era TEXT, year TEXT, author TEXT, edition TEXT, segments INTEGER, chunks INTEGER);
        CREATE TABLE segments(
          id INTEGER PRIMARY KEY, field TEXT, field_ko TEXT, book TEXT, book_ko TEXT, book_hanja TEXT, era TEXT, edition TEXT,
          section TEXT, chunk INTEGER, seg INTEGER, status TEXT, src TEXT, src_norm TEXT, trans TEXT, note TEXT, terms TEXT, file TEXT, topics TEXT);
        CREATE VIRTUAL TABLE fts USING fts5(
          src_tokens, trans, terms, note, content='', tokenize='unicode61 remove_diacritics 2');
    """)

    def doc(r):
        return (spaced(r["src_norm"]), r["trans"], r["terms"] + " " + TERM.sub(lambda m: m.group(2), r["terms"]) + " " + " ".join("T" + t for t in r["topics"].split(",") if t), r["note"])

    con.executemany("INSERT INTO segments VALUES (%s)" % ",".join("?" * 19),
                    [(r["id"], r["field"], r["field_ko"], r["book"], r["book_ko"], r["book_hanja"], r["era"], r["edition"],
                      r["section"], r["chunk"], r["seg"], r["status"], r["src"], r["src_norm"], r["trans"], r["note"], r["terms"], r["file"], r["topics"]) for r in rows])
    con.executemany("INSERT INTO fts(rowid, src_tokens, trans, terms, note) VALUES (?,?,?,?,?)",
                    [(r["id"], *doc(r)) for r in rows])
    agg = defaultdict(lambda: [0, set()])
    for r in rows:
        agg[r["book"]][0] += 1; agg[r["book"]][1].add(r["chunk"])
    for slug, (n, ch) in agg.items():
        m = next(r for r in rows if r["book"] == slug)
        meta = book_meta(m["book_ko"], m["field_ko"])
        con.execute("INSERT INTO books VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (slug, m["field"], m["field_ko"], m["book_ko"], m["book_hanja"], meta["era"], meta["year"], meta["author"], m["edition"], n, len(ch)))
    con.execute("INSERT INTO meta VALUES ('segments', ?)", (str(len(rows)),))
    con.execute("INSERT INTO meta VALUES ('books', ?)", (str(len(agg)),))
    con.execute("INSERT INTO meta VALUES ('built', ?)", (datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),))
    con.commit(); con.close()
    print(f"[OK] 구절 {len(rows):,}개 · 책 {len(agg)}권 · 용어 {len(terms):,} · 동의어 {len(SYNONYMS)}묶음 → {db}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    build()
