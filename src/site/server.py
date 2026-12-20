"""사주고전 검색 사이트 — 표준 라이브러리만 쓰는 로컬 서버(HTTP) + JSON API.

  .venv/Scripts/python.exe src/site/server.py            # http://127.0.0.1:8765
  python src/site/server.py --port 9000 --no-browser

API
  GET /api/meta                       색인 정보(구절 수·책 수·갱신·설정)
  GET /api/books                      분야별 책 목록(시대·연대·저자·판본·구절 수)
  GET /api/sections?book=<slug>       책의 절(청크) 목록
  GET /api/chunk?book=<slug>&chunk=<n> 청크 전체 구절(RAG 컨텍스트 용도) + 해설·용어
  GET /api/search?q=&field=&era=&book=&k=&offset=   검색(질의 확장은 query.py와 동일 규칙)
정적: / → static/index.html, /static/* → static/ 폴더
"""
import argparse
import json
import sqlite3
import sys
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PROJ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJ / "src/index"))
from query import IDX, build_match, load_terms  # noqa: E402

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
CFG = json.loads((HERE / "site_config.json").read_text(encoding="utf-8")) if (HERE / "site_config.json").exists() else {}
TERMS = load_terms()
DB = IDX / "segments.sqlite"


def db():
    con = sqlite3.connect(DB, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con


CON = db()
LOCK = threading.Lock()


def meta():
    m = {r["key"]: r["value"] for r in CON.execute("SELECT key, value FROM meta")}
    m.update(title=CFG.get("title", "사주고전 검색"), subtitle=CFG.get("subtitle", ""), report_email=CFG.get("report_email", ""),
             allow_local_paths=bool(CFG.get("allow_local_paths", False)), eras=sorted({r[0] for r in CON.execute("SELECT DISTINCT era FROM books") if r[0]}))
    return m


def books():
    out = {}
    for r in CON.execute("SELECT * FROM books ORDER BY field, era, book_ko"):
        d = dict(r)
        out.setdefault(d["field_ko"], []).append(d)
    return out


def sections(slug):
    rows = CON.execute("""SELECT chunk, MIN(section) AS section, COUNT(*) AS n, MIN(file) AS file
                          FROM segments WHERE book=? GROUP BY chunk ORDER BY chunk""", (slug,)).fetchall()
    return [dict(r) for r in rows]


def chunk(slug, n):
    rows = CON.execute("SELECT * FROM segments WHERE book=? AND chunk=? ORDER BY seg", (slug, n)).fetchall()
    if not rows:
        return None
    b = CON.execute("SELECT * FROM books WHERE slug=?", (slug,)).fetchone()
    return dict(book=dict(b) if b else {}, chunk=n, section=rows[0]["section"], file=rows[0]["file"], segments=[dict(r) for r in rows])


def context(seg_id):
    r = CON.execute("SELECT * FROM segments WHERE id=?", (seg_id,)).fetchone()
    if not r:
        return None
    d = chunk(r["book"], r["chunk"])
    d["focus"] = seg_id
    return d


def search(q, field="", era="", book="", k=20, offset=0, raw=False, topic=""):
    t0 = time.time()
    if q.strip() in ("", "*"):                           # 주제만 보기
        if not topic:
            return dict(q=q, match="", total=0, offset=offset, took_ms=0, results=[])
        match, words = f'terms:"T{topic}"', []
    else:
        match, words = build_match(q, TERMS, raw=raw)
        if topic:
            match += f' AND terms:"T{topic}"'
    where = ["fts MATCH ?"]; params = [match]
    if field:
        where.append("s.field = ?"); params.append(field)
    if era:
        where.append("s.era LIKE ?"); params.append(f"%{era}%")
    if book:
        where.append("(s.book = ? OR s.book_ko = ?)"); params += [book, book]
    w = " AND ".join(where)
    with LOCK:
        total = CON.execute(f"SELECT COUNT(*) FROM fts JOIN segments s ON s.id = fts.rowid WHERE {w}", params).fetchone()[0]
        rows = CON.execute(f"""SELECT s.id, s.field, s.field_ko, s.book, s.book_ko, s.book_hanja, s.era, s.section, s.chunk, s.seg, s.status, s.src, s.trans, s.note,
                                     bm25(fts, 1.0, 0.6, 2.0, 0.3) AS score
                              FROM fts JOIN segments s ON s.id = fts.rowid WHERE {w}
                              ORDER BY CASE WHEN s.status='done' THEN 0 ELSE 1 END, score LIMIT ? OFFSET ?""",
                           params + [k, offset]).fetchall()
    return dict(q=q, match=match, total=total, offset=offset, took_ms=int((time.time() - t0) * 1000),
                results=[{k_: r[k_] for k_ in r.keys()} for r in rows])


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(STATIC), **kw)

    def log_message(self, fmt, *args):  # 조용히
        if "/api/" in (args[0] if args else ""):
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    def _json(self, obj, status=HTTPStatus.OK):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        g = lambda k, d="": (qs.get(k, [d])[0]).strip()
        if u.path == "/api/meta":
            return self._json(meta())
        if u.path == "/api/books":
            return self._json(books())
        if u.path == "/api/sections":
            return self._json(sections(g("book")))
        if u.path == "/api/chunk":
            d = chunk(g("book"), int(g("chunk", "0")))
            return self._json(d) if d else self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
        if u.path == "/api/context":
            d = context(int(g("id", "-1")))
            return self._json(d) if d else self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
        if u.path == "/api/search":
            q = g("q")
            if not q:
                return self._json({"error": "q required"}, HTTPStatus.BAD_REQUEST)
            return self._json(search(q, g("field"), g("era"), g("book"), int(g("k", "20")), int(g("offset", "0")), g("raw") == "1", g("topic")))
        if u.path == "/api/topics":
            return self._json(json.loads((IDX / "topics.json").read_text(encoding="utf-8")) if (IDX / "topics.json").exists() else [])
        if u.path == "/" or u.path == "/index.html" or u.path == "/server_index.html":
            self.path = "/server_index.html"
        if u.path.startswith("/data/"):                      # 정적 빌드(dist)를 /data/ 아래에도 제공
            dist = (PROJ / "dist")
            if dist.exists():
                rel = u.path[len("/data/"):]
                p = (dist / rel).resolve()
                if str(p).startswith(str(dist.resolve())) and p.is_file():
                    return self._send_file(p)
        return super().do_GET()

    def _send_file(self, p: Path):
        ctype = "application/json; charset=utf-8" if p.suffix == ".json" else ("text/javascript; charset=utf-8" if p.suffix == ".js" else "text/css; charset=utf-8")
        body = p.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(CFG.get("port", 8765)))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    if not DB.exists():
        sys.exit("색인이 없습니다 — 먼저 .venv/Scripts/python.exe src/index/build_index.py")
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    url = f"http://{a.host}:{a.port}/"
    m = meta()
    print(f"[사주고전 검색] {url}  · 구절 {int(m.get('segments', 0)):,} · 책 {m.get('books')} · 갱신 {m.get('built')}  (Ctrl+C로 종료)", flush=True)
    if not a.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
