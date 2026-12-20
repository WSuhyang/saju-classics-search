"""사주 고전 원문 → 한국어 번역 배치 파이프라인 (Hermes one-shot × GLM-5.4, Coding Plan 내 사용)

흐름: 원문 폴더(data/)의 text/*.txt → 청크 분절 → 프롬프트 → `hermes chat --oneshot` → 검증 → 번역 폴더(translations/)에 저장.
- 재개 가능: 책별 PROGRESS.json에 완료 청크를 기록, 다시 실행하면 건너뜀.
- 검증: ===END=== 유무, 구절마다 원문이 원문 청크에 실제로 들어 있는지(환각 방지), 번역 문단의 전각 쉼표·번체 혼입.
- 출력: <번역 폴더>/<분야>/<서명>/NN_<제목>.md (사람용) + chunks/NNN.json (색인용) + PROGRESS.json + 진행현황.md

사용:
  python translate_pipeline.py --books ditiansui-jiyao            # 특정 책만
  python translate_pipeline.py --workers 2 --reasoning minimal    # 전체, 우선순위 순
  python translate_pipeline.py --dry-run                          # 청크 분절만 확인
"""
import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

PROJ = Path(__file__).resolve().parents[2]
DATA = (PROJ / "data").resolve()          # 원문 (Junction → 바탕화면 사주고전/사주고전_원문)
OUT = (PROJ / "translations").resolve()   # 번역 (Junction → 바탕화면 사주고전/사주고전_번역)
ANSI = re.compile(r"\x1b\[[0-9;]*m")
CHUNK_CHARS = 1500        # 원문 기준 청크 목표 길이
PUNCT_MARK = re.compile(r"[。，；：！？、,;:!?]")

# (field, slug, 한국어 폴더명, 분야 폴더명, 서명 한자, 판본 설명) — 우선순위 순
BOOKS = [
    ("saju", "ditiansui-jiyao", "적천수집요", "사주명리", "滴天髓輯要", "淸 · 陳素庵 輯, 위키문헌 번체 본"),
    ("saju", "ditiansui-wonmun-wonju", "적천수_원문·원주", "사주명리", "滴天髓 原文·原注", "明 · 劉基(題) 原注, 간체"),
    ("saju", "ditiansui-chanwei", "적천수천미_임철초증주본", "사주명리", "滴天髓闡微", "淸 · 任鐵樵 增注, 위키문헌 간체 본"),
    ("saju", "ziping-zhenquan-wonmun", "자평진전_원문", "사주명리", "子平真詮 原文", "淸 · 沈孝瞻, 47장 순수 원문, 간체"),
    ("saju", "qiongtong-baojian", "궁통보감", "사주명리", "窮通寶鑑", "明末淸初, 위키문헌 간체 본"),
    ("saju", "lixuzhong-mingshu", "리허중명서", "사주명리", "李虛中命書", "四庫全書本(무점)"),
    ("saju", "luoluzi-sanming-xiaoxifu", "낙녹자삼명소식부주", "사주명리", "珞琭子三命消息賦註", "四庫全書本(무점)"),
    ("saju", "yuzhao-dingzhenjing", "옥조정진경", "사주명리", "玉照定眞經", "四庫 계통, 간체"),
    ("saju", "mingli-yueyan", "명리약언", "사주명리", "命理約言", "淸 · 陳素庵, 간체 — ⚠검수 대기(韋氏 注 흔적 확인 필요)"),
    ("saju", "yuanhai-ziping", "연해자평", "사주명리", "淵海子平", "明刊, 위키문헌 간체 재편집 본"),
    ("saju", "yuanhai-ziping-buchong", "연해자평_보충본_격국", "사주명리", "淵海子平 格局", "明刊, GitHub(yunhuajz) 간체 본"),
    ("saju", "ziping-zhenquan", "자평진전평주", "사주명리", "子平真詮評注", "淸 沈孝瞻 原著 / 民國 徐樂吾 評注, 간체"),
    ("saju", "shenfeng-tongkao", "신봉통고", "사주명리", "神峰通考", "明 · 張楠, 간체 점점 본"),
    ("saju", "wuxing-jingji", "오행정기", "사주명리", "五行精紀", "宋 · 廖中, 간체"),
    ("saju", "sanming-tonghui", "삼명통회", "사주명리", "三命通會", "四庫全書本(무점)"),
    ("liuyao", "zengshan-buyi", "증산복역", "육효", "增刪卜易", "淸 · 野鶴老人, 간체(교열 25%)"),
    ("liuyao", "huozhulin", "화주림", "육효", "火珠林", "宋, 간체"),
    ("liuyao", "jiaoshi-yilin", "초씨역림", "육효", "焦氏易林", "漢 · 焦延壽, 간체(25卦분)"),
    ("liuyao", "busuan-zhengzong", "복수정종_권전", "육효", "卜筮正宗", "淸 · 王洪緒, 卷前만"),
    ("zimei-doushu", "ziwei-doushu-quanshu", "자미두수전서", "자미두수", "紫微斗數全書", "明 · 羅洪先 刊, 간체"),
    ("saju", "sanche-ilan", "삼차일람명서상론", "사주명리", "三車一覽命書詳論", "南宋 · 方謙 編, 朝鮮 乙亥字本 OCR 전사(무점·번체)"),
    ("saju", "xingping-zonghui", "성평회해_신각본", "사주명리", "星平會海 (新刻星平總會命海全編)", "明 萬曆 간본 OCR 전사 — 자평 卷六~八(명간본 속자 그대로)"),
    ("saju", "lantai-miaoxuan", "란대묘선", "사주명리", "蘭臺妙選", "明 · 西窗老人, 殆知閣 텍스트(간체·점점)"),
    ("saju", "sanming-zhimi-fu", "삼명지미부", "사주명리", "三命指迷賦", "宋 · 岳珂, 殆知閣 텍스트(간체·점점)"),
    ("saju", "yuzhao-shenying-zhenjing", "옥조신응진경", "사주명리", "玉照神應真經", "題 晉 · 郭璞, 殆知閣 텍스트(간체·점점)"),
    ("zimei-doushu", "ziwei-doushu-quanji", "자미두수전집_속도장본", "자미두수", "紫微斗數全集 (續道藏本)", "明 萬曆 續道藏, 殆知閣 텍스트(간체·점점)"),
    ("saju", "eungcheon-geo", "응천가_규장각본", "사주명리", "應天歌", "宋 · 郭去非 撰註, 朝鮮 木活字本(규장각) OCR 전사(무점·번체)"),
]
SKIP_FILES = {"00_권절구조_검수용.txt", "90_卷之九_표_부분.txt"}   # 번역하지 않는 보조 파일(구조표·도표)
MERGE_BOOKS = {"sanche-ilan", "xingping-zonghui", "lantai-miaoxuan", "sanming-zhimi-fu", "yuzhao-shenying-zhenjing", "ziwei-doushu-quanji", "eungcheon-geo"}  # 짧은 절 합치기(기존 완료 책은 청크 번호 보존)
FIELD_KO = {"saju": "사주명리", "liuyao": "육효", "zimei-doushu": "자미두수"}

PROMPT = """[역할] 고전 한문(문언문) 명리·점서 번역가. 도구는 쓰지 말고, 아래 형식으로만 답한다.
[자료] 《{hanja}》 ({edition}) — {section}
[규칙]
1. 원문은 한 글자도 고치지 않는다. 번역은 충실한 직역(구절 대응) — 요약·의역·현대식 재해석 금지, 생략 없음.
2. 원문을 구절(또는 문장) 단위로 나누어 구절마다 번역한다. 순서를 바꾸거나 합치지 않는다. 무점(문장부호 없음) 원문이면 뜻에 따라 구절을 나눈다.
3. 전문용어는 첫 출현에 한자 병기 (예: 체용(體用), 일간(日干)).
4. 문장부호는 한국어 표준(반각 쉼표·온점). 번체·간체 글자는 원문에만 쓰고 번역·해설에는 섞지 않는다.
5. 판본상 의심(탈자·오자)은 원문을 고치지 말고 해당 구절의 [판본 주석]으로만 적는다.
6. 해설은 이 청크가 명리 이론에서 말하는 바 — 2~6문장. 현대 역자의 해석을 인용하지 않는다.
[출력 형식] 다른 설명·머리말 없이 아래만 쓴다. 마지막에 ===END===.
### {section} | <한국어 제목 — 20자 이내, 서명·편명만(설명 문구 없음)>
- 출처: {hanja} · {section}
#### 구절 1
- 원문: <원문 그대로>
- 번역: <한국어>
- [판본 주석]: <있을 때만>
#### 구절 2
...
- 해설: <한국어>
- 핵심 용어: 한자(한국어), 한자(한국어), …
===END===

[원문]
{text}
"""


# ---------- 청크 분절 ----------
def split_sections(text: str):
    """'# ' / '## ' 표제를 기준으로 (제목, 본문) 분할."""
    parts = re.split(r"\n(?=#{1,3} )", "\n" + text)
    out = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        m = re.match(r"^(#{1,3})\s*(.+)$", p, re.M)
        if m and p.startswith("#"):
            title = m.group(2).strip()
            body = p[m.end():].strip()
        else:
            title, body = "", p
        out.append((title, body))
    return [(t, b) for t, b in out if b]


def split_unpunctuated(body: str, target: int):
    """무점 텍스트: 문장 끝 조사(也矣焉哉乎耶) 뒤에서 자름."""
    pieces, cur = [], ""
    for m in re.finditer(r"[^也矣焉哉乎耶]*[也矣焉哉乎耶]|[^也矣焉哉乎耶]+$", body):
        cur += m.group(0)
        if len(cur) >= target * 0.6:
            pieces.append(cur); cur = ""
    if cur.strip():
        pieces.append(cur)
    # 너무 짧은 조각은 앞 조각에 붙임
    merged = []
    for p in pieces:
        if merged and len(p) < 40:
            merged[-1] += p
        else:
            merged.append(p)
    return merged


def split_punctuated(body: str, target: int):
    """점점 본: 문단 → 문장 단위로 합치기."""
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n", body) if p.strip()]
    units = []
    for p in paras:
        if len(p) > target * 1.2:
            units += [s for s in re.split(r"(?<=[。！？!?])", p) if s.strip()]
        else:
            units.append(p)
    chunks, cur = [], ""
    for u in units:
        if cur and len(cur) + len(u) > target:
            chunks.append(cur); cur = u
        else:
            cur = (cur + "\n" + u).strip()
    if cur.strip():
        chunks.append(cur)
    return chunks


def make_chunks(file: Path, section_title: str, merge: bool = False):
    text = file.read_text(encoding="utf-8")
    # OCR 전사본 정리: HTML 주석·괄호 표지([장차]/[판심]/[인영]/[필기]/[도표]/[백지]/[공란]/[훼손] 등) 줄은 번역 대상에서 뺀다
    text = re.sub(r"<!--.*?-->", "", text)
    text = "\n".join(l for l in text.split("\n") if not l.strip().startswith("[") and not l.startswith(("# 성격", "# 권두:", "# 권말:", "# 범위:")))
    chunks = []
    sections = split_sections(text)
    if merge:
        # 짧은 절(표제 중심 판본)은 이웃 절과 합쳐 한 청크로 — 표제는 본문 안에 '## ' 줄로 남긴다
        groups, cur = [], []
        for title, body in sections:
            cur.append((title, body))
            if len(body) >= CHUNK_CHARS * 0.7:
                groups.append(cur); cur = []
        if cur:
            groups.append(cur)
        merged = []
        for g in groups:
            if len(g) == 1:
                merged.append(g[0])
            else:
                body = "\n".join(f"## {t}\n{b}" if t else b for t, b in g)
                merged.append((f"{g[0][0]} 외 {len(g)}절", body))
        sections = merged
    for title, body in sections:
        sec = title or section_title
        punct = len(PUNCT_MARK.findall(body))
        pieces = split_punctuated(body, CHUNK_CHARS) if punct >= len(body) / 60 else split_unpunctuated(body, CHUNK_CHARS)
        pieces = [x for x in pieces if x.strip()]
        # 너무 짧은 조각(표기구·제목 줄)은 다음 조각에 붙임
        merged = []
        for x in pieces:
            if merged and len(merged[-1].strip()) < 40:
                merged[-1] = merged[-1].strip() + "\n" + x
            else:
                merged.append(x)
        pieces = merged
        for i, piece in enumerate(pieces):
            name = sec if len(pieces) == 1 else f"{sec} ({i + 1}/{len(pieces)})"
            chunks.append(dict(section=name, text=piece.strip(), chars=len(piece.strip())))
    return [c for c in chunks if c["chars"] >= 20]


# ---------- 실행·검증 ----------
_lock = threading.Lock()
_crash = {"streak": 0}
ZAI_API_BASE = "https://api.z.ai/api/paas/v4"      # 일반 API(코딩 플랜 주소 아님)


def load_api_key() -> str:
    """프로젝트 .env 에서 ZAI_API_KEY 를 읽는다(화면에 출력하지 않음)."""
    env = PROJ / ".env"
    for line in env.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("ZAI_API_KEY="):
            k = line.split("=", 1)[1].strip().strip('"').strip("'")
            return "" if k in ("***", "") else k
    return ""


def run_api(prompt: str, workdir: Path, model: str, reasoning: str, tag: str, timeout: int = 600):
    """Z.ai 일반 API(OpenAI 호환) 직접 호출. 반환 (answer, secs, status). 키는 출력하지 않는다."""
    import urllib.request
    key = load_api_key()
    if not key:
        return None, 0.0, "no-key"
    qf = workdir / f"{tag}.prompt.txt"; qf.write_text(prompt, encoding="utf-8")
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.2,
                       "max_tokens": 16000, "thinking": {"type": "enabled"},
                       "reasoning_effort": {"none": "low", "minimal": "low", "low": "low", "medium": "high", "high": "high"}.get(reasoning, "low")}).encode("utf-8")
    t0 = time.time()
    for attempt in range(4):
        req = urllib.request.Request(ZAI_API_BASE + "/chat/completions", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                d = json.loads(r.read().decode("utf-8"))
            ans = d["choices"][0]["message"]["content"]
            (workdir / f"{tag}.raw.txt").write_text("☤ Hermes\n" + ans, encoding="utf-8")
            u = d.get("usage") or {}
            with _lock, open(PROJ / "logs" / "translate" / "usage.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(dict(tag=tag, model=model, prompt_tokens=u.get("prompt_tokens"), completion_tokens=u.get("completion_tokens"),
                                         total_tokens=u.get("total_tokens"), secs=round(time.time() - t0, 1))) + "\n")
            return ans, time.time() - t0, "ok"
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "ignore")[:200]
            if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(5 * (attempt + 1)); continue
            return None, time.time() - t0, f"http {e.code}: {msg}"
        except Exception as e:
            if attempt < 3:
                time.sleep(5 * (attempt + 1)); continue
            return None, time.time() - t0, f"error {type(e).__name__}"
    return None, time.time() - t0, "gave up"


def check_api(model: str = "glm-5.4") -> str:
    key = load_api_key()
    if not key:
        return "키 없음(.env 의 ZAI_API_KEY 가 비어 있음)"
    import urllib.request
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": "한 글자로 답하세요: 好"}], "max_tokens": 8,
                       "thinking": {"type": "enabled"}, "reasoning_effort": "low"}).encode("utf-8")
    t0 = time.time()
    try:
        req = urllib.request.Request(ZAI_API_BASE + "/chat/completions", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
        with urllib.request.urlopen(req, timeout=60) as r:
            d = json.loads(r.read().decode("utf-8"))
        return f"API 정상(모델 {model}, {time.time() - t0:.1f}초, 응답: {d['choices'][0]['message']['content'][:10]!r})"
    except urllib.error.HTTPError as e:
        return f"API 오류 http {e.code}: {e.read().decode('utf-8', 'ignore')[:160]}"
    except Exception as e:
        return f"API 오류 {type(e).__name__}"


def run_hermes(prompt: str, workdir: Path, model: str, reasoning: str, tag: str, timeout: int = 1200):
    qf = workdir / f"{tag}.prompt.txt"
    qf.write_text(prompt, encoding="utf-8")
    t0 = time.time()
    try:
        r = subprocess.run(["hermes", "chat", "--query-file", str(qf), "--oneshot", "--max-turns", "1", "-Q",
                            "--reasoning", reasoning, "-t", "", "-m", model],
                           capture_output=True, text=True, encoding="utf-8", errors="ignore", timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, time.time() - t0, "timeout"
    out = r.stdout or ""
    (workdir / f"{tag}.raw.txt").write_text(out, encoding="utf-8")
    clean = ANSI.sub("", out)
    k = clean.rfind("☤ Hermes")
    ans = clean[k + len("☤ Hermes"):].strip() if k >= 0 else clean.strip()   # -Q(quiet)에서는 마커 없이 본문만 출력
    return ans, time.time() - t0, ("ok" if r.returncode == 0 else f"exit {r.returncode}")


SEG = re.compile(r"(?:####\s*)?구절\s*(\d+)\s*-?\s*원문\s*[:：]\s*")


def _is_subseq_or_substr(a: str, b: str) -> bool:
    """a가 b의 부분 문자열이면 True. 아니면 순서 보존 부분 수열 일치율 95% 이상이면 True(모델이 표점·일부 글자를 걸어낸 경우)."""
    if a in b:
        return True
    it = iter(b)
    matched = sum(1 for ch in a if ch in it)
    return matched >= 0.95 * len(a)


def normalize_ko(t: str) -> str:
    """번역·해설 문장부호를 한국어 표준(반각)으로. 원문에는 적용하지 않음."""
    return (t.replace("，", ", ").replace("。", ". ").replace("；", "; ").replace("：", ": ")
             .replace("！", "! ").replace("？", "? ").replace("、", ", ")).replace("  ", " ").strip()


def parse_answer(ans: str):
    """CLI 렌더(헤더 마커·줄바꿈 일부 소실)에 강건하게 구절 단위로 파싱. 반환 dict(title_hanja, title_ko, segments[{n, src, trans, note}], commentary, terms)."""
    a = ans.split("===END===")[0]
    a = re.split(r"\n─{10,}", a)[0]
    m = re.search(r"^(?P<h>[^\n|]{1,40}?)\s*\|\s*(?P<k>[^\n|]{1,40}?)\s*(?:\n|(?=-\s*출처))\s*-?\s*출처\s*[:：]", a, re.M)
    title_h, title_k = (m.group("h").strip("# *"), m.group("k").strip("# *")) if m else ("", "")
    marks = list(SEG.finditer(a))
    segs = []
    for i, mk in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(a)
        body = a[mk.end():end]
        body = re.split(r"\n?-?\s*해설\s*[:：]", body)[0]
        sm = re.search(r"-\s*번역\s*[:：]", body) or re.search(r"^\s*번역\s*[:：]", body, re.M)
        src = body[:sm.start()] if sm else body
        rest = body[sm.end():] if sm else ""
        nm = re.search(r"-\s*\[판본 주석\]\s*[:：]", rest)
        trans = rest[:nm.start()] if nm else rest
        note = rest[nm.end():] if nm else ""
        src = re.sub(r"^\s*-?\s*원문\s*[:：]\s*", "", src).strip()
        trans = normalize_ko(trans)
        note = normalize_ko(note)
        if src or trans:
            segs.append(dict(n=int(mk.group(1)), src=src, trans=trans, note=note))
    cm = re.search(r"-?\s*해설\s*[:：]\s*(.*?)(?=\n-?\s*핵심 용어\s*[:：]|\Z)", a, re.S | re.M)
    tm = re.search(r"-?\s*핵심 용어\s*[:：]\s*(.*)", a, re.S | re.M)
    commentary = normalize_ko(re.sub(r"\n\s*\d+\s*-?\s*원문\s*[:：].*", "", cm.group(1), flags=re.S)).strip() if cm else ""
    terms = normalize_ko(tm.group(1).split("\n")[0]) if tm else ""
    return dict(title_hanja=title_h, title_ko=title_k, segments=segs, commentary=commentary, terms=terms)


VARIANTS = {"㐫": "凶", "㓙": "凶", "㑹": "會", "㸔": "看", "䘮": "喪", "㣲": "微", "䑕": "鼠", "䕃": "蔭", "䨇": "雙", "㓜": "竊", "㫁": "斷",
            "䧟": "陷", "㫖": "旨", "㓕": "滅", "䕶": "護", "㡬": "幾", "㸃": "點", "䇿": "策", "㵼": "瀉", "㤗": "泰", "㤀": "愛", "㢘": "廉",
            "㦸": "戟", "䭾": "馱", "䑓": "臺", "㗖": "啖", "䈥": "筋", "㪚": "散", "㷔": "焰", "㽞": "留", "㳺": "遊", "㢲": "巽", "䌓": "繁",
            "㕓": "廳", "㝠": "冥", "㽔": "蕊", "䜛": "讒", "㧞": "拔", "㺯": "弄", "䖝": "蟲", "隂": "陰", "爲": "為", "眞": "真", "旣": "既",
            "卽": "即", "逺": "遠", "靑": "青", "刼": "劫", "剏": "創", "凢": "凡", "凣": "凡", "髙": "高", "𨈘": "節", "𠃔": "以", "荅": "答",
            "于": "于", "敎": "教", "栢": "柏", "鷄": "雞", "猪": "豬", "𠕋": "冊", "竒": "奇", "踈": "疏", "𠛬": "刑", "恥": "恥",
            "専": "專", "聡": "聰", "眀": "明", "処": "處", "済": "濟", "険": "險", "絶": "絕", "寿": "壽", "礼": "禮", "広": "廣"}
_VT = str.maketrans(VARIANTS)


def norm_han(t: str) -> str:
    """한자만 남기고 고서 이체자(四庫本 㐫·㸔 등)는 표준 글자로 통일 — 검증·대조용."""
    return re.sub(r"[^\u3400-\u9fff\u3007]", "", t).translate(_VT)


def validate(ans: str, source: str):
    """반환 (parsed, ok, issues). 원문 구절이 원문 청크에 실제로 들어 있는지(환각 방지), 생략률, 번역 누락 확인."""
    issues = []
    if "===END===" not in ans:
        issues.append("END 마커 없음(출력 잘림 가능)")
    P = parse_answer(ans)
    cjk = norm_han
    src_cmp = cjk(source)
    segs = P["segments"]
    P["stats"] = dict(segments=0, coverage=0.0, trans_chars=0)
    if not segs:
        return P, False, issues + ["구절 블록 없음"]
    bad = [x["src"][:30] for x in segs if cjk(x["src"]) and not _is_subseq_or_substr(cjk(x["src"]), src_cmp)]
    if bad:
        issues.append(f"원문 불일치 {len(bad)}구절: " + " | ".join(bad[:3]))
    missing = sum(1 for x in segs if not x["trans"])
    if missing:
        issues.append(f"번역 누락 {missing}구절")
    cov = sum(len(cjk(x["src"])) for x in segs) / max(1, len(src_cmp))
    if cov < 0.85:
        issues.append(f"원문 포함률 {cov:.0%} (<85% — 생략 가능)")
    fw = sum(x["trans"].count("，") + x["trans"].count("。") for x in segs)
    if fw:
        issues.append(f"번역에 전각 문장부호 {fw}개")
    P["stats"] = dict(segments=len(segs), coverage=round(cov, 3), trans_chars=sum(len(x["trans"]) for x in segs))
    return P, len(issues) == 0, issues


def render_md(ko: str, hanja: str, edition: str, section: str, P: dict) -> str:
    L = [f"# {ko} · {P['title_ko'] or section}", "", f"- 출처: 《{hanja}》 {edition} · {section}", "- 상태: AI 번역 초안(GLM, 사람 검수 전) · 원문은 판본 그대로", ""]
    for x in P["segments"]:
        L += [f"#### 구절 {x['n']}", f"- 원문: {x['src']}", f"- 번역: {x['trans']}"]
        if x["note"]:
            L.append(f"- [판본 주석]: {x['note']}")
        L.append("")
    if P["commentary"]:
        L += ["## 해설", P["commentary"], ""]
    if P["terms"]:
        L += ["## 핵심 용어", P["terms"], ""]
    return "\n".join(L)


def short_title(title_ko: str, fallback: str) -> str:
    t = re.sub(r"\s+", " ", title_ko).strip(" .,;")
    if len(t) > 24:
        t = re.split(r"\s+[—–-]\s+|[|]|:\s|·", t)[0].strip(" .,;—–-")
    if len(t) > 24:
        t = t[:24]
    return t or fallback


def safe(s: str) -> str:
    s = re.sub(r"[\x00-\x1f\u200b-\u200f\u2028\u2029\ufeff]", "", s).strip().rstrip(".")
    return re.sub(r"[\\/:*?\"<>|\s]+", "_", s)[:60] or "untitled"


def write_progress(book_dir: Path, book, state, totals):
    (book_dir / "PROGRESS.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    done = sum(1 for c in state["chunks"] if c.get("status") == "done")
    chars_total = sum(c["chars"] for c in state["chunks"]); chars_done = sum(c["chars"] for c in state["chunks"] if c.get("status") == "done")
    secs = sum((c.get("secs") or 0) for c in state["chunks"])
    now = datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d %H:%M")
    lines = [f"# {book['ko']} ({book['hanja']}) — 번역 진행", "", f"- 갱신: {now} · 모델: {state['model']} (reasoning {state['reasoning']}) · 상태: **AI 초안 — 사람 검수 전**",
             f"- 진행: 청크 {done}/{len(state['chunks'])} · 원문 {chars_done:,}/{chars_total:,}자 ({(chars_done / max(1, chars_total)):.0%})",
             f"- 누적 소요: {secs / 60:.0f}분 · 청크당 평균 {secs / max(1, done):.0f}초",
             f"- 검증: 원문 일치·생략률·전각 문장부호 자동 검사. '검수 필요' 표시가 있는 청크는 사람이 확인해야 함.", "",
             "| # | 섹션 | 원문 글자 | 상태 | 구절 | 원문 포함률 | 초 | 비고 |", "|---|---|---|---|---|---|---|---|"]
    for c in state["chunks"]:
        st = c.get("status", "대기")
        note = "; ".join(c.get("issues", [])) if c.get("issues") else ("검사 통과" if st == "done" else "")
        lines.append(f"| {c['n']} | {c['section']} | {c['chars']:,} | {st} | {(c.get('stats') or {}).get('segments', '')} | {(c.get('stats') or {}).get('coverage', '')} | {(round(c['secs']) if c.get('secs') else '')} | {note} |")
    (book_dir / "진행현황.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return done, len(state["chunks"]), chars_done, chars_total, secs


def process_book(book, args, workdir_root: Path, pass_no: int = 1):
    field, slug, ko, field_ko, hanja, edition = book
    src_dir = DATA / field / slug / "text"
    if not src_dir.exists():
        print(f"[SKIP] 원문 폴더 없음: {src_dir}"); return 0
    out_dir = OUT / field_ko / ko
    (out_dir / "chunks").mkdir(parents=True, exist_ok=True)
    workdir = workdir_root / slug; workdir.mkdir(parents=True, exist_ok=True)
    # 청크 구성(항상 재구성하되 완료 기록은 유지)
    chunks = []
    for f in sorted(src_dir.glob("*.txt")):
        if f.name in SKIP_FILES:
            continue
        stem = re.sub(r"^\d+_", "", f.stem)
        for c in make_chunks(f, stem, merge=slug in MERGE_BOOKS):
            chunks.append(c)
    prog = out_dir / "PROGRESS.json"
    state = json.loads(prog.read_text(encoding="utf-8")) if prog.exists() else dict(model=args.model, reasoning=args.reasoning, chunks=[])
    old = {(c.get("section"), c.get("chars")): c for c in state["chunks"] if c.get("status") in ("done", "done(검수 필요)")}   # 검수 필요도 상태 보존(--redo-review 때만 재번역)
    prev_status = {(c.get("section"), c.get("chars")): c.get("status") for c in state["chunks"]}
    prev_chunks = {(c.get("section"), c.get("chars")): c for c in state["chunks"]}   # state["chunks"]가 새 목록으로 바뀌기 전에 확보
    for n, c in enumerate(chunks):
        c["n"] = n
        key = (c["section"], c["chars"])
        if len(norm_han(c["text"])) < 10:
            c["status"] = "제외(색인 태그만)"      # <pages .../> 같은 페이지 참조 태그만 든 파일(이전에 번역된 자리표시 청크도 제외)
            c.pop("issues", None)
        elif key in old:
            c.update(status=old[key].get("status", "done"), secs=old[key].get("secs"), issues=old[key].get("issues"), stats=old[key].get("stats"), file=old[key].get("file"))
        else:
            c["status"] = "대기"
    state["chunks"] = chunks
    total = len(chunks); todo = [c for c in chunks if c["status"] not in ("done", "done(검수 필요)") and not c["status"].startswith("제외")]
    if getattr(args, "only_failed", False):
        todo_keys = {(c["section"], c["chars"]) for c in todo if prev_status.get((c["section"], c["chars"])) == "실패"}
        todo = [c for c in todo if (c["section"], c["chars"]) in todo_keys]
        for c in chunks:   # 이번에 건드리지 않는 청크는 이전 상태(검수 필요 등)를 그대로 보존
            if (c["section"], c["chars"]) in todo_keys: continue
            p = prev_chunks.get((c["section"], c["chars"]))
            if p and c["status"] == "대기":
                c.update(status=p.get("status"), issues=p.get("issues"), stats=p.get("stats"), file=p.get("file"), secs=p.get("secs"))
    if getattr(args, "redo_review", False):
        for c in chunks:
            if c.get("status") == "done(검수 필요)" and any(k in " ".join(c.get("issues") or []) for k in ("포함률", "누락", "불일치", "구절 블록")):
                c["status"] = "대기(재번역)"; todo.append(c)
        todo.sort(key=lambda c: c["n"])
    if args.reparse:
        for c in state["chunks"]:
            raw = None
            for cand in (f"c{c['n']:04d}_split.raw.txt", f"c{c['n']:04d}_emph.raw.txt", f"c{c['n']:04d}.raw.txt"):
                if (workdir / cand).exists():
                    raw = workdir / cand; break
            if raw is None:
                continue
            clean = ANSI.sub("", raw.read_text(encoding="utf-8", errors="ignore"))
            k = clean.rfind("☤ Hermes"); ans = clean[k + len("☤ Hermes"):].strip() if k >= 0 else clean.strip()
            if "===END===" not in ans:
                continue
            P, ok, issues = validate(ans, c["text"])
            c.update(status="done" if ok else "done(검수 필요)", issues=issues, stats=P["stats"])
            kt = short_title(P["title_ko"], c["section"]); fn = f"{c['n']:03d}_{safe(kt)}.md"
            for old in out_dir.glob(f"{c['n']:03d}_*.md"):
                if old.name != fn:
                    old.unlink()
            (out_dir / fn).write_text(render_md(ko, hanja, edition, c["section"], P), encoding="utf-8")
            (out_dir / "chunks" / f"{c['n']:04d}.json").write_text(json.dumps(dict(section=c["section"], source_chars=c["chars"], file=fn, **{k2: P[k2] for k2 in ("title_hanja", "title_ko", "segments", "commentary", "terms")}), ensure_ascii=False, indent=2), encoding="utf-8")
            c["file"] = fn
            print(f"  [reparse {c['n']}] {c['section'][:24]:24s} {c['status']:14s} {len(P['segments'])}구절 {('; '.join(issues) or '검사 통과')[:70]}", flush=True)
        write_progress(out_dir, dict(ko=ko, hanja=hanja), state, total)
        return 0
    write_progress(out_dir, dict(ko=ko, hanja=hanja), state, total)
    print(f"[BOOK p{pass_no}] {ko}: 청크 {total}개 (남은 {len(todo)}) → {out_dir}", flush=True)
    if args.limit:
        todo = todo[:args.limit]
    if args.dry_run:
        return len(todo)
    # 번역 누적 파일은 완료 시 다시 묶음
    def work(c):
        tag = f"c{c['n']:04d}"
        prompt = PROMPT.format(hanja=hanja, edition=edition, section=c["section"], text=c["text"])
        runner = run_api if args.mode == "api" else run_hermes
        ans, secs, status = runner(prompt, workdir, args.model, args.reasoning, tag)
        if ans is None or "===END===" not in ans:
            # 1회 재시도 (reasoning 한 단계 올림)
            ans2, secs2, status2 = runner(prompt, workdir, args.model, "low" if args.reasoning in ("none", "minimal") else args.reasoning, tag + "_retry")
            if ans2 and (ans is None or len(ans2) > len(ans)):
                ans, secs, status = ans2, secs + secs2, status2
        c["secs"], c["status_run"] = secs, status
        if (ans is None or "===END===" not in ans) and getattr(args, "split_failed", False) and len(c["text"]) > 1200:
            merged = split_translate(c, runner, workdir, args, hanja, edition)
            if merged:
                ans = merged; c["split"] = True; c["ans"] = merged
        if ans is None or "===END===" not in ans:
            with _lock:
                c["status"] = "실패"; c["issues"] = [f"출력 없음/잘림 ({status})"]
                crash = secs < 40
                _crash["streak"] = _crash["streak"] + 1 if crash else 0
                streak = _crash["streak"]
            if streak >= 3:
                print(f"  [일시정지] 연속 크래시 {streak}건 — 120초 쉬고 계속", flush=True)
                time.sleep(120)
            return c
        P, ok, issues = validate(ans, c["text"])
        if not ok and any(k in " ".join(issues) for k in ("포함률", "누락", "불일치")):
            emph = prompt + f"\n\n[주의] 위 원문은 {len(c['text'])}자입니다. 생략하지 말고 모든 문장을 빠짐없이 구절로 나누어 번역하시오. 원문 구절은 원문에서 글자 그대로 복사하시오.\n"
            ans2, secs2, status2 = runner(emph, workdir, args.model, "low" if args.reasoning == "none" else args.reasoning, tag + "_emph")
            if ans2 and "===END===" in ans2:
                P2, ok2, issues2 = validate(ans2, c["text"])
                if P2["stats"]["coverage"] > P.get("stats", {}).get("coverage", 0) or (ok2 and not ok):
                    ans, P, ok, issues, secs = ans2, P2, ok2, issues2, secs + secs2
                    c["retried"] = True
        with _lock:
            c["status"] = "done" if ok else "done(검수 필요)"
            c["issues"] = issues; c["stats"] = P["stats"]
        return c
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(work, c) for c in todo]
        for i, fut in enumerate(as_completed(futs), 1):
            c = fut.result()
            with _lock:
                # 결과 파일 저장
                if c.get("ans"):
                    ans = c["ans"]
                    (workdir / f"c{c['n']:04d}_split.raw.txt").write_text("☤ Hermes\n" + ans, encoding="utf-8")
                    P = parse_answer(ans)
                else:
                    raw = (workdir / (f"c{c['n']:04d}_emph.raw.txt" if c.get("retried") else f"c{c['n']:04d}.raw.txt"))
                    if not raw.exists():
                        raw = (workdir / f"c{c['n']:04d}.raw.txt")
                    if raw.exists():
                        clean = ANSI.sub("", raw.read_text(encoding="utf-8", errors="ignore"))
                        k = clean.rfind("☤ Hermes"); ans = clean[k + len("☤ Hermes"):].strip() if k >= 0 else clean.strip()
                    else:
                        ans = ""
                    P = parse_answer(ans)
                kt = short_title(P["title_ko"], c["section"])
                fn = f"{c['n']:03d}_{safe(kt)}.md"
                for old in out_dir.glob(f"{c['n']:03d}_*.md"):
                    if old.name != fn:
                        old.unlink()
                (out_dir / fn).write_text(render_md(ko, hanja, edition, c["section"], P), encoding="utf-8")
                (out_dir / "chunks" / f"{c['n']:04d}.json").write_text(json.dumps(dict(section=c["section"], source_chars=c["chars"], file=fn, **{k: P[k] for k in ("title_hanja", "title_ko", "segments", "commentary", "terms")}), ensure_ascii=False, indent=2), encoding="utf-8")
                c["file"] = fn
                write_progress(out_dir, dict(ko=ko, hanja=hanja), state, total)
            print(f"  [{i}/{len(todo)}] {c['section'][:30]:30s} {c['status']:14s} {c.get('secs', 0):5.0f}s  {(c.get('stats') or {}).get('segments', '')}구절  {('; '.join(c.get('issues', [])) or '검사 통과')[:80]}", flush=True)
    write_progress(out_dir, dict(ko=ko, hanja=hanja), state, total)
    return sum(1 for c in state["chunks"] if c.get("status") != "done")


def split_translate(c, runner, workdir, args, hanja, edition):
    """실패(출력 잘림)한 긴 청크를 2~4조각으로 나눠 번역하고 답변을 하나로 합친다. (검증은 전체 청크 원문으로 그대로 수행)"""
    text = c["text"]; K = max(2, min(6, -(-len(text) // 900)))   # 조각당 900자 이하 → 출력 잘림·한도 회피
    cuts = [m.end() for m in re.finditer(r"[也矣焉哉乎耶。\n]|(?<=[也矣焉哉乎耶])", text)]
    target = len(text) / K; bounds = [0]
    for k in range(1, K):
        want = int(target * k)
        cand = [x for x in cuts if x > bounds[-1] + 200]
        if not cand: return None
        bounds.append(min(cand, key=lambda x: abs(x - want)))
    bounds.append(len(text))
    parts = [text[bounds[i]:bounds[i + 1]].strip() for i in range(K)]
    parts = [p for p in parts if p]
    if len(parts) < 2: return None
    outs = []
    for i, p in enumerate(parts, 1):
        sec = f"{c['section']} (분할 {i}/{len(parts)})"
        prompt = PROMPT.format(hanja=hanja, edition=edition, section=sec, text=p)
        ans, secs, status = runner(prompt, workdir, args.model, args.reasoning, f"c{c['n']:04d}_p{i}")
        if ans is None or "===END===" not in ans:
            time.sleep(45)                                   # 빈 출력(한도) 대비 대기 후 재시도
            ans, secs2, status = runner(prompt, workdir, args.model, "low", f"c{c['n']:04d}_p{i}r")
        if ans is None or "===END===" not in ans:
            time.sleep(60)
            ans, secs3, status = runner(prompt, workdir, args.model, "low", f"c{c['n']:04d}_p{i}r2")
        if ans is None or "===END===" not in ans:
            print(f"    [split] {c['n']:04d} 조각 {i}/{len(parts)} 실패 ({status})", flush=True)
            return None
        outs.append(ans)
    # 합치기: 1번 머리(제목·출처) + 모든 구절(번호 재부여) + 마지막 해설·용어
    head, segs, tail = [], [], []
    for i, a in enumerate(outs):
        body = a.split("===END===")[0]
        lines = body.split("\n")
        in_seg = False; t = []
        for ln in lines:
            if ln.startswith("#### 구절"):
                in_seg = True
            if ln.startswith("- 해설:") or ln.startswith("- 핵심 용어:"):
                in_seg = False; t.append(ln); continue
            if in_seg:
                segs.append(ln)
            elif i == 0 and not in_seg and not t:
                head.append(ln)
        tail = t or tail
    n = [0]
    def renum(ln):
        if ln.startswith("#### 구절"):
            n[0] += 1; return f"#### 구절 {n[0]}"
        return ln
    return "\n".join(head + [renum(x) for x in segs] + tail) + "\n===END==="


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--books", nargs="*", default=None, help="slug 목록 (없으면 전체, 우선순위 순)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--passes", type=int, default=3, help="실패·검수 청크를 다시 시도하는 패스 수")
    ap.add_argument("--model", default="glm-5.4")
    ap.add_argument("--reasoning", default="minimal")
    ap.add_argument("--mode", choices=["hermes", "api"], default="hermes", help="api = Z.ai 일반 API 직접 호출(.env ZAI_API_KEY)")
    ap.add_argument("--check-api", action="store_true", help="키·연결만 확인(키는 출력하지 않음)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--reparse", action="store_true", help="raw 로그에서 파싱·검증·저장만 다시")
    ap.add_argument("--redo-review", action="store_true", help="검수 필요(생략·불일치) 청크만 다시 번역")
    ap.add_argument("--limit", type=int, default=0, help="이번 실행에서 처리할 최대 청크 수 (0=제한 없음)")
    ap.add_argument("--split-failed", action="store_true", help="출력이 잘린 긴 청크를 2~4조각으로 나눠 번역해 합친다")
    ap.add_argument("--only-failed", action="store_true", help="이전 실행에서 '실패'였던 청크만 다시 시도(검수 필요 청크는 건드리지 않음)")
    args = ap.parse_args()
    workdir_root = PROJ / "logs" / "translate"; workdir_root.mkdir(parents=True, exist_ok=True)
    if args.check_api:
        print(check_api(args.model)); return
    if args.mode == "api" and not load_api_key():
        print("중단: .env 의 ZAI_API_KEY 가 비어 있습니다(*** 자리에 키를 넣어 주세요)."); return
    for pass_no in range(1, args.passes + 1):
        remaining = 0
        for book in BOOKS:
            if args.books and book[1] not in args.books:
                continue
            remaining += process_book(book, args, workdir_root, pass_no)
        print(f"[PASS {pass_no}] 남은 청크 {remaining}", flush=True)
        if remaining == 0 or args.dry_run or args.reparse:
            break
        time.sleep(60)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
