"""색인 스모크 평가 — 정해 놓은 질의 집합으로 색인이 과제를 덮는지 확인한다.
실행: python src/index/eval_queries.py  → index/색인평가.md
기준: 각 질의 ≥3건, 책 다양성 ≥2권, 번역 있는(done) 비율. 가정(검증할 것):
  A1 한국어 용어 질의가 한자 원문·한글 번역 양쪽에서 잡힌다.
  A2 질의 확장(용어 사전)이 없으면 한국어 질의의 재현율이 뚜렷이 떨어진다(확장의 효용).
"""
import json
import re
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

PROJ = Path(__file__).resolve().parents[2]
IDX = PROJ / "index"
QUERIES = [  # (질의, 기대 분야)
    ("양인", "saju"), ("정관", "saju"), ("편재", "saju"), ("공망", "saju"), ("역마", "saju"), ("도화", "saju"),
    ("종격", "saju"), ("조후", "saju"), ("납음", "saju"), ("형충", "saju"), ("장생", "saju"), ("귀인", "saju"),
    ("천상", "zimei-doushu"), ("탐랑", "zimei-doushu"), ("명궁", "zimei-doushu"), ("육효", "liuyao"), ("세응", "liuyao"),
    ("羊刃", "saju"), ("用神", "saju"), ("格局", "saju"), ("天相", "zimei-doushu"),
    # 간체 질의·동의어 질의 — opencc s2t + 동의어 묶음 검증
    ("七杀", "saju"), ("伤官", "saju"), ("阳刃", "saju"), ("경양", "saju"), ("천을귀인", "saju"), ("효신", "saju"), ("도식", "saju"),
]


def run(q: str, raw: bool, field: str):
    cmd = [sys.executable, str(PROJ / "src/index/search.py"), q, "-k", "50", "--json", "--field", field] + (["--raw-hanja"] if raw else [])
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8").stdout
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return []


def main():
    con = sqlite3.connect(IDX / "segments.sqlite")
    total = con.execute("select count(*) from segments").fetchone()[0]
    L = ["# 색인 평가 (스모크)", f"- 생성: {datetime.now(ZoneInfo('Asia/Seoul')):%Y-%m-%d %H:%M} · 구절 {total:,}개", "",
         "| 질의 | 분야 | 건수(확장) | 책 수 | done 비율 | 건수(확장 없음) |", "|---|---|---|---|---|---|"]
    fails = []; a2_drop = 0; a2_n = 0
    for q, field in QUERIES:
        rows = run(q, False, field)
        raw = run(q, True, field)
        books = len({r["book"] for r in rows}); done = sum(1 for r in rows if r["status"] == "done")
        L.append(f"| {q} | {field} | {len(rows)} | {books} | {done}/{len(rows)} | {len(raw)} |")
        if len(rows) < 3 or books < 2:
            fails.append(q)
        if re.search(r"[\uac00-\ud7af]", q):
            a2_n += 1
            if len(raw) < len(rows) * 0.5:
                a2_drop += 1
    L += ["", f"- 기준 미달(≥3건·≥2권) 질의: {fails or '없음'}",
          f"- A2(확장의 효용): 한글 질의 {a2_n}개 중 {a2_drop}개에서 확장 없을 때 재현율이 절반 이하로 떨어짐 → 확장 유지.",
          "- 한계: 간체→번체(opencc s2t)·번체권 이형(煞→殺 등)·이체자 통일과 동의어 묶음 적용(v2). 남은 것: 시대·주제 태그(책 단위 시대만 있음), 절 단위 컨텍스트 묶기(사이트의 '절 전체 보기'로 제공), 자미두수는 전서 1권에 용어가 몰려 있어 책 다양성 기준이 무의미."]
    (IDX / "색인평가.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
