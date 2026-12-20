"""GitHub Pages 배포 — dist(정적 사이트)를 저장소 docs/에 넣고 push, Pages 빌드 상태 확인.

  .venv/Scripts/python.exe src/site/deploy.py --create      # 최초: 저장소 생성 + push + Pages 켜기
  .venv/Scripts/python.exe src/site/deploy.py               # 이후: 빌드 → 동기화 → commit → push → 빌드 확인
저장소: WSuhyang/saju-classics-search (공개). docs/ = 사이트, src/ = 코드(참조용), 원문·번역 원본은 로컬에만 둔다.
"""
import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parents[2]
DIST = PROJ / "dist"
REPO = PROJ.parent / "saju-classics-search"
OWNER, NAME = "WSuhyang", "saju-classics-search"

README = """# 사주고전 검색 (saju-classics-search)

사주명리(명리)·자미두수·육효 고전 **27권**의 원문(한문)과 한국어 번역 **98,000구절**을 통합 검색하는 정적 사이트입니다.
→ **https://wsuhyang.github.io/saju-classics-search/**

## 검색
- 한글·한자·간체 어느 표기든: `양인` = `羊刃` = `陽刃` = `擎羊`, `七杀` = `七殺` = `칠살` (간체→번체 통일 + 동의어 확장)
- 여러 단어는 공백(AND), 분야·시대(한·당·송·명·청·민국)·책 필터, "절 전체 보기"로 앞뒤 문맥, 책 둘러보기, 공유 링크
- 오류 제보: 각 결과 아래 버튼(메일) — 번역은 AI(GLM) 초안 + 사람 검수 단계라 틀린 곳을 알려 주시면 고칩니다.

## 데이터와 권리
- **원문**: 퍼블릭 도메인 고전 — 위키문헌(四庫全書本 등), 규장각·대영도서관 스캔 OCR(應天歌·三車一覽·星平會海), 殆知閣 텍스트.
- **번역**: GLM 초안을 사람이 검수한 것으로, 검수가 진행 중입니다(AI 초안 표시). 번역물의 권리는 사이트 운영자에게 있습니다.
- 책 목록·시대·저자는 사이트 안 "책 둘러보기"에 있습니다.

## 구조
- `docs/` — GitHub Pages에 올라가는 정적 사이트(`index.html`, `app.js`, `idx/` 역색인 샤드, `segs/` 구절 저장, `books.json`, `terms.json`, `norm.json`)
- `src/` — 색인·검색·빌드 코드(로컬 데이터 경로는 포함하지 않음). 로컬에서 `.venv`에 `opencc-python-reimplemented`, `tzdata` 필요.
  - `src/index/build_index.py` → SQLite FTS5 색인(로컬 서버용) · `src/site/build_static.py` → `docs/` 정적 번들 · `src/site/server.py` → 로컬 검색 서버
- 원문·번역 원본(책 폴더 `NNN_제목.md`)은 로컬에 두고 사이트 번들에만 포함됩니다.

## 로컬에서
```
python -m http.server 8766 -d docs     # 정적 사이트 미리 보기
```
"""


def sh(cmd, cwd=None, check=True):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="ignore")
    if check and r.returncode != 0:
        sys.exit(f"[FAIL] {' '.join(cmd)}\n{r.stdout}\n{r.stderr}")
    return r.stdout.strip()


def sync(src: Path, dst: Path):
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--create", action="store_true", help="저장소가 없으면 만든다")
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--msg", default="rebuild site")
    a = ap.parse_args()
    if not a.no_build:
        sh([sys.executable, str(PROJ / "src/site/build_static.py")])
    REPO.mkdir(exist_ok=True)
    sync(DIST, REPO / "docs")
    (REPO / "src").mkdir(exist_ok=True)
    for d in ("index", "site"):
        sync(PROJ / "src" / d, REPO / "src" / d)
    for p in (REPO / "src").rglob("*"):
        if p.is_file() and (p.name.startswith("server_index") or p.suffix in (".pyc",)):
            p.unlink()
    shutil.copy(PROJ / "src/translate/translate_pipeline.py", REPO / "src/translate_pipeline.py")
    (REPO / "README.md").write_text(README, encoding="utf-8")
    (REPO / ".gitignore").write_text(".env\n__pycache__/\n.venv/\n*.sqlite\n*.sqlite-journal\n*.log\n", encoding="utf-8")
    (REPO / ".nojekyll").write_text("", encoding="utf-8")     # _* 디렉터리·점파일 처리 방지
    if not (REPO / ".git").exists():
        sh(["git", "init", "-b", "main"], cwd=REPO)
        sh(["git", "config", "user.name", "WSuhyang"], cwd=REPO)
        sh(["git", "config", "user.email", "suhyang730@gmail.com"], cwd=REPO)
    sh(["git", "add", "-A"], cwd=REPO)
    sh(["git", "commit", "--allow-empty", "-m", a.msg], cwd=REPO)
    remotes = sh(["git", "remote"], cwd=REPO)
    if "origin" not in remotes.split():
        if not a.create:
            sys.exit("[FAIL] origin 없음 — --create 로 실행하세요")
        sh(["gh", "repo", "create", f"{OWNER}/{NAME}", "--public", "--source", str(REPO), "--remote", "origin",
            "--description", "사주명리·자미두수·육효 고전 27권 원문·번역 통합 검색 (정적 사이트)", "--push"], cwd=REPO)
    else:
        sh(["git", "push", "-u", "origin", "main"], cwd=REPO)
    # Pages 켜기(이미 켜져 있으면 무시)
    r = subprocess.run(["gh", "api", "-X", "POST", f"repos/{OWNER}/{NAME}/pages", "-f", "build_type=legacy",
                        "-f", "source[branch]=main", "-f", "source[path]=/docs"], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0 and "already" not in (r.stderr + r.stdout):
        print("[pages]", (r.stderr or r.stdout).strip()[:200])
    # 첫 Pages 빌드 완료까지 대기(최대 10분)
    for _ in range(60):
        b = subprocess.run(["gh", "api", f"repos/{OWNER}/{NAME}/pages/builds/latest"], capture_output=True, text=True, encoding="utf-8")
        if b.returncode == 0:
            d = json.loads(b.stdout)
            if d.get("status") == "built":
                print(f"[OK] Pages 빌드 완료 · commit {d.get('commit', '')[:7]} → https://{OWNER.lower()}.github.io/{NAME}/")
                return
            if d.get("status") == "errored":
                sys.exit(f"[FAIL] Pages 빌드 오류: {d.get('error', {}).get('message')}")
        time.sleep(10)
    print("[대기] Pages 빌드가 아직 끝나지 않음 — https://github.com/%s/%s/pages 에서 확인" % (OWNER, NAME))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
