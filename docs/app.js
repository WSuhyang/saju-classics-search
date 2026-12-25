/* 사주고전 아카이브 v3 — 읽기(카테고리·주제·시대) + 검색. 서버 없음: idx 샤드 · segs 파일 · sections 를 fetch. */
let META = {}, BOOKS = {}, TERMS = {}, SYN = [], NORM = { s2t: {}, variants: {} }, MANIFEST = null, TITLES = {};
const shardCache = new Map(), segCache = new Map(), secCache = new Map();
const state = { q: "", field: "", era: "", book: "", topic: "", cands: [], total: 0, shown: 0, took: 0, plan: "", mode: localStorage.getItem("mode") || "both", fsize: +(localStorage.getItem("fsize") || 0) };
const $ = id => document.getElementById(id);
const esc = s => (s || "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const HAN_ALL = /[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/g, HAN_ONLY = /^[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+$/;
const ERA_ORDER = ["한", "당", "송", "남송", "명", "명·청", "청", "청·민국", "민국"];
const FIELD_KO = { "saju": "사주명리", "zimei-doushu": "자미두수", "liuyao": "육효" };

/* ---------- 데이터 접근 ---------- */
function fnv(token) { let h = 0x811C9DC5; for (const b of new TextEncoder().encode(token)) h = Math.imul(h ^ b, 0x01000193) >>> 0; return h % META.shards; }
function getJSON(p) { if (!shardCache.has(p)) shardCache.set(p, fetch(p).then(r => { if (!r.ok) throw new Error(p + " " + r.status); return r.json(); }).then(d => { if (p.startsWith("segs/") && Array.isArray(d)) for (const s of d) if (s[6] && /^(없음|없음\.|-|無)$/.test(s[6].trim())) s[6] = ""; return d; })); return shardCache.get(p); }
function normHan(t) { let h = (t.match(HAN_ALL) || []).join(""); let o = ""; for (const ch of h) { let c = NORM.variants[ch] || ch; c = NORM.s2t[c] || c; c = NORM.variants[c] || c; o += c; } return o; }
async function postings(token) { const sh = await getJSON(`idx/${fnv(token)}.json`); const d = sh[token]; if (!d) return []; const out = [d[0]]; for (let i = 1; i < d.length; i++) out.push(out[i - 1] + d[i]); return out; }
function intersect(a, b) { const s = new Set(a); return b.filter(x => s.has(x)); }
function unionAll(lists) { const s = new Set(); lists.forEach(l => l.forEach(x => s.add(x))); return [...s]; }
function fileFor(id) { return MANIFEST.ranges.find(r => id >= r[0] && id <= r[1]); }
async function segsFor(ids) {
  const want = new Set(ids); const files = new Set(ids.map(fileFor).filter(Boolean).map(r => r[2]));
  await Promise.all([...files].map(getJSON));
  const out = new Map();
  for (const f of files) for (const s of await getJSON(f)) if (want.has(s[0])) out.set(s[0], s);
  return out;
}
async function chunkSegs(slug, chunk) {
  const files = MANIFEST.ranges.filter(r => r[3] === slug).map(r => r[2]);
  const all = (await Promise.all(files.map(getJSON))).flat();
  return all.filter(s => s[1] === chunk);
}
function bookBySlug(slug) { for (const v of Object.values(BOOKS)) { const b = v.find(x => x.slug === slug); if (b) return b; } return null; }
function bookOfId(id) { const f = fileFor(id); return f ? bookBySlug(f[3]) : null; }
async function loadSections(slug) { if (!secCache.has(slug)) secCache.set(slug, await getJSON(`sections/${slug}.json`)); return secCache.get(slug); }
function topicLabel(id) { const t = (META.topics || []).find(x => x.id === id); return t ? t.label : id; }
function secTitle(sec, entry) { return (entry && entry.title) || TITLES[sec] || sec; }   // 한글 뜻(한자) 제목
function authorOf(b) { return b.author_ko || b.author || ""; }
function eraRank(era) { const k = (era || "").split("·")[0].replace("민국", ""); return Math.max(0, ERA_ORDER.indexOf(k)); }
function sortBooks(bs) { return bs.slice().sort((a, b) => eraRank(a.era) - eraRank(b.era) || (a.year || "").localeCompare(b.year || "")); }
function allBooks() { return Object.values(BOOKS).flat(); }

/* ---------- 검색 엔진 ---------- */
function expand(word) {
  if (HAN_ONLY.test(word)) {
    const w = normHan(word); const hans = new Set([w]);
    for (const g of SYN) if (g.includes(w)) g.forEach(x => { if (x.length >= 2) hans.add(x); });
    const kos = new Set();
    for (const [h, reads] of Object.entries(TERMS)) if ([...hans].some(x => x && h.includes(x))) reads.forEach(r => kos.add(r));
    for (const h of hans) (TERMS[h] || []).slice(0, 2).forEach(r => kos.add(r));
    return { han: [...hans], ko: [...kos] };
  }
  const hans = new Set();
  for (const [h, reads] of Object.entries(TERMS)) if (reads.includes(word)) { const n = normHan(h); if (n.length >= 2) hans.add(n); for (const g of SYN) if (g.includes(normHan(h))) g.forEach(x => { if (x.length >= 2) hans.add(x); }); }
  return { han: [...hans], ko: [word] };
}
async function search(q, topic) {
  const t0 = performance.now(); const words = q.split(/\s+/).filter(Boolean); let overall = null; const plan = [];
  for (const w of words) {
    const alt = expand(w); const byHan = [];
    for (const h of alt.han) { const t = h.length === 1 ? [h] : Array.from({ length: h.length - 1 }, (_, i) => h.substr(i, 2)); const posts = await Promise.all(t.map(postings)); byHan.push(posts.reduce(intersect, posts[0])); }
    const koPosts = await Promise.all(alt.ko.map(k => postings(k)));
    const ws = unionAll([...byHan, ...koPosts]);
    plan.push(`${w}→${alt.han.join("/") || "-"}${alt.ko.length ? "·" + alt.ko.slice(0, 2).join("/") : ""} ${ws.length.toLocaleString()}건`);
    overall = overall === null ? ws : intersect(overall, ws); if (overall.length === 0) break;
  }
  if (topic) { const tp = await postings("T" + topic); overall = overall === null ? tp : intersect(overall, tp); plan.push(`주제:${topicLabel(topic)} ${tp.length.toLocaleString()}건`); }
  state.cands = overall || []; state.took = Math.round(performance.now() - t0); state.plan = plan.join(" · ");
}
function passFilters(b) { if (state.field && b.field !== state.field) return false; if (state.era && !(b.era || "").includes(state.era)) return false; if (state.book && b.slug !== state.book) return false; return true; }
function hl(text, words) { let t = esc(text); for (const w of words) { const k = esc(w); if (!k) continue; t = t.replace(new RegExp(k.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "g"), m => "<mark>" + m + "</mark>"); } return t; }

/* ---------- 공통 조각 ---------- */
function topicChips(ids, small) { return (ids || []).map(t => `<span class="badge topic${small ? " small" : ""}" onclick="location.hash='#topic/${t}'" title="주제로 모아 보기">${esc(topicLabel(t))}</span>`).join(""); }
function mailLink(b, sec, s) {
  if (!META.report_email) return "";
  return `<a href="mailto:${META.report_email}?subject=${encodeURIComponent("[사주고전 오류 제보] " + b.book_ko + " " + sec + " " + s[1] + "/" + s[2])}&body=${encodeURIComponent("책: " + b.book_ko + "(" + b.book_hanja + ")\n판본: " + (b.edition || "") + "\n절: " + sec + "\n청크/구절: " + s[1] + "/" + s[2] + "\n원문: " + s[4] + "\n번역: " + s[5] + "\n\n오류 내용: ")}">오류 제보</a>`;
}
function crumb(parts) { return `<div class="crumb">${parts.map(p => p.href ? `<a href="${p.href}">${esc(p.t)}</a>` : esc(p.t)).join(" › ")}</div>`; }
function setTab(v) { document.querySelectorAll("#tabs a").forEach(a => a.classList.toggle("on", a.dataset.v === v)); }
function pairHtml(s, b, sec, words, idx) {
  const tags = s[7] && s[7].length ? `<div class="tags">${topicChips(s[7], true)}</div>` : "";
  return `<div class="pair mode-${state.mode}" id="s${s[0]}" style="${state.fsize ? `font-size:${1 + state.fsize * 0.06}em` : ""}"><div class="n">${s[2]}</div>
    <div class="src">${words ? hl(s[4], words) : esc(s[4])}</div><div class="trans">${words ? hl(s[5], words) : esc(s[5])}</div>
    ${s[6] ? `<div class="note">주석: ${esc(s[6])}</div>` : ""}${tags}
    <div class="tools"><a href="#sec/${b.slug}/${s[1]}/p${s[2]}" title="이 구절 위치로 가는 링크">§${s[1]}/${s[2]}</a>${mailLink(b, sec, s)}</div></div>`;
}
function stars(n) { return "★".repeat(n) + "☆".repeat(Math.max(0, 5 - n)); }
function bookInfoHtml(b, compact) {
  const f = (b.focus || []).map(x => `<span class="badge focus">${esc(x)}</span>`).join("");
  const head = `<div class="imp" title="기준: 시대적 배경(그 이론을 처음 체계화했거나 뒤 시대의 표준 참조가 됐는가) + 현대 사주에서 인용·교육되는 정도">중요도 <span class="stars">${stars(b.importance || 0)}</span> <span class="hint">${compact ? "" : "시대적 배경 · 현대 사주 영향력 기준"}</span></div>`;
  if (compact) return `<div class="binfo compact">${head}<div class="focus">관점: ${f}</div></div>`;
  return `<div class="binfo">${head}<div class="focus">이 책의 관점(무엇을 중심으로 해석하나): ${f}</div>${b.desc ? `<p class="desc">${esc(b.desc)}</p>` : ""}</div>`;
}
async function toggleSec(btn, id, slug, chunk, seg) {
  const old = $("x" + id); if (old) { old.remove(); btn.textContent = "절 펼쳐보기 ▾"; return; }
  btn.textContent = "불러오는 중…";
  const b = bookBySlug(slug); const segs = await chunkSegs(slug, chunk); const secs = await loadSections(slug); const secE = secs.find(x => x.chunk === chunk) || {}; const sec = secE.section || "?"; const secT = secTitle(sec, secE);
  const div = document.createElement("div"); div.id = "x" + id; div.className = "expand";
  div.innerHTML = `<div class="xhead"><b>${esc(secT)}</b> <span class="hint">${segs.length}구절 · ${esc(b.book_ko)}</span> <a href="#sec/${slug}/${chunk}/p${seg}" style="margin-left:auto">읽기 화면으로 ≫</a></div>` + segs.map(s => pairHtml(s, b, secT, null)).join("");
  btn.closest(".res").after(div); btn.textContent = "절 접기 ▴";
  const f = $("s" + seg); if (f) { f.style.outline = "2px solid var(--accent)"; f.scrollIntoView({ block: "center", behavior: "smooth" }); }
}

/* ---------- 뷰 ---------- */
async function renderHome() {
  setTab("home"); $("filters").style.display = "none"; window.scrollTo(0, 0);
  const books = allBooks(); const nSeg = +META.segments;
  const cats = Object.keys(FIELD_KO).map(k => { const v = BOOKS[FIELD_KO[k]] || []; return `<div class="cat" onclick="location.hash='#field/${k}'"><h3>${esc(FIELD_KO[k])} <small>${v.length}권</small></h3><p><span class="n">${v.reduce((a, b) => a + b.segments, 0).toLocaleString()}</span>구절 · ${sortBooks(v).slice(0, 3).map(b => esc(b.book_ko)).join("·")}${v.length > 3 ? " 외" : ""}</p><p class="hint">${k === "saju" ? "명리 이론의 흐름 — 당·송의 고전에서 청대 자평까지" : k === "zimei-doushu" ? "紫微斗數全書·全集 — 성질·궁위·성살" : "점서 — 焦氏易林·增刪卜易·卜筮正宗 등"}</p></div>`; }).join("");
  const topics = (META.topics || []).filter(t => !t.field); const zt = (META.topics || []).filter(t => t.field === "zimei-doushu"); const lt = (META.topics || []).filter(t => t.field === "liuyao");
  const eras = [...new Set(books.map(b => b.era).filter(Boolean))].sort((a, b) => eraRank(a) - eraRank(b));
  const tl = eras.map((e, i) => `${i ? '<span class="era-arrow">→</span>' : ""}<div class="tl" onclick="location.hash='#era/${encodeURIComponent(e)}'"><b>${esc(e)}</b><span>${books.filter(b => b.era === e).length}권</span><span style="font-size:11px">${books.filter(b => b.era === e).map(b => esc(b.book_ko)).slice(0, 2).join("·")}${books.filter(b => b.era === e).length > 2 ? "…" : ""}</span></div>`).join("");
  $("view").innerHTML = `<div class="hero"><h2>원문과 해석을 함께, 주제와 시대로 읽기</h2><p>퍼블릭 도메인 고전 <b>${META.books}권</b> · 구절 <b>${nSeg.toLocaleString()}</b> · 주제 <b>${META.topics.length}</b> · 번역은 GLM 초안 + 사람 검수 단계</p></div>
    <div class="cats">${cats}</div>
    <h2 class="sec">주제로 보기 <span class="hint">— 주제를 누르면 시대순으로 그 이론의 구절이 모입니다</span></h2>
    <div class="chips">${topics.map(t => `<span class="chip" onclick="location.hash='#topic/${t.id}'">${esc(t.label)}</span>`).join("")}</div>
    <div class="chips" style="margin-top:8px">${zt.map(t => `<span class="chip" onclick="location.hash='#topic/${t.id}'">자미 · ${esc(t.label.replace("자미 · ", ""))}</span>`).join("")}${lt.map(t => `<span class="chip" onclick="location.hash='#topic/${t.id}'">육효 · ${esc(t.label.replace("육효 · ", ""))}</span>`).join("")}</div>
    <h2 class="sec">시대로 보기 <span class="hint">— 책의 성립 시점 기준</span></h2><div class="timeline">${tl}</div>
    <h2 class="sec">검색 팁</h2><div class="hint">한글·한자·간체 어느 표기든 됩니다 (<code>양인</code> = <code>羊刃</code> = <code>陽刃</code> = <code>擎羊</code>, <code>七杀</code> = <code>七殺</code> = <code>칠살</code>). 공백은 AND. 결과는 분야·시대·책·주제로 좁힐 수 있고, "절에서 읽기"로 앞뒤 문맥으로 이동합니다.</div>`;
}
async function renderField(field) {
  setTab("field/" + field); $("filters").style.display = "none"; window.scrollTo(0, 0);
  const books = sortBooks(BOOKS[FIELD_KO[field]] || []);
  $("view").innerHTML = crumb([{ t: "홈", href: "#home" }, { t: FIELD_KO[field] }]) + `<div class="pagehead"><h2>${esc(FIELD_KO[field])} <small>${books.length}권 · ${books.reduce((a, b) => a + b.segments, 0).toLocaleString()}구절</small></h2><div class="m">시대순. 책을 누르면 절 목록 → 원문과 해석을 읽을 수 있습니다.</div></div>` +
    books.map(b => `<div class="book" onclick="location.hash='#book/${b.slug}'"><div class="t"><span class="badge era">${esc(b.era || "")}</span>${esc(b.book_ko)}<small>${esc(b.book_hanja)}</small> <span class="stars" title="중요도(시대적 배경·현대 사주 영향력 기준)">${stars(b.importance || 0)}</span></div><div class="m">${esc(b.year || "")} · ${esc(authorOf(b))} · ${b.segments.toLocaleString()}구절 · ${b.chunks}절</div><div class="m">${(b.focus || []).map(x => `<span class="badge focus">${esc(x)}</span>`).join("")}</div><div class="e hint">출처: ${esc(b.edition || "")}</div></div>`).join("");
}
async function renderBook(slug) {
  const b = bookBySlug(slug); if (!b) return renderHome();
  setTab("field/" + b.field); $("filters").style.display = "none"; window.scrollTo(0, 0);
  const secs = await loadSections(slug);
  $("view").innerHTML = crumb([{ t: "홈", href: "#home" }, { t: b.field_ko, href: "#field/" + b.field }, { t: b.book_ko }]) +
    `<div class="pagehead"><h2><span class="stars big" title="중요도(시대적 배경·현대 사주 영향력 기준)">${stars(b.importance || 0)}</span>${esc(b.book_ko)} <small>${esc(b.book_hanja)}</small></h2><div class="m">${esc(b.year || "")} · ${esc(authorOf(b))} · ${b.chunks}절 · ${b.segments.toLocaleString()}구절</div><div class="e hint">출처(원문): ${esc(b.edition || "")} · 번역: GLM 초안 + 사람 검수(진행)</div></div>
     ${bookInfoHtml(b, false)}
     <div class="seclist">${secs.map(s => `<div class="secitem" onclick="location.hash='#sec/${slug}/${s.chunk}'">${esc(secTitle(s.section, s))}<span class="n">${s.n}구절</span></div>`).join("")}</div>`;
}
async function renderSection(slug, chunk, focusSeg) {
  const b = bookBySlug(slug); if (!b) return renderHome();
  setTab("field/" + b.field); $("filters").style.display = "none";
  const secs = await loadSections(slug); const idx = secs.findIndex(s => s.chunk === chunk);  const sec = secs[idx] || { section: "?" }; const secT = secTitle(sec.section, sec);
  const segs = await chunkSegs(slug, chunk);
  const prev = secs[idx - 1], next = secs[idx + 1];
  $("view").innerHTML = crumb([{ t: "홈", href: "#home" }, { t: b.field_ko, href: "#field/" + b.field }, { t: b.book_ko, href: "#book/" + slug }, { t: secT }]) +
    `<div class="pagehead"><h2><span class="stars big" title="중요도(시대적 배경·현대 사주 영향력 기준)">${stars(b.importance || 0)}</span> ${esc(secT)} <small>${esc(b.book_ko)} · 청크 ${chunk} · ${segs.length}구절</small></h2><div class="m">${esc(b.book_hanja)} · <span class="badge era">${esc(b.era || "")}</span>${esc(b.year || "")} · ${esc(authorOf(b))}</div></div>
     ${bookInfoHtml(b, false)}
     <div class="readbar"><button data-m="both" class="${state.mode === "both" ? "on" : ""}" onclick="setMode('both')">원문+해석</button><button data-m="src" class="${state.mode === "src" ? "on" : ""}" onclick="setMode('src')">원문만</button><button data-m="trans" class="${state.mode === "trans" ? "on" : ""}" onclick="setMode('trans')">해석만</button>
       <span style="margin-left:auto" class="hint">글자 크기</span><button onclick="fsize(-1)">A−</button><button onclick="fsize(0)">A</button><button onclick="fsize(1)">A＋</button>
       <button onclick="copyLink()">구절 링크 복사</button></div>
     <div class="read" id="read">${segs.map(s => pairHtml(s, b, secT, null)).join("")}</div>
     <div class="source">출처: 《${esc(b.book_hanja)}》 ${esc(b.book_ko)} · ${esc(b.edition || "")} · 절 「${esc(secT)}」 · 청크 ${chunk}${b.year ? " · " + esc(b.year) : ""}${authorOf(b) ? " · " + esc(authorOf(b)) : ""}<br>원문은 퍼블릭 도메인 고전이며 해석은 AI(GLM) 초안을 사람이 검수한 것입니다(검수 진행 중). 틀린 곳은 각 구절의 "오류 제보"로 알려 주세요. · <a href="https://github.com/${META.repo || "WSuhyang/saju-classics-search"}">저장소</a></div>
     <div class="readbar">${prev ? `<button onclick="location.hash='#sec/${slug}/${prev.chunk}'">← 이전 절 (${esc(secTitle(prev.section, prev))})</button>` : ""}${next ? `<button style="margin-left:auto" onclick="location.hash='#sec/${slug}/${next.chunk}'">다음 절 (${esc(secTitle(next.section, next))}) →</button>` : ""}</div>`;
  window.scrollTo(0, 0);
  if (focusSeg) { const el = $("s" + focusSeg); if (el) { el.style.outline = "2px solid var(--accent)"; el.scrollIntoView({ block: "center" }); } }
}
function setMode(m) { state.mode = m; localStorage.setItem("mode", m); document.querySelectorAll(".pair").forEach(p => p.className = p.className.replace(/mode-\w+/, "mode-" + m)); document.querySelectorAll(".readbar button[data-m]").forEach(b => b.classList.toggle("on", b.dataset.m === m)); }
function fsize(d) { state.fsize = d === 0 ? 0 : Math.max(-3, Math.min(4, state.fsize + d)); localStorage.setItem("fsize", state.fsize); document.querySelectorAll(".pair").forEach(p => p.style.fontSize = state.fsize ? (1 + state.fsize * 0.06) + "em" : ""); }
function copyLink() { navigator.clipboard.writeText(location.href); $("shareBtn").textContent = "복사됨 ✓"; setTimeout(() => $("shareBtn").textContent = "공유 링크 복사", 1500); }
async function renderTopic(id) {
  setTab("topics"); $("filters").style.display = "none"; window.scrollTo(0, 0);
  const label = topicLabel(id); if (label === id) return renderTopicsIndex();
  $("view").innerHTML = crumb([{ t: "홈", href: "#home" }, { t: "주제", href: "#topics" }, { t: label }]) + `<div class="pagehead"><h2>주제 · ${esc(label)} <small id="tcount">세는 중…</small></h2><div class="m">이 주제 용어가 원문·해석에 보이는 구절을 <b>시대순</b>(책 성립 순)으로 모았습니다 — 이론이 시대별로 어떻게 쓰이는지 비교하기 좋습니다.</div></div><div id="tlist"></div>`;
  const ids = await postings("T" + id);
  const rank = new Map(); allBooks().forEach(b => rank.set(b.slug, eraRank(b.era) * 1000 + (+(b.year || "").replace(/[^0-9]/g, "").slice(0, 4) || 0) / 10000));
  ids.sort((a, b) => (rank.get(bookOfId(a)?.slug) ?? 9e9) - (rank.get(bookOfId(b)?.slug) ?? 9e9) || a - b);
  $("tcount").textContent = ids.length.toLocaleString() + "구절";
  let shown = 0;
  async function more() {
    const part = ids.slice(shown, shown + 200); shown += part.length; const segs = await segsFor(part);
    const groups = new Map();
    for (const i of part) { const s = segs.get(i); if (!s) continue; const b = bookOfId(i); const key = b.era || "기타"; if (!groups.has(key)) groups.set(key, new Map()); const g = groups.get(key); if (!g.has(b.slug)) g.set(b.slug, { b, items: [] }); g.get(b.slug).items.push(s); }
    let h = "";
    for (const [era, g] of groups) { h += `<div class="group"><h3><span class="badge era">${esc(era)}</span> <small>${[...g.values()].map(x => esc(x.b.book_ko) + " " + x.items.length).join(" · ")}</small></h3>`;
      for (const { b, items } of g.values()) { const secs = await loadSections(b.slug); for (const s of items) { const secE = secs.find(x => x.chunk === s[1]) || {}; const sec = secE.section || "?"; const secT = secTitle(sec, secE); h += `<div class="res"><div class="top"><b>${esc(b.book_ko)}</b> <span style="opacity:.7">${esc(b.book_hanja)}</span><span>· ${esc(secT)} · ${s[1]}/${s[2]}</span></div><div class="src">${esc(s[4])}</div><div class="trans">${esc(s[5])}</div>${s[6] ? `<div class="note">주석: ${esc(s[6])}</div>` : ""}<div class="acts"><a href="#sec/${b.slug}/${s[1]}/p${s[2]}">읽기 화면 ≫</a><a href="javascript:void 0" onclick="toggleSec(this,${i},'${b.slug}',${s[1]},${s[0]})">절 펼쳐보기 ▾</a>${mailLink(b, sec, s)}</div></div>`; } }
      h += "</div>"; }
    const old = $("tmore"); if (old) old.remove();
    $("tlist").insertAdjacentHTML("beforeend", h + (shown < ids.length ? `<button class="more" id="tmore" onclick="tMore()">더 보기 (${(ids.length - shown).toLocaleString()}구절 남음)</button>` : ""));
  }
  window.tMore = more; await more();
}
async function renderTopicsIndex() {
  setTab("topics"); $("filters").style.display = "none"; window.scrollTo(0, 0);
  const g = f => (META.topics || []).filter(t => t.field === f);
  $("view").innerHTML = crumb([{ t: "홈", href: "#home" }, { t: "주제" }]) + `<div class="pagehead"><h2>주제 <small>${META.topics.length}개</small></h2><div class="m">구절의 원문·해석에 주제 용어가 보이면 붙은 태그입니다(38% 구절). 주제를 누르면 시대순으로 모아 보여 줍니다.</div></div>
    <h2 class="sec">사주명리</h2><div class="chips">${g(null).map(t => `<span class="chip" onclick="location.hash='#topic/${t.id}'">${esc(t.label)}</span>`).join("")}</div>
    <h2 class="sec">자미두수</h2><div class="chips">${g("zimei-doushu").map(t => `<span class="chip" onclick="location.hash='#topic/${t.id}'">${esc(t.label.replace("자미 · ", ""))}</span>`).join("")}</div>
    <h2 class="sec">육효</h2><div class="chips">${g("liuyao").map(t => `<span class="chip" onclick="location.hash='#topic/${t.id}'">${esc(t.label.replace("육효 · ", ""))}</span>`).join("")}</div>`;
}
async function renderEras() {
  setTab("eras"); $("filters").style.display = "none"; window.scrollTo(0, 0);
  const books = sortBooks(allBooks()); const eras = [...new Set(books.map(b => b.era).filter(Boolean))];
  $("view").innerHTML = crumb([{ t: "홈", href: "#home" }, { t: "시대" }]) + `<div class="pagehead"><h2>시대 <small>책 성립 시점 기준</small></h2><div class="m">같은 주제라도 시대에 따라 쓰임이 다릅니다 — 시대를 고르면 그 시대의 책들이 나옵니다.</div></div>` +
    `<div class="timeline" style="margin-bottom:16px">${eras.map((e, i) => `${i ? '<span class="era-arrow">→</span>' : ""}<div class="tl" onclick="location.hash='#era/${encodeURIComponent(e)}'"><b>${esc(e)}</b><span>${books.filter(b => b.era === e).length}권</span></div>`).join("")}</div>` +
    eras.map(e => `<div class="group"><h3><span class="badge era">${esc(e)}</span></h3><div class="seclist">${books.filter(b => b.era === e).map(b => `<div class="secitem" onclick="location.hash='#book/${b.slug}'">${esc(b.book_ko)} <span style="opacity:.7">${esc(b.book_hanja)}</span><span class="n">${esc(b.year || "")}</span></div>`).join("")}</div></div>`).join("");
}
async function renderEra(era) {
  setTab("eras"); $("filters").style.display = "none"; window.scrollTo(0, 0);
  const books = sortBooks(allBooks()).filter(b => b.era === era);
  $("view").innerHTML = crumb([{ t: "홈", href: "#home" }, { t: "시대", href: "#eras" }, { t: era }]) + `<div class="pagehead"><h2><span class="badge era">${esc(era)}</span> 시대의 책 <small>${books.length}권</small></h2></div>` +
    books.map(b => `<div class="book" onclick="location.hash='#book/${b.slug}'"><div class="t">${esc(b.book_ko)}<small>${esc(b.book_hanja)}</small></div><div class="m">${esc(b.year || "")} · ${esc(authorOf(b))} · ${b.segments.toLocaleString()}구절</div><div class="e hint">출처: ${esc(b.edition || "")}</div></div>`).join("");
}
async function renderSearch() {
  setTab(""); $("filters").style.display = "flex";
  $("view").innerHTML = `<div class="pagehead"><h2>검색 <small id="smeta">검색 중…</small></h2></div><div id="results"></div>`;
  await search(state.q || "", state.topic || "");
  const words = state.q.split(/\s+/).filter(Boolean);
  const filtered = []; for (const id of state.cands) { const b = bookOfId(id); if (b && passFilters(b)) filtered.push(id); }
  state.total = filtered.length; state.cands = filtered.slice(0, 400);
  if (state.cands.length) { const probe = state.cands.slice(0, 60); const segs = await segsFor(probe); const kw = words.filter(w => /[\uac00-\ud7af]/.test(w)); probe.sort((a, b) => { const sa = segs.get(a), sb = segs.get(b); if (!sa || !sb) return 0; const ra = kw.some(k => sa[5].includes(k)) ? 1 : 0, rb = kw.some(k => sb[5].includes(k)) ? 1 : 0; if (ra !== rb) return rb - ra; return sa[4].length - sb[4].length; }); state.cands = probe.concat(state.cands.slice(60)); }
  state.shown = 0;
  $("smeta").textContent = `${state.total.toLocaleString()}건${state.total > state.cands.length ? " (상위 " + state.cands.length + "건)" : ""} · ${state.took}ms · ${state.plan}`;
  await renderResultsPage(words);
}
async function renderResultsPage(words) {
  const ids = state.cands.slice(state.shown, state.shown + 20); state.shown += ids.length;
  const segs = await segsFor(ids); let h = "";
  for (const id of ids) { const s = segs.get(id); if (!s) continue; const b = bookOfId(id); const secE = (await loadSections(b.slug)).find(x => x.chunk === s[1]) || {}; const sec = secE.section || "?"; const secT = secTitle(sec, secE);
    h += `<div class="res" id="r${id}"><div class="top"><span class="badge era">${esc(b.era || "")}</span><b>${esc(b.book_ko)}</b> <span style="opacity:.7">${esc(b.book_hanja)}</span><span>· ${esc(secT)} · ${s[1]}/${s[2]}</span>${s[3] !== "done" ? '<span class="badge warn">' + esc(s[3]) + '</span>' : ""}</div>
      <div class="src">${hl(s[4], words)}</div><div class="trans">${hl(s[5], words)}</div>${s[6] ? `<div class="note">주석: ${esc(s[6])}</div>` : ""}<div class="tags">${topicChips(s[7], true)}</div>
      <div class="acts"><a href="#sec/${b.slug}/${s[1]}/p${s[2]}">읽기 화면 ≫</a><a href="javascript:void 0" onclick="toggleSec(this,${id},'${b.slug}',${s[1]},${s[0]})">절 펼쳐보기 ▾</a>${mailLink(b, sec, s)}</div><div class="hint" style="margin-top:2px">출처: ${esc(b.edition || "")}</div></div>`; }
  const old = $("moreBtn"); if (old) old.remove();
  $("results").insertAdjacentHTML("beforeend", h + (state.shown < state.cands.length ? `<button class="more" id="moreBtn" onclick="renderResultsPage(state.q.split(/\\s+/).filter(Boolean))">더 보기 (${(state.cands.length - state.shown).toLocaleString()}건 남음)</button>` : "") + (state.shown === 0 || !state.cands.length ? '<div class="empty">결과가 없습니다. 다른 표기를 해보세요 — 예: 羊刃/陽刃/양인, 七杀/七殺/칠살</div>' : ""));
}
function goSearch() { state.q = $("q").value.trim(); if (!state.q && !state.topic) return false; syncUrl(); if (location.hash !== "#search") location.hash = "#search"; else route(); return false; }
async function runSearch() { if (location.hash === "#search") { state.era = $("era").value; state.book = $("book").value; state.topic = $("topic").value; state.field = $("field").value; syncUrl(); await renderSearch(); } }
function onField() { fillBooks($("field").value); runSearch(); }
function syncUrl() { const p = new URLSearchParams(); if (state.q) p.set("q", state.q); for (const k of ["field", "era", "book", "topic"]) if (state[k]) p.set(k, state[k]); history.replaceState(null, "", location.pathname + "?" + p.toString() + location.hash); }
function share() { copyLink(); }
function fillBooks(field) { const sel = $("book"); const cur = sel.value; sel.innerHTML = '<option value="">책: 전체</option>'; for (const v of Object.values(BOOKS)) { if (field && v[0].field !== field) continue; for (const b of v) { const o = document.createElement("option"); o.value = b.slug; o.textContent = `${b.book_ko} (${b.book_hanja})`; sel.appendChild(o); } } sel.value = cur; }

/* ---------- 라우터 ---------- */
async function route() {
  const h = location.hash.replace(/^#/, "") || "home";
  if (h === "search") return renderSearch();
  const [v, a, b_, c] = h.split("/");
  if (v === "home") return renderHome();
  if (v === "field") return renderField(a);
  if (v === "book") return renderBook(a);
  if (v === "sec") { const seg = c && c.startsWith("p") ? c.slice(1) : null; return renderSection(a, +b_, seg); }
  if (v === "topic") return renderTopic(a);
  if (v === "topics") return renderTopicsIndex();
  if (v === "eras") return renderEras();
  if (v === "era") return renderEra(decodeURIComponent(a));
  return renderHome();
}
window.addEventListener("hashchange", route);

(async function init() {
  const u = new URL(location.href);
  state.q = u.searchParams.get("q") || ""; state.field = u.searchParams.get("field") || ""; state.era = u.searchParams.get("era") || ""; state.book = u.searchParams.get("book") || ""; state.topic = u.searchParams.get("topic") || "";
  $("q").value = state.q;
  [META, BOOKS, TERMS, SYN, NORM, MANIFEST, TITLES] = await Promise.all([getJSON("meta.json"), getJSON("books.json"), getJSON("terms.json"), getJSON("syn.json").then(d => d.groups), getJSON("norm.json"), getJSON("segs/manifest.json"), getJSON("titles.json").catch(() => ({}))]);
  $("subtitle").textContent = META.subtitle || ""; $("stat").textContent = `고전 ${META.books}권 · 구절 ${Number(META.segments || 0).toLocaleString()} · 색인 ${META.built || ""}`;
  $("footer").innerHTML = `원문: 퍼블릭 도메인 고전 ${META.books}권(위키문헌·四庫全書·규장각·대영도서관 스캔 등) · 해석: GLM 초안 + 사람 검수(진행) · 오류 제보 <a href="mailto:${esc(META.report_email)}">${esc(META.report_email)}</a> · 색인 갱신 ${esc(META.built || "")} · <a href="https://github.com/WSuhyang/saju-classics-search">GitHub</a>`;
  const fld = $("field"); for (const k of Object.keys(BOOKS)) { const o = document.createElement("option"); o.value = BOOKS[k][0].field; o.textContent = k; fld.appendChild(o); }
  fld.value = state.field || ""; fillBooks(state.field);
  for (const e of META.eras || []) { const o = document.createElement("option"); o.value = e; o.textContent = e; $("era").appendChild(o); }
  for (const t of META.topics || []) { const o = document.createElement("option"); o.value = t.id; o.textContent = t.field ? `${t.label} [${t.field === "zimei-doushu" ? "자미" : "육효"}]` : t.label; $("topic").appendChild(o); }
  $("era").value = state.era || ""; $("book").value = state.book || ""; $("topic").value = state.topic || "";
  if (state.q && !location.hash) location.hash = "#search"; else route();
})().catch(e => { $("view").innerHTML = '<div class="empty">로딩 오류: ' + esc(e.message) + '</div>'; });
