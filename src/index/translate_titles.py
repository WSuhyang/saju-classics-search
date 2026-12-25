"""절 제목 번역 — 고유 제목을 모아 GLM에 '한글 뜻(한자)' 형태로 번역시켜 index/section_titles.json 에 저장.

형식 규칙: 「제8장 용신을 논함(論用神) (3/3)」처럼 한글 뜻 + 괄호 한자 + 원래의 (n/m)·권차 표기는 그대로.
  용어형 제목(天干·地支·體用·月令)은 한국 사주에서 쓰는 독음을 한글로(천간(天干)), 논술형 제목은 뜻을 옮긴다.
실행:
  .venv/Scripts/python.exe src/index/translate_titles.py --collect       # 고유 제목 수집·중복 제거 → 배치 파일
  .venv/Scripts/python.exe src/index/translate_titles.py --run          # 배치마다 hermes chat(quiet) 번역 → 저장(재개 가능)
  .venv/Scripts/python.exe src/index/translate_titles.py --status
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJ / "src/translate"))
sys.path.insert(0, str(PROJ / "src/index"))
import translate_pipeline as tp  # noqa: E402
import book_info  # noqa: E402

IDX = PROJ / "index"
WORK = PROJ / "logs/translate/titles"
HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
BATCH = 60
# 사람이 손본 표기(기저 제목 → 표시). 독음만으로는 뜻이 안 읽히는 것들.
OVERRIDES = {
    "天道": "하늘의 도리(天道)", "坤道": "땅의 도리(坤道)", "理气": "이치와 기운(理气)", "配合": "짝지음(配合)",
    "知命": "명을 아는 일(知命)", "形象": "형상(形象)", "方局": "방국(方局)", "体用": "체용(体用)", "精神": "정신(精神)",
    "月令": "월령(月令)", "生时": "생시(生时)", "衰旺": "쇠왕(衰旺)", "中和": "중화(中和)", "源流": "원류(源流)", "通关": "통관(通关)",
    "君臣": "군신(君臣)", "母子": "모자(母子)", "夫妻": "부처(夫妻)", "子女": "자녀(子女)", "父母": "부모(父母)", "兄弟": "형제(兄弟)",
}

PROMPT = """[역할] 고전 명리·자미두수·육효 책의 절 제목을 한국어로 옮기는 편집자. 도구는 쓰지 말고 형식만 지켜 답한다.
[규칙]
1. 출력은 입력 줄과 1:1 대응. 각 줄 = `<번호>\t<한글 제목>(<원래 한자 제목>) <원래의 (n/m)·권차 표기>`.
2. 용어형 제목(天干·地支·體用·月令·形象 등)은 한국 사주에서 쓰는 **독음**으로: `천간(天干)`, `지지(地支)`.
3. 논술형 제목(論用神·看命口訣·神煞 등)은 **뜻을 한국어로**: `용신을 논함(論用神)`, `명을 보는 구결(看命口訣)`.
4. 장 번호는 `제8장`처럼 한국어로, 권차(卷之三)는 `권3`처럼. 이미 한국어가 섞인 제목은 자연스럽게 다듬기만 한다.
5. 괄호 안 한자는 원래 제목의 한자를 그대로 보존한다(고치지 않는다). 뜻 풀이는 덧붙이지 않는다. 마지막 줄에 ===END===.
[입력]
{items}
[출력] 번호\\t한글제목(한자) 표기  — 예: 7\\t용신을 논함(論用神) (3/3)"""


def split_title(t):
    """'003第02章 论阴阳生克 (1/2)' → ('003', '第02章 论阴阳生克', '(1/2)'). 앞숫자는 파일 순번, 뒤 괄호는 분할 표기."""
    m = re.match(r"^(\d+)?\s*(.*?)\s*(\(\d+/\d+\))?\s*$", t)
    return (m.group(1) or "", m.group(2).strip(), m.group(3) or "")


def collect():
    con = __import__("sqlite3").connect(IDX / "segments.sqlite")
    rows = con.execute("SELECT DISTINCT book, section FROM segments ORDER BY book, section").fetchall()
    titles = sorted({s for _, s in rows})
    bases = sorted({split_title(t)[1].translate(tp._VT) for t in titles})
    authors = sorted({r[0] for r in con.execute("SELECT DISTINCT author FROM books") if r[0]})
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "titles.json").write_text(json.dumps(titles, ensure_ascii=False, indent=0), encoding="utf-8")
    (WORK / "bases.json").write_text(json.dumps(bases, ensure_ascii=False, indent=0), encoding="utf-8")
    (WORK / "authors.json").write_text(json.dumps(authors, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"[OK] 절 제목 {len(titles)}개 · 고유 기저 제목 {len(bases)}개 · 저자 {len(authors)}개 → {WORK}")


CHAP_NUM = re.compile(r"^(第[一二三四五六七八九十百千0-9]+章|[一二三四五六七八九十百千]+[、.．])\s*")


def accept(src, ko):
    """형식 검증: 한글이 있고, 괄호 안 한자가 원래 한자(장 번호 한자 제외, 간·번체 통일)를 보존했는가."""
    han_src = "".join(HAN.findall(CHAP_NUM.sub("", src))); han_ko = "".join(HAN.findall(ko))
    from query import norm
    if not HAN.search(CHAP_NUM.sub("", src)):
        return bool(re.search(r"[\uac00-\ud7af]", ko)) or ko.strip() == src.strip()
    if not han_ko or not re.search(r"[\uac00-\ud7af]", ko):
        return False
    return set(han_src) <= set(han_ko) or norm(han_src) in norm(han_ko)


def parse_batch(batch, ans, done):
    ok = 0
    for line in ans.split("===END===")[0].splitlines():
        m = re.match(r"^\s*(\d+)\s*\t\s*(.+?)\s*$", line)
        if not m:
            continue
        k = int(m.group(1)) - 1
        if not (0 <= k < len(batch)):
            continue
        src, ko = batch[k], m.group(2).strip()
        if src in done or not accept(src, ko):
            continue
        done[src] = ko; ok += 1
    return ok


def reparse():
    """이미 받아 둔 raw 답변에서 완화된 검증으로 다시 저장(API 없음)."""
    bases = json.loads((WORK / "bases.json").read_text(encoding="utf-8"))
    base_p = IDX / "section_bases.json"
    done = json.loads(base_p.read_text(encoding="utf-8")) if base_p.exists() else {}
    todo = [t for t in bases if t not in done]
    n = 0
    for pr in sorted(WORK.glob("t*.prompt.txt")):
        raw = pr.with_name(pr.name.replace(".prompt.txt", ".raw.txt"))
        if not raw.exists():
            continue
        body = pr.read_text(encoding="utf-8").split("[입력]", 1)[-1].split("[출력]", 1)[0]
        items = [l.split("\t", 1)[1] for l in body.splitlines() if re.match(r"^\d+\t", l)]
        if not items:
            continue
        ans = tp.ANSI.sub("", raw.read_text(encoding="utf-8", errors="ignore"))
        n += parse_batch(items, ans, done)
    base_p.write_text(json.dumps(done, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"[OK] reparse: {n}개 추가 · 기저 {len(done)}/{len(bases)}")


def run():
    bases = json.loads((WORK / "bases.json").read_text(encoding="utf-8"))
    titles = json.loads((WORK / "titles.json").read_text(encoding="utf-8"))
    base_p = IDX / "section_bases.json"
    done = json.loads(base_p.read_text(encoding="utf-8")) if base_p.exists() else {}
    todo = [t for t in bases if t not in done]
    print(f"고유 기저 제목 {len(bases)} · 완료 {len(bases) - len(todo)} · 남음 {len(todo)}", flush=True)
    for i in range(0, len(todo), BATCH):
        batch = todo[i:i + BATCH]
        items = "\n".join(f"{k + 1}\t{t}" for k, t in enumerate(batch))
        prompt = PROMPT.format(items=items)
        tag = f"t{i // BATCH:04d}"
        ans, secs, status = tp.run_hermes(prompt, WORK, "glm-5.4", "none", tag)
        if ans is None or "===END===" not in ans:
            time.sleep(30)
            ans, secs, status = tp.run_hermes(prompt, WORK, "glm-5.4", "low", tag + "r")
        if ans is None:
            print(f"  [{tag}] 실패 ({status})", flush=True); continue
        ok = parse_batch(batch, ans, done)
        base_p.write_text(json.dumps(done, ensure_ascii=False, indent=0), encoding="utf-8")
        print(f"  [{tag}] {ok}/{len(batch)} 저장 ({secs:.0f}s)", flush=True)
    # 전체 제목 표시 문자열 합성: 순번 · 한글(한자) · (n/m)  — 사람이 손본 표기 우선
    done = {**done, **OVERRIDES}
    out = {}
    for t in titles:
        num, base, suf = split_title(t)
        ko = done.get(base.translate(tp._VT))
        if not ko:
            ko = base
        out[t] = " ".join(x for x in (num, ko, suf) if x)
    (IDX / "section_titles.json").write_text(json.dumps(out, ensure_ascii=False, indent=0), encoding="utf-8")
    # 저자
    authors = json.loads((WORK / "authors.json").read_text(encoding="utf-8"))
    ap = IDX / "authors_ko.json"
    adone = json.loads(ap.read_text(encoding="utf-8")) if ap.exists() else {}
    todo_a = [a for a in authors if a not in adone]
    if todo_a:
        prompt = ("[역할] 고전 명리 책의 저자 표기를 한국어 독음으로 옮긴다. 도구는 쓰지 말고 형식만 지켜 답한다.\n"
                  "[규칙] 각 줄 = `<번호>\\t<한글 독음>(<원래 한자>)`. 시대·역할 표기(淸 · 原著 / 民國 評注)는 한국어로 자연스럽게: `淸 · 沈孝瞻 原著 / 民國 徐樂吾 評注` → `청 · 심효첨(沈孝瞻) 원저 / 민국 · 서락오(徐樂吾) 평주`. 한자 이름·서명은 괄호 안에 그대로 둔다. 마지막 줄에 ===END===.\n[입력]\n"
                  + "\n".join(f"{k + 1}\t{a}" for k, a in enumerate(todo_a)) + "\n[출력]")
        ans, secs, status = tp.run_hermes(prompt, WORK, "glm-5.4", "none", "authors")
        if ans:
            for line in ans.split("===END===")[0].splitlines():
                m = re.match(r"^\s*(\d+)\s*\t\s*(.+?)\s*$", line)
                if m and 0 <= int(m.group(1)) - 1 < len(todo_a):
                    adone[todo_a[int(m.group(1)) - 1]] = m.group(2).strip()
            ap.write_text(json.dumps(adone, ensure_ascii=False, indent=0), encoding="utf-8")
            print(f"  [authors] {len(adone)}/{len(authors)} 저장", flush=True)
    print(f"[OK] 절 제목 {len(done)}/{len(titles)} · 저자 {len(adone)}/{len(authors)}")


def compose():
    """section_bases.json + OVERRIDES → section_titles.json (API 없이 다시 합성)."""
    bases = json.loads((WORK / "bases.json").read_text(encoding="utf-8"))
    titles = json.loads((WORK / "titles.json").read_text(encoding="utf-8"))
    base_p = IDX / "section_bases.json"
    done = {**(json.loads(base_p.read_text(encoding="utf-8")) if base_p.exists() else {}), **OVERRIDES}
    out = {}
    for t in titles:
        num, base, suf = split_title(t)
        ko = done.get(base.translate(tp._VT)) or base
        out[t] = " ".join(x for x in (num, ko, suf) if x)
    (IDX / "section_titles.json").write_text(json.dumps(out, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"[OK] section_titles.json {len(out)}개 (기저 {len(done)})")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--collect", action="store_true"); ap.add_argument("--run", action="store_true"); ap.add_argument("--status", action="store_true"); ap.add_argument("--compose", action="store_true"); ap.add_argument("--reparse", action="store_true")
    a = ap.parse_args()
    if a.collect:
        collect()
    if a.reparse:
        reparse()
    if a.run:
        run()
    if a.compose:
        compose()
    if a.status:
        t = json.loads((WORK / "titles.json").read_text(encoding="utf-8")) if (WORK / "titles.json").exists() else []
        d = json.loads((IDX / "section_titles.json").read_text(encoding="utf-8")) if (IDX / "section_titles.json").exists() else {}
        print(f"제목 {len(d)}/{len(t)} · 저자 {(IDX / 'authors_ko.json').exists()}")
