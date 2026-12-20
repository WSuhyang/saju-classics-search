"""색인·질의 공통 규칙 — 정규화(norm), 동의어(SYNONYMS), FTS5 MATCH 구성(build_match).
CLI(search.py)·사이트(server.py)·색인기(build_index.py)가 같은 함수를 쓴다(생산자와 검증자가 같은 정규화를 보게).
"""
import json
import re
import sys
from pathlib import Path

PROJ = Path(__file__).resolve().parents[2]
IDX = PROJ / "index"
sys.path.insert(0, str(PROJ / "src/translate"))
import translate_pipeline as tp  # noqa: E402

HAN = re.compile(r"^[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+$")
HAN_ANY = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
HANGUL = re.compile(r"[\uac00-\ud7af]")
TERM = re.compile(r"([\u3400-\u9fff]{1,6})\(([\uac00-\ud7af]{1,8})\)")

# 간체 → 번체(opencc, 프로젝트 .venv). 없으면 생략하고 경고 한 번.
try:
    import opencc  # type: ignore
    _S2T = opencc.OpenCC("s2t").convert
except Exception:  # pragma: no cover
    _S2T = None
    print("[경고] opencc 없음 — 간체·번체 통일 생략 (.venv/Scripts/python.exe로 실행하세요)", file=sys.stderr)

# 번체권 내 이형 글자(간체 변환으로 안 묶이는 것) — 비교용 통일
VARIANTS2_TABLE = {"煞": "殺", "淸": "清", "兇": "凶", "竜": "龍", "歛": "斂", "却": "卻", "勦": "剿", "眞": "真", "爲": "為",
                   "隂": "陰", "旣": "既", "卽": "即", "逺": "遠", "靑": "青", "剏": "創", "凢": "凡", "凣": "凡", "髙": "高",
                   "敎": "教", "栢": "柏", "鷄": "雞", "竒": "奇", "踈": "疏", "刼": "劫", "専": "專", "聡": "聰", "眀": "明",
                   "処": "處", "済": "濟", "険": "險", "絶": "絕", "寿": "壽", "礼": "禮", "広": "廣", "実": "實", "変": "變",
                   "様": "樣", "経": "経", "権": "權", "帰": "歸", "恵": "惠", "掲": "揭", "採": "採", "毎": "每", "万": "萬"}
VARIANTS2 = str.maketrans(VARIANTS2_TABLE)


def norm(t: str) -> str:
    """한자만 → 이체자 통일 → 간체→번체 → 번체권 이형 통일."""
    h = tp.norm_han(t)
    if _S2T:
        h = _S2T(h)
    return h.translate(VARIANTS2)


def spaced(han_text: str) -> str:
    return " ".join(HAN_ANY.findall(han_text))


# 동의어 묶음(같은 뜻으로 섞어 쓰는 것) — 질의 확장용
SYNONYMS = [
    ["羊刃", "陽刃", "擎羊"], ["偏官", "七殺", "七煞", "偏官七殺"], ["偏印", "梟神", "倒食", "梟印"],
    ["劫財", "劫刃", "敗財", "劫財"], ["臨官", "建祿", "祿"], ["墓", "墓庫", "庫"], ["沐浴", "敗", "桃花"],
    ["咸池", "桃花", "桃花煞", "咸池煞"], ["驛馬", "驛馬煞"], ["亡神", "亡神煞"], ["劫殺", "劫煞"], ["空亡", "空亡"],
    ["天乙貴人", "天乙", "貴人"], ["魁罡", "魁罡煞"], ["三奇", "三奇貴人"], ["華蓋", "華蓋煞"],
    ["用神", "用神"], ["喜神", "喜忌", "喜神"], ["忌神", "忌神"], ["格局", "格", "格局"], ["從格", "從格", "從象"], ["化氣", "化象", "化氣"],
    ["調候", "調候"], ["傷官", "傷官"], ["食神", "食神", "壽星"], ["正官", "官星"], ["正財", "財星"], ["偏財", "偏財"],
    ["建祿", "建祿", "祿"], ["帝旺", "帝旺"], ["長生", "長生"], ["月令", "月令", "提綱"], ["提綱", "提綱", "月令"],
    ["正印", "印綬", "正印"], ["偏印", "梟神"], ["比肩", "比肩"], ["飛天祿馬", "飛天祿馬"], ["六乙鼠貴", "六乙鼠貴"],
    ["刑", "三刑"], ["沖", "六沖"], ["合", "六合", "三合"], ["害", "六害"], ["破", "六破"],
    ["納音", "納音"], ["命宮", "命宮"], ["胎元", "胎元"], ["大運", "運"], ["流年", "歲運"], ["日主", "日干", "日元", "日主"],
]
SYN_INDEX = {}
for grp in SYNONYMS:
    for w in grp:
        SYN_INDEX.setdefault(norm(w), set()).update(norm(x) for x in grp if len(x) >= 2)

# 자주 쓰는 한국 명리 용어(번역 산출물 용어 목록에 없을 때를 위한 시드)
SEED_TERMS = {
    "正官": "정관", "偏官": "편관", "七殺": "칠살", "正印": "정인", "偏印": "편인", "正財": "정재", "偏財": "편재",
    "傷官": "상관", "食神": "식신", "比肩": "비견", "劫財": "겁재", "羊刃": "양인", "建祿": "건록", "用神": "용신",
    "忌神": "기신", "喜神": "희신", "格局": "격국", "月令": "월령", "提綱": "제강", "長生": "장생", "沐浴": "목욕",
    "冠帶": "관대", "臨官": "임관", "帝旺": "제왕", "衰": "쇠", "病": "병", "死": "사", "墓": "묘", "絶": "절",
    "胎": "태", "養": "양", "空亡": "공망", "驛馬": "역마", "桃花": "도화", "咸池": "함지", "華蓋": "화개",
    "天乙貴人": "천을귀인", "文昌": "문창", "祿": "록", "刑": "형", "沖": "충", "合": "합",
    "會": "회", "害": "해", "破": "파", "三奇": "삼기", "魁罡": "귀강", "從格": "종격", "化氣": "화기",
    "調候": "조후", "通根": "통근", "透干": "투간", "十干": "십간", "十二支": "십이지", "五行": "오행",
    "陰陽": "음양", "納音": "납음", "胎元": "태원", "命宮": "명궁", "大運": "대운", "流年": "유년", "小運": "소운",
    "日主": "일주", "日干": "일간", "日元": "일원", "梟神": "효신", "倒食": "도식", "墓庫": "묘고", "庫": "고",
    "擎羊": "경양", "陀羅": "타라", "祿存": "녹존", "天馬": "천마", "紅鸞": "홍란", "天喜": "천희",
}


def load_terms() -> dict:
    p = IDX / "terms.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def expand(word: str, terms: dict) -> list[tuple[str, str]]:
    """[(열, 구절)] — 열: 'src'(한자 phrase) / 'ko'(한글 phrase). 입력 word는 이미 norm 적용 전이라도 됨."""
    out = []
    if HAN.match(word):
        w = norm(word)
        out.append(("src", spaced(w)))
        for syn in sorted(SYN_INDEX.get(w, ())):
            if syn != w:
                out.append(("src", spaced(syn)))
        for h, reads in terms.items():
            if w in h or any(syn in h for syn in SYN_INDEX.get(w, ()) if len(syn) >= 2):
                for r in reads:
                    out.append(("ko", r))
        for syn in SYN_INDEX.get(w, ()):
            for r in terms.get(syn, [])[:2]:
                out.append(("ko", r))
    else:
        out.append(("ko", word))
        for h, reads in terms.items():
            if word in reads:
                out.append(("src", spaced(h)))
        # 동의어: 이 한글이 가리키는 한자들의 묶음까지
        for h, reads in terms.items():
            if word in reads:
                for syn in sorted(SYN_INDEX.get(norm(h), ())):
                    out.append(("src", spaced(syn)))
    seen = set(); res = []
    for x in out:
        if x not in seen and x[1].strip():
            seen.add(x); res.append(x)
    return res


def build_match(query: str, terms: dict, raw: bool = False):
    """FTS5 MATCH 식. raw=True면 확장 없이 입력만(비교 평가용)."""
    words = [w for w in re.split(r"\s+", query.strip()) if w]
    clauses = []
    for w in words:
        if raw:
            alts = [f'src_tokens:"{spaced(norm(w))}"'] if HAN.match(w) else [f'(trans:"{w}" OR terms:"{w}")']
        else:
            alts = []
            for col, phrase in expand(w, terms):
                if col == "src":
                    if len(phrase.replace(" ", "")) < 2 and not HAN.match(w):
                        continue
                    alts.append(f'src_tokens:"{phrase}"')
                else:
                    alts.append(f'(trans:"{phrase}" OR terms:"{phrase}")')
        clauses.append("(" + " OR ".join(alts) + ")")
    return " AND ".join(clauses), words
