/* 사주고전 검색 — 정적(브라우저) 엔진. 서버 없음: 샤드 역색인(idx/*.json) + 구절 파일(segs/*.json)을 fetch해 교집합. */
let META = {}, BOOKS = {}, TERMS = {}, SYN = [], NORM = { s2t: {}, variants: {} }, MANIFEST = null, BASE = "";
const shardCache = new Map(), segCache = new Map(), secCache = new Map();
const state = { q: "", field: "", era: "", book: "", shown: 0, cands: [], took: 0, plan: "" };
const $ = id => document.getElementById(id);
const esc = s => (s || "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const HAN_ALL = /[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/g, HAN_ONLY = /^[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+$/, HANGUL = /[\uac00-\ud7af]+/g;

function fnv(token) { let h = 0x811C9DC5; for (const b of new TextEncoder().encode(token)) h = Math.imul(h ^ b, 0x01000193) >>> 0; return h % META.shards; }
function getJSON(p) { if (!shardCache.has(p)) shardCache.set(p, fetch(BASE + p).then(r => { if (!r.ok) throw new Error(p + " " + r.status); return r.json(); })); return shardCache.get(p); }
function normHan(t) { let h = (t.match(HAN_ALL) || []).join(""); let o = ""; for (const ch of h) { let c = NORM.variants[ch] || ch; c = NORM.s2t[c] || c; c = NORM.variants[c] || c; o += c; } return o; }
function koTokens(run) { const out = [run]; for (const L of [2, 3, 4]) if (run.length > L) out.push(run.slice(0, L)); return out; }

/* 질의 확장: 한글 어절 → 용어 사전·동의어 한자 / 한자 → 동의어·한글 읽기. 서버 쪽 query.expand와 같은 논리. */
function expand(word) {
  const alts = [];   // {han:[...phrase], ko:[...]}
  if (HAN_ONLY.test(word)) {
    const w = normHan(word);
    const hans = new Set([w]);
    for (const g of SYN) if (g.includes(w)) g.forEach(x => { if (x.length >= 2) hans.add(x); });
    const kos = new Set();
    for (const [h, reads] of Object.entries(TERMS)) {
      if ([...hans].some(x => x && (h.includes(x) || x.includes(h)))) reads.forEach(r => kos.add(r));
    }
    for (const h of hans) (TERMS[h] || []).slice(0, 2).forEach(r => kos.add(r));
    alts.push({ han: [...hans], ko: [...kos] });
  } else {
    const hans = new Set();
    for (const [h, reads] of Object.entries(TERMS)) if (reads.includes(word)) { const n = normHan(h); if (n.length >= 2) hans.add(n); for (const g of SYN) if (g.includes(normHan(h))) g.forEach(x => { if (x.length >= 2) hans.add(x); }); }
    alts.push({ han: [...hans], ko: [word] });
  }
  return alts[0];
}
function tokensFor(alt) {
  const toks = [];
  for (const h of alt.han) { if (h.length === 1) toks.push(h); else for (let i = 0; i < h.length - 1; i++) toks.push(h.substr(i, 2)); }
  for (const k of alt.ko) toks.push(k);
  return toks;
}
async function postings(token) {
  const sh = await getJSON(`idx/${fnv(token)}.json`);
  const d = sh[token]; if (!d) return [];
  const out = [d[0]]; for (let i = 1; i < d.length; i++) out.push(out[i - 1] + d[i]);   // 델타 복원
  return out;
}
function intersect(a, b) { const s = new Set(a); return b.filter(x => s.has(x)); }
function unionAll(lists) { const s = new Set(); lists.forEach(l => l.forEach(x => s.add(x))); return [...s]; }

async function search(q) {
  const t0 = performance.now();
  const words = q.split(/\s+/).filter(Boolean);
  let overall = null; const plan = [];
  for (const w of words) {
    const alt = expand(w);
    const byHan = [];
    for (const h of alt.han) {                           // 한자 phrase: 모든 바이그램 교집합
      const t = h.length === 1 ? [h] : Array.from({ length: h.length - 1 }, (_, i) => h.substr(i, 2));
      const posts = await Promise.all(t.map(postings));
      byHan.push(posts.reduce(intersect, posts[0]));
    }
    const koPosts = await Promise.all(alt.ko.map(k => postings(k)));
    const wordSet = unionAll([...byHan, ...koPosts]);
    plan.push(`${w}→{한자 ${alt.han.join("/") || "-"} · 한글 ${alt.ko.slice(0, 3).join("/") || "-"} ${wordSet.length}건}`);
    overall = overall === null ? wordSet : intersect(overall, wordSet);
    if (overall.length === 0) break;
  }
  if (state.topic) {                                     // 주제 필터 = 주제 토큰(T<id>)의 역색인과 교집합
    const tp = await postings("T" + state.topic);
    overall = overall === null ? tp : intersect(overall, tp);
    plan.push(`주제:${state.topic} ${tp.length}건`);
  }
  state.cands = overall || []; state.took = Math.round(performance.now() - t0); state.plan = plan.join(" · "); state.shown = 0;
  return state.cands.length;
}
function fileFor(id) { return MANIFEST.ranges.find(r => id >= r[0] && id <= r[1]); }
async function segsFor(ids) {
  const files = new Set(ids.map(fileFor).filter(Boolean).map(r => r[2]));
  await Promise.all([...files].map(f => getJSON(f)));
  const out = new Map();
  for (const f of files) for (const s of await getJSON(f)) if (ids.includes(s[0])) out.set(s[0], s);
  return out;
}
function segMeta(book, chunk) { return (secCache.get(book) || []).find(s => s.chunk === chunk); }
async function loadSections(book) { if (!secCache.has(book)) secCache.set(book, await getJSON(`sections/${book}.json`)); return secCache.get(book); }
function bookBySlug(slug) { for (const v of Object.values(BOOKS)) { const b = v.find(x => x.slug === slug); if (b) return b; } return null; }

async function run() {
  if (!state.q && !state.topic) return showHome();
  $("results").innerHTML = '<div class="empty">검색 중…</div>';
  await search(state.q || "");
  const filtered = [];
  for (const id of state.cands) {                         // 필터(분야·시대·책)는 구절의 책 정보로
    const f = fileFor(id); if (!f) continue;
    const b = bookBySlug(f[3]); if (!b) continue;
    if (state.field && b.field !== state.field) continue;
    if (state.era && !(b.era || "").includes(state.era)) continue;
    if (state.book && b.slug !== state.book) continue;
    filtered.push(id);
  }
  state.total = filtered.length; state.cands = filtered.slice(0, 400);
  // 가벼운 순위(상위 60건만 구절 파일을 읽음 — 전송량 한계): 번역문에 질의 어절이 그대로 들어간 것 우선, 원문이 짧은(용어 중심) 구절 우선
  if (state.cands.length) {
    const words = state.q.split(/\s+/).filter(Boolean);
    const probe = state.cands.slice(0, 60); const segs = await segsFor(probe);
    const kw = words.filter(w => /[\uac00-\ud7af]/.test(w));
    probe.sort((a, b) => { const sa = segs.get(a), sb = segs.get(b); if (!sa || !sb) return 0; const ra = kw.some(k => sa[5].includes(k)) ? 1 : 0, rb = kw.some(k => sb[5].includes(k)) ? 1 : 0; if (ra !== rb) return rb - ra; return sa[4].length - sb[4].length; });
    state.cands = probe.concat(state.cands.slice(60));
  }
  await renderPage();
}
async function renderPage() {
  const ids = state.cands.slice(state.shown, state.shown + 20); state.shown += ids.length;
  const segs = await segsFor(ids);
  const words = state.q.split(/\s+/);
  if (state.shown === ids.length) {
    $("results").innerHTML = `<div class="meta"><b>${state.total.toLocaleString()}</b>건${state.total > state.cands.length ? " (상위 " + state.cands.length + "건 표시)" : ""} · ${state.took}ms · 확장: <code>${esc(state.plan)}</code></div>` + (ids.length ? "" : '<div class="empty">결과가 없습니다. 다른 표기를 해보세요 — 예: 羊刃/陽刃/양인, 七杀/七殺/칠살</div>');
  }
  let h = "";
  for (const id of ids) {
    const s = segs.get(id); if (!s) continue;
    const f = fileFor(id); const b = bookBySlug(f[3]); const sec = (await loadSections(b.slug)).find(x => x.chunk === s[1]) || { section: "?" };
    const mail = META.report_email ? `<a href="mailto:${META.report_email}?subject=${encodeURIComponent("[사주고전 오류 제보] " + b.book_ko + " " + sec.section + " " + s[1] + "/" + s[2])}&body=${encodeURIComponent("책: " + b.book_ko + "(" + b.book_hanja + ")\n절: " + sec.section + "\n청크/구절: " + s[1] + "/" + s[2] + "\n원문: " + s[4] + "\n번역: " + s[5] + "\n\n오류 내용: ")}">오류 제보</a>` : "";
    h += `<div class="card" id="r${id}"><div class="top"><span class="badge era">${esc(b.era || "—")}</span><span>${esc(b.field_ko)} · <b>${esc(b.book_ko)}</b> <span style="opacity:.75">${esc(b.book_hanja)}</span></span><span>· ${esc(sec.section)} · ${s[1]}/${s[2]}</span>${s[3] !== "done" ? '<span class="badge warn">' + esc(s[3]) + '</span>' : ""}</div>
      <div class="src">${hl(s[4], words)}</div><div class="trans">${hl(s[5], words)}</div>${s[6] ? `<div class="note">주석: ${esc(s[6])}</div>` : ""}
      <div class="acts"><button onclick="ctx(${id},'r${id}')">절 전체 보기 ≫</button>${mail}</div></div>`;
  }
  if (state.shown === ids.length) $("results").innerHTML += h; else $("results").insertAdjacentHTML("beforeend", h);
  const old = $("moreBtn"); if (old) old.remove();
  if (state.shown < state.cands.length) $("results").insertAdjacentHTML("beforeend", `<button class="more" id="moreBtn" onclick="renderPage()">더 보기 (${(state.cands.length - state.shown).toLocaleString()}건 남음)</button>`);
}
function hl(text, words) {
  let t = esc(text);
  for (const w of words) { if (!w) continue; const k = esc(w); if (!k) continue; t = t.replace(new RegExp(k.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "g"), m => "<mark>" + m + "</mark>"); }
  return t;
}
async function ctx(id, anchor) {
  if (anchor) history.replaceState(null, "", "#" + anchor);
  const f = fileFor(id); const b = bookBySlug(f[3]); const slug = b.slug;
  const target = await segsFor([id]); const me = target.get(id); if (!me) return;
  const chunk = me[1];
  const files = MANIFEST.ranges.filter(r => r[2].includes("/" + slug + "-")).map(r => r[2]);
  const all = (await Promise.all(files.map(getJSON))).flat().filter(s => s[1] === chunk);
  const sec = (await loadSections(slug)).find(x => x.chunk === chunk) || { section: "?" };
  let h = `<div class="card ctx"><h3>${esc(b.book_ko)} <small style="color:var(--muted)">${esc(b.book_hanja)} · ${esc(b.era || "")} ${esc(b.year || "")} · ${esc(b.author || "")}</small></h3><div class="meta">${esc(sec.section)} · 청크 ${chunk} · ${all.length}구절</div>`;
  for (const s of all) h += `<div class="seg${s[0] === id ? " focus" : ""}" id="s${s[0]}"><span class="n">${s[2]}</span><span class="src" style="font-size:15px">${esc(s[4])}</span><br>${esc(s[5])}${s[6] ? `<div class="note">주석: ${esc(s[6])}</div>` : ""}</div>`;
  $("side").innerHTML = h + "</div>";
  const el = $("s" + id); if (el) el.scrollIntoView({ block: "center" });
}
function showHome() {
  let h = '<div class="card"><b>검색 방법</b><ul style="margin:6px 0 0 18px;padding:0;font-size:14px"><li>한글·한자·간체 어느 쪽이든 됩니다 — 양인 = 羊刃 = 陽刃 = 擎羊, 七杀 = 七殺 = 칠살.</li><li>여러 단어는 공백으로 — <code>양인 겁재</code> (모두 포함).</li><li>분야·시대·책 필터로 좁히고, <code>공유 링크</code>로 현재 검색을 넘길 수 있습니다.</li><li>원문은 퍼블릭 도메인 고전(27권), 번역은 AI 초안(GLM)+검수본입니다. 틀린 곳은 결과 아래 <b>오류 제보</b>로 알려 주세요.</li></ul></div><div class="card browse" id="browse"></div>';
  $("results").innerHTML = h; renderBrowse();
}
function toggleBrowse() { const b = $("browse"); if (!b) showHome(); else b.style.display = b.style.display === "none" ? "" : "none"; }
function renderBrowse() {
  const el = $("browse"); if (!el) return;
  let h = "<b>책 둘러보기</b> <small style='color:var(--muted)'>— 책을 누르면 절 목록</small><div id='bklist'>";
  for (const [k, v] of Object.entries(BOOKS)) { h += `<div style="margin-top:8px;font-weight:600;font-size:13px;color:var(--muted)">${esc(k)}</div>`; for (const b of v) h += `<div class="bk" onclick="openBook('${b.slug}')"><span>${esc(b.book_ko)} <span style="opacity:.7">${esc(b.book_hanja)}</span> <span class="badge era">${esc(b.era || "")}</span></span><small>${esc(b.year || "")} · ${b.segments.toLocaleString()}구절</small></div>`; }
  $("browse").innerHTML = h + "</div><div id='seclist'></div>";
}
async function openBook(slug) {
  const secs = await loadSections(slug); const b = bookBySlug(slug);
  let h = `<div style="margin:10px 0 4px"><b>${esc(b.book_ko)}</b> <small style="color:var(--muted)">${esc(b.author || "")} · ${esc(b.edition || "")}</small></div>`;
  for (const s of secs) h += `<div class="bk" onclick="openChunk('${slug}',${s.chunk})"><span>${esc(s.section)}</span><small>${s.n}구절</small></div>`;
  $("seclist").innerHTML = h;
}
async function openChunk(slug, chunk) {
  const b = bookBySlug(slug);
  const files = MANIFEST.ranges.filter(r => r[2].includes("/" + slug + "-")).map(r => r[2]);
  const all = (await Promise.all(files.map(getJSON))).flat().filter(s => s[1] === chunk);
  const sec = (await loadSections(slug)).find(x => x.chunk === chunk) || { section: "?" };
  let h = `<div class="card ctx"><h3>${esc(b.book_ko)} <small style="color:var(--muted)">${esc(b.book_hanja)} · ${esc(b.era || "")}</small></h3><div class="meta">${esc(sec.section)} · 청크 ${chunk} · ${all.length}구절</div>`;
  for (const s of all) h += `<div class="seg"><span class="n">${s[2]}</span><span class="src" style="font-size:15px">${esc(s[4])}</span><br>${esc(s[5])}${s[6] ? `<div class="note">주석: ${esc(s[6])}</div>` : ""}</div>`;
  $("side").innerHTML = h + "</div>"; $("side").scrollIntoView({ block: "start" });
}
function share() { navigator.clipboard.writeText(location.href); $("shareBtn").textContent = "복사됨 ✓"; setTimeout(() => $("shareBtn").textContent = "공유 링크", 1500); }
function fillBooks(field) {
  const sel = $("book"); const cur = sel.value; sel.innerHTML = '<option value="">책: 전체</option>';
  for (const v of Object.values(BOOKS)) { if (field && v[0].field !== field) continue; for (const b of v) { const o = document.createElement("option"); o.value = b.slug; o.textContent = `${b.book_ko} (${b.book_hanja})${b.era ? " · " + b.era : ""}`; sel.appendChild(o); } }
  sel.value = cur;
}
function onField() { fillBooks($("field").value); go(1); }
function syncUrl() { const p = new URLSearchParams(); if (state.q) p.set("q", state.q); if (state.field) p.set("field", state.field); if (state.era) p.set("era", state.era); if (state.book) p.set("book", state.book); if (state.topic) p.set("topic", state.topic); history.replaceState(null, "", "?" + p.toString()); }
function go() { state.q = $("q").value.trim(); state.field = $("field").value; state.era = $("era").value; state.book = $("book").value; state.topic = $("topic").value; syncUrl(); run(); return false; }

(async function init() {
  const u = new URL(location.href); state.q = u.searchParams.get("q") || ""; state.field = u.searchParams.get("field") || ""; state.era = u.searchParams.get("era") || ""; state.book = u.searchParams.get("book") || ""; state.topic = u.searchParams.get("topic") || "";
  $("q").value = state.q;
  [META, BOOKS, TERMS, SYN, NORM, MANIFEST] = await Promise.all([getJSON("meta.json"), getJSON("books.json"), getJSON("terms.json"), getJSON("syn.json").then(d => d.groups), getJSON("norm.json"), getJSON("segs/manifest.json")]);
  $("title").textContent = META.title || "사주고전 검색"; $("subtitle").textContent = META.subtitle || "";
  $("stat").textContent = `구절 ${Number(META.segments || 0).toLocaleString()} · 책 ${META.books}권 · 색인 ${META.built || ""}`;
  $("footer").innerHTML = `원문: 퍼블릭 도메인 고전 27권(위키문헌·四庫·규장각 등) · 번역: GLM 초안 + 사람 검수(진행) · 오류 제보: <a href="mailto:${esc(META.report_email)}">${esc(META.report_email)}</a> · 색인 갱신 ${esc(META.built || "")}`;
  const fld = $("field"); for (const k of Object.keys(BOOKS)) { const o = document.createElement("option"); o.value = BOOKS[k][0].field; o.textContent = k; fld.appendChild(o); }
  fld.value = state.field || ""; fillBooks(state.field);
  for (const e of META.eras || []) { const o = document.createElement("option"); o.value = e; o.textContent = e; $("era").appendChild(o); }
  for (const t of META.topics || []) { const o = document.createElement("option"); o.value = t.id; o.textContent = t.field ? `${t.label} [${t.field === "zimei-doushu" ? "자미" : "육효"}]` : t.label; $("topic").appendChild(o); }
  $("era").value = state.era || ""; $("book").value = state.book || ""; $("topic").value = state.topic || "";
  if (state.q || state.topic) run(); else showHome();
})().catch(e => { $("results").innerHTML = '<div class="empty">로딩 오류: ' + esc(e.message) + '</div>'; });
