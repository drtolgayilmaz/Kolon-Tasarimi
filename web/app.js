// KolonHesap web arayüzü. Hesap worker.js içindeki Python (kolonhesap.webapi) ile yapılır;
// bu dosya yalnız girdileri toplar ve sonuçları gösterir.
"use strict";

const $ = (id) => document.getElementById(id);
const STORE = "kolonhesap.proje.v1";
const THEME = "kolonhesap.tema";
const DIRTY = "kolonhesap.kirli";   // yerel kayıt dosyaya kaydedilmemiş değişiklik içeriyor mu
const BROKEN = "kolonhesap.proje.okunamayan";   // eski sürümün yedek anahtarı (bkz. BROKEN_LIST)

// ------------------------------------------------------------------ hesap motoru
const worker = new Worker("worker.js");
let seq = 0;
const waiting = new Map();
// Motor yüklenemezse (CDN yok, paket yok) yükleme kutusu hatayı ayrıntısıyla gösterir; bekleyen bütün
// istekler reddedilir, sonraki genel ileti ayrıntıyı ezmez.
let engineError = "";
function engineFailed(why) {
  if (!engineError) {
    engineError = why;
    $("loading").hidden = false;
    $("loading").classList.add("err");
    $("loading-text").textContent = "Hesap motoru yüklenemedi: " + why;
    setStatus("Motor yok", "bad");
  }
  for (const w of waiting.values()) w.reject(new Error(engineError));
  waiting.clear();
}
worker.onerror = (ev) => { ev.preventDefault(); engineFailed(ev.message || "worker.js çalıştırılamadı"); };
worker.onmessage = (ev) => {
  const m = ev.data;
  if (m.progress) { $("loading-text").textContent = m.progress; return; }
  if (m.fatal) { engineFailed(m.fatal); return; }
  if (m.ready) return;
  const w = waiting.get(m.id);
  if (!w) return;
  waiting.delete(m.id);
  if ("error" in m) w.reject(new Error(m.error)); else w.resolve(m.ok);
};
function rpc(fn, ...args) {
  return new Promise((resolve, reject) => {
    if (engineError) { reject(new Error(engineError)); return; }
    const id = ++seq;
    waiting.set(id, { resolve, reject });
    worker.postMessage({ id, fn, args });
  });
}

// ------------------------------------------------------------------ durum
let CAT = null;            // seçenek listeleri
let P = null;              // proje (.kolon biçimi)
let selected = -1;         // gösterilen yük
let last = null;           // son hesap sonucu
let dirty = false;         // son kayıttan beri değişti mi
function setDirty(v) {
  dirty = v;
  try { localStorage.setItem(DIRTY, v ? "1" : ""); } catch (e) { /* */ }
}
const undo = [], redo = [];
const view = { k: 1, ox: 0, oy: 0, fitted: false };
const clone = (o) => JSON.parse(JSON.stringify(o));
const fmtNum = (v) => (v === null || v === undefined ? "" : String(+v));

// İçinde boşluk olan metin sayı değildir. Dar ve
// bölünemez boşluk (U+00A0, U+202F, U+2009, U+2007) binlik ayırıcıdır: "1 000" tek sayıdır.
function parseNum(text) {
  let s = String(text).trim();
  if (!s) return NaN;
  if (/^[-+]?\d{1,3}([\u00a0\u202f\u2009\u2007]\d{3})+([.,]\d+)?$/.test(s)) s = s.replace(/[\u00a0\u202f\u2009\u2007]/g, "");
  const t = /^[-+]?\d*,\d+([eE][-+]?\d+)?$/.test(s) ? s.replace(",", ".") : s;   // "2,5", ",5", "3,5e-3"
  return /^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$/.test(t) ? Number(t) : NaN;
}

function setStatus(text, kind) {
  const el = $("status");
  el.textContent = text;
  el.className = "chip " + (kind || "");
}

// Her kalıcı değişiklik buradan geçer: geri al yığını, yerel kayıt ve hesap.
// editSeq her proje değişikliğinde artar: Python'dan gelen geç yanıt, istek gönderildikten sonra
// proje değiştiyse uygulanmaz.
let editSeq = 0;
let openSeq = 0;                       // her dosya seçiminde artar: yalnız en son seçilen açılır
// draftSeq her kullanıcı girdisinde (input olayı, henüz change gelmeden) artar. Proje değiştiren geç
// yanıt hem editSeq'i hem draftSeq'i denetler: yazılmakta olan metin eski bir yanıtla silinmez
//.
let draftSeq = 0;
document.addEventListener("input", () => { draftSeq++; }, true);
// syncForm yazılmakta olan (typing) kutunun metnine dokunmaz; yalnız o kutunun kendi change işlemi
// (committing) projeden yeniden doldurur.
let committing = null;
const keepsDraft = (el) => typing.has(el) && el !== committing;
function commit(mutate, { refit = false } = {}) {
  const before = JSON.stringify(P);
  mutate(P);
  if (JSON.stringify(P) === before) return;
  editSeq++;
  undo.push(before);
  if (undo.length > 200) undo.shift();
  redo.length = 0;
  setDirty(true);
  afterChange(refit);
}
let holdAutosave = false;              // okunamayan kayıt yedeklenemediyse üzerine yazılmaz
let brokenPending = null;              // yedeklenemeyen özgün kayıt metni (her yazmadan önce yeniden denenir)
function retryBrokenBackup() {
  if (brokenPending === null || !backupBroken(brokenPending)) return false;
  brokenPending = null;
  holdAutosave = false;
  return true;
}
// Yerel kayıt yapılamazsa (kota, gizli pencere) başlıkta kalıcı uyarı görünür.
function storeLocal() {
  if (holdAutosave) retryBrokenBackup();          // yer açıldıysa önce özgün kayıt yedeklenir
  let ok = !holdAutosave;
  if (ok) {
    try { localStorage.setItem(STORE, JSON.stringify(P)); } catch (e) { ok = false; }
  }
  const chip = $("store-chip");
  chip.hidden = ok;
  chip.title = holdAutosave ? "Okunamayan eski kayıt yedeklenemedi; üzerine yazılmasın diye otomatik kayıt kapalı. "
    + "Projeyi Kaydet ile indirin." : "Proje bu tarayıcıda saklanamadı (depolama dolu ya da kapalı). Kaydet ile indirin.";
}
function afterChange(refit) {
  storeLocal();
  if (refit) view.fitted = false;
  syncForm();
  draw();
  schedule();
}
function undoStep(stack, other) {
  if (!stack.length) return;
  other.push(JSON.stringify(P));
  P = JSON.parse(stack.pop());
  editSeq++;
  setDirty(true);
  clearBad();
  ed.sel = ed.hover = null;
  ed.draft = [];
  afterChange(false);
}

// ------------------------------------------------------------------ hesap zamanlaması
let timer = null, running = false, again = false;
// Hesap sıraya girdiği anda gösterilen sonuç eskidir: yeni sonuç gelene dek soluk ve "Hesaplanıyor…"
//. render ya da showError bu işareti kaldırır.
function schedule() {
  clearTimeout(timer);
  document.body.classList.add("stale");
  if (!typing.size) setStatus("Hesaplanıyor…", "busy");
  timer = setTimeout(() => { timer = null; run(); }, 250);
}
async function run() {
  if (ed.drag && ed.drag.moved) return;                // sürükleme bitince (finishEdit) hesaplanır
  if (running) { again = true; return; }
  if (inputErrors.size) {
    showError("Hatalı giriş: " + [...inputErrors].map(([k, why]) => `${k} ${why}`).join("; "), "Hatalı giriş", "bad");
    return;
  }
  running = true;
  setStatus("Hesaplanıyor…", "busy");
  const sent = JSON.stringify([P, selected]);
  try {
    const r = await rpc("compute", P, selected);
    if (JSON.stringify([P, selected]) !== sent) { again = true; return; }   // bu arada değişti: yeniden hesapla
    if (inputErrors.size) {                        // bu arada hatalı giriş yapıldı: eski sonuç "Güncel" sayılmaz
      showError("Hatalı giriş: " + [...inputErrors].map(([k, why]) => `${k} ${why}`).join("; "), "Hatalı giriş", "bad");
      return;
    }
    last = r;
    selected = last.selected;
    render();
  } catch (e) {
    showError(e.message, "Hata", "bad");
  } finally {
    running = false;
    if (again) { again = false; run(); }
  }
}

// ------------------------------------------------------------------ sonuçları gösterme
function showError(text, status, kind) {
  last = null;
  pruneTyping();
  setStatus(status, kind);
  renderCard(null, text);
  renderLoads();
  draw();
}

// Bir kutuya yazılıp henüz işlenmemiş (change gelmemiş) girdi varken sonuç eskidir: durum "Girdi
// değişti", sonuç soluk gösterilir; gelen hesap yanıtı bu durumu "Güncel"e çeviremez.
const typing = new Set();
function markTyping(el) {
  typing.add(el);
  document.body.classList.add("stale");
  setStatus("Girdi değişti", "busy");
}
function doneTyping(el) {
  if (!typing.delete(el) || typing.size) return;
  if (running || timer) {                      // hesap bekliyor: sonuç gelene dek eski kalır
    if (!inputErrors.size) setStatus("Hesaplanıyor…", "busy");
    return;
  }
  document.body.classList.remove("stale");
  // Hatalı giriş sürerken durum "Girdi değişti"de kalmaz.
  if (inputErrors.size) setStatus("Hatalı giriş", "bad");
  else if (last) setStatus(last.status, last.kind);
}
function pruneTyping() {               // tablo yeniden kurulunca kopan kutular beklenmez
  for (const el of typing) if (!el.isConnected) typing.delete(el);
  if (!typing.size && !timer && !again) document.body.classList.remove("stale");
}
function render() {
  const r = last;
  pruneTyping();
  setStatus(r.status, r.kind);
  if (typing.size) setStatus("Girdi değişti", "busy");
  $("bar-count").textContent = barCountText();
  renderCard(r.card, r.error, r.common);
  renderLoads();
  renderSection(r.section);
  resultKey = geomKey();                 // sonuç bu geometriye aittir (run, değişmiş girdinin sonucunu göstermez)
  draw();
}

function renderCard(c, error, common) {
  $("res-case").textContent = c ? `${c.case}\n${c.loads}` : "";
  $("res-big").textContent = c ? c.big : "—";
  $("res-calc").textContent = c ? c.calc : "";
  const sel = $("res-sel");
  sel.textContent = c ? c.sel : "";
  sel.className = "chip " + (c ? (c.sel_bad ? "bad" : "ok") : "");
  $("res-prov").textContent = c ? c.prov : "";
  $("res-rho").textContent = c ? c.rho : "";
  $("rho-bar").style.width = c ? `${(c.rho_frac * 100).toFixed(1)}%` : "0";
  const box = $("res-common");
  box.hidden = !common;
  if (common) { box.textContent = common.text; box.className = "msg " + common.kind; }
  const msgs = $("res-msgs");
  msgs.innerHTML = "";
  const list = c ? c.messages.slice() : [];
  if (error) list.unshift({ text: error, kind: "bad" });
  for (const m of list) {
    const d = document.createElement("div");
    d.className = "msg " + m.kind;
    d.textContent = m.text;
    msgs.appendChild(d);
  }
  const det = $("res-detail");
  det.innerHTML = "";
  if (c) for (const [k, v] of Object.entries(c.details)) addKV(det, k, v);
}

function addKV(table, k, v) {
  const tr = table.insertRow();
  tr.insertCell().textContent = k;
  tr.insertCell().textContent = v;
}

function renderSection(info) {
  const t = $("sec-info");
  t.innerHTML = "";
  if (info) for (const [k, v] of Object.entries(info)) addKV(t, k, v);
}

// ------------------------------------------------------------------ yük tablosu
const inputErrors = new Map();   // kutu adı -> neden ("sayı değil", aralık)
function renderLoads() {
  // Satır sayısı değişmedikçe tablo yeniden kurulmaz: yazılan hücre odağını kaybetmez.
  const body = document.querySelector("#loads tbody");
  if (body.rows.length !== P.loads.length) buildLoadRows(body);
  P.loads.forEach((lc, i) => {
    const tr = body.rows[i];
    tr.classList.toggle("sel", i === selected);
    tr.querySelectorAll("input").forEach((inp, j) => {
      if (inp !== document.activeElement && !inp.classList.contains("bad")) inp.value = fmtNum(lc[j]);
    });
    const res = tr.cells[4];
    const rr = last && last.rows[i];
    res.textContent = rr ? rr.text : "";
    res.classList.toggle("bad", !!(rr && rr.bad));
    res.classList.toggle("warn", !!(rr && rr.warn));
  });
}
// Tablo yeniden kurulurken (satır silme, yapıştırmayla uzama) hatalı hücrenin metni ve işareti
// satırıyla birlikte korunur; başka bir işlem onu kendiliğinden eski değere döndürmez.
// rowRemap: eski satır no -> yeni satır no (silinen satır için -1); bir kez kullanılır.
let rowRemap = null;
function buildLoadRows(body) {
  const remap = rowRemap || ((r) => r);
  rowRemap = null;
  const pending = [];
  body.querySelectorAll("input.bad").forEach((inp) => {
    const r = remap(+inp.dataset.row);
    if (r >= 0 && r < P.loads.length) pending.push([r, +inp.dataset.col, inp.value]);
  });
  body.innerHTML = "";
  for (const k of [...inputErrors.keys()]) if (k.startsWith("Yük ")) inputErrors.delete(k);
  P.loads.forEach((lc, i) => {
    const tr = body.insertRow();
    tr.insertCell().textContent = i + 1;
    for (let j = 0; j < 3; j++) {
      const inp = document.createElement("input");
      inp.inputMode = "decimal";
      inp.value = fmtNum(lc[j]);
      inp.dataset.row = i;
      inp.dataset.col = j;
      inp.setAttribute("aria-label", `Yük ${i + 1}, ${LOAD_COLS[j]}, ${j ? "kNm" : "kN"}`);
      inp.addEventListener("input", () => markTyping(inp));
      inp.addEventListener("blur", () => doneTyping(inp));
      inp.addEventListener("change", () => { editLoad(inp, i, j); doneTyping(inp); });
      inp.addEventListener("paste", (e) => pasteLoads(e, i, j));
      inp.addEventListener("focus", () => { inp.select(); pick(i); });
      tr.insertCell().appendChild(inp);
    }
    tr.insertCell().className = "res";
    const del = document.createElement("button");
    del.className = "del";
    del.type = "button";
    del.title = "Satırı sil";
    del.textContent = "✕";
    del.onclick = (e) => {
      e.stopPropagation();
      if (selected >= i) selected--;
      rowRemap = (r) => (r === i ? -1 : (r > i ? r - 1 : r));
      commit((p) => p.loads.splice(i, 1));
      rowRemap = null;
    };
    tr.insertCell().appendChild(del);
    tr.addEventListener("click", () => pick(i));
  });
  for (const [r, j, text] of pending) {
    const inp = body.rows[r].querySelectorAll("input")[j];
    inp.value = text;
    inp.classList.add("bad");
    inputErrors.set(`Yük ${r + 1} ${LOAD_COLS[j]}`, "sayı değil");
  }
}
function pick(i) {
  if (i === selected || i >= P.loads.length) return;
  selected = i;
  renderLoads();                         // vurgu hemen; sonuç hesaplanınca gelir
  schedule();
}
function editLoad(inp, i, j) {
  const v = parseNum(inp.value);
  const key = `Yük ${i + 1} ${LOAD_COLS[j]}`;
  if (!Number.isFinite(v)) {
    inp.classList.add("bad");
    inputErrors.set(key, "sayı değil");
    schedule();
    return;
  }
  inp.classList.remove("bad");
  inputErrors.delete(key);
  commit((p) => { p.loads[i][j] = v; });
  schedule();
}
// Panodaki tabloyu hücrelere ayırır. Sekme ya da ';' ile ayrılmış veride boş hücreler yerini korur
// (sütunlar kaymaz); kısa satırlar boş hücreyle tamamlanır. Boşlukla ayrılmış düz metinde her boşluk
// ayırır.
function splitClipboard(text) {
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  while (lines.length && lines[lines.length - 1] === "") lines.pop();
  const sep = text.includes("\t") ? "\t" : (text.includes(";") ? ";" : null);
  const split = /[^\S\u00a0\u202f\u2009\u2007]+/;        // binlik ayırıcı dar boşluk ayırmaz
  const rows = sep ? lines.map((ln) => ln.split(sep).map((c) => c.trim()))
    : lines.map((ln) => ln.replace(/^[ \t\f\v]+|[ \t\f\v]+$/g, "").split(split).filter((c) => c !== ""));
  const width = Math.max(0, ...rows.map((r) => r.length));
  return rows.map((r) => r.concat(Array(width - r.length).fill("")));
}
const LOAD_COLS = ["Nd", "Mxd", "Myd"];
// Düz boşlukla yazılmış binlik gruplara benzeyen satır ("1 000"): tek sayı mı ayrı hücreler mi belli
// değil; yapıştırma hiçbir hücreyi değiştirmez. Sekmeli veride sorulmaz.
function ambiguousGrouping(text) {
  if (/[\t;]/.test(text)) return null;
  for (const ln of text.replace(/\r/g, "\n").split("\n")) {
    const t = ln.replace(/^ +| +$/g, "");
    if (/^[-+]?\d{1,3}( \d{3})+([.,]\d+)?$/.test(t)) return t;
  }
  return null;
}
function pasteLoads(e, row, col) {
  const text = (e.clipboardData || window.clipboardData).getData("text");
  const body = text.replace(/(\r?\n)+$/, "");             // Excel tek hücrenin sonuna satır sonu ekler
  if (!body.trim()) { e.preventDefault(); return; }        // yalnız boşluk: geçerli değer silinmez
  const odd = ambiguousGrouping(body);
  if (odd !== null) {
    e.preventDefault();
    // "500 150 200" çoğu zaman üç hücredir ama 500150200 de olabilir: sorulur.
    const ok = confirm(`'${odd}' binlik ayırıcılı tek sayı mı, ayrı hücreler mi belli değil.\n\n`
      + `Ayrı hücreler olarak (${odd.split(/ +/).join(" | ")}) yapıştırılsın mı?\n\n`
      + "İptal: hiçbir şey değiştirilmez; tek sayıysa boşluksuz yazın.");
    if (!ok) return;
  }
  const single = odd === null && !/[\t\n;]/.test(body) && splitClipboard(body).every((r) => r.length <= 1);
  if (single) {
    // Tek hücre: metin imleçteki seçimin yerine yazılır, sayı kuralıyla okunur.
    e.preventDefault();
    const el = e.target;
    const start = el.selectionStart ?? el.value.length, end = el.selectionEnd ?? el.value.length;
    el.setRangeText(body.trim(), start, end, "end");
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    return;
  }
  e.preventDefault();
  const rows = splitClipboard(text);
  const width = rows.length ? rows[0].length : 0;
  const fail = (why) => alert(`${why}; hiçbir şey değiştirilmedi.`);
  if (!width) return;
  if (col + width > 3) { fail(`Yapıştırılan ${width} sütun ${LOAD_COLS[col]} sütunundan başlayınca tabloya sığmıyor`); return; }
  for (let k = 0; k < rows.length; k++) {
    for (let j = 0; j < width; j++) {
      const where = `${row + k + 1}. yükün ${LOAD_COLS[col + j]} hücresi`;
      if (rows[k][j] === "") { fail(`Yapıştırılan veride ${where} boş (sıfırsa 0 yazın)`); return; }
      if (!Number.isFinite(parseNum(rows[k][j]))) { fail(`Yapıştırılan veride ${where} sayı değil: ${rows[k][j]}`); return; }
    }
  }
  const vals = rows.map((r) => r.map(parseNum));
  commit((p) => {
    vals.forEach((r, k) => {
      const i = row + k;
      while (p.loads.length <= i) p.loads.push([0, 0, 0]);
      r.forEach((v, j) => { p.loads[i][col + j] = v; });
    });
  });
  // Yapıştırılan bütün hücreler yeni değeri gösterir, eski hata işaretleri kalkar (odaktaki dahil).
  const tb = document.querySelector("#loads tbody");
  if (tb.rows.length !== P.loads.length) buildLoadRows(tb);
  vals.forEach((r, k) => r.forEach((_, j) => {
    inputErrors.delete(`Yük ${row + k + 1} ${LOAD_COLS[col + j]}`);
    const cell = tb.rows[row + k].querySelectorAll("input")[col + j];
    cell.classList.remove("bad");
    cell.value = fmtNum(P.loads[row + k][col + j]);
  }));
  schedule();
  doneTyping(e.target);
}

// ------------------------------------------------------------------ formlar
const fields = {};   // id -> {get, set}
// Hatalı kutu: kırmızı, erişilebilir hata metni (title, aria-invalid) ve inputErrors kaydı birlikte.
function setBad(el, label, why) {
  el.classList.toggle("bad", !!why);
  el.setAttribute("aria-invalid", why ? "true" : "false");
  el.title = why ? `${label}: ${why}` : "";
  if (why) inputErrors.set(label, why); else inputErrors.delete(label);
}
function clearField(id, label) { setBad($(id), label, ""); }
function bindNumber(id, key, label, { scale = 1, nullable = false, after = null, check = null, onValid = null } = {}) {
  const el = $(id);
  el.addEventListener("input", () => markTyping(el));
  el.addEventListener("blur", () => doneTyping(el));
  el.addEventListener("change", () => {
    const v = parseNum(el.value);
    // Aralık dışı değer de projeye yazılmaz: yerel kayda geçip açılışta reddedilmesin.
    const range = CAT.ranges[key];
    const why = !Number.isFinite(v) ? "sayı değil"
      : (range && !(v / scale >= range[0] && v / scale <= range[1]))
        ? `${+(range[0] * scale).toPrecision(12)} ile ${+(range[1] * scale).toPrecision(12)} arasında olmalı` : "";
    const cross = !why && check ? check(v / scale) : "";
    setBad(el, label, why || cross);
    if (!(why || cross)) {
      committing = el;
      try { commit((p) => { const old = p[key]; p[key] = v / scale; if (after) after(p, old); }); }
      finally { committing = null; }
      if (onValid) onValid();               // ör. eşindeki ilişki hatası artık kalktıysa eşi de işlenir
    }
    schedule();
    doneTyping(el);
  });
  fields[id] = () => {
    if (!el.classList.contains("bad") && !keepsDraft(el) && !(nullable && P[key] === null))
      el.value = fmtNum(+(P[key] * scale).toPrecision(12));
  };
}
function bindCheck(id, key) {
  const el = $(id);
  el.addEventListener("change", () => commit((p) => { p[key] = el.checked; }));
  fields[id] = () => { el.checked = !!P[key]; };
}

function diamOption(id, d) {
  const sel = $(id);
  for (const o of [...sel.options]) if (o.dataset.extra && o.value !== String(d)) o.remove();
  if (d === null || [...sel.options].some((o) => o.value === String(d))) return;
  const o = new Option(`Φ${d} (dosyadan)`, String(d));
  o.dataset.extra = "1";
  const after = [...sel.options].find((x) => x.value !== "" && +x.value > d);
  sel.add(o, after || null);
}
function syncForm() {
  if (!keepsDraft($("name"))) $("name").value = P.name;
  if (!keepsDraft($("notes"))) $("notes").value = P.notes || "";
  // Devre dışı oran kutusu hata taşımaz (geri al ve dosya açma da buradan geçer); kutu aşağıdaki
  // döngüde projenin değerine döner.
  if (!P.code_checks) for (const [id, label] of [["rmin", "ρ min"], ["rmax", "ρ max"]]) clearField(id, label);
  for (const f of Object.values(fields)) f();
  const conOk = CAT.concrete[P.concrete_name] === P.fck;
  $("con").value = conOk ? P.concrete_name : "Özel";
  const stOk = CAT.steel[P.steel_name] === P.fyk;
  $("st").value = stOk ? P.steel_name : "Özel";
  $("fcd-on").checked = P.fcd_override !== null;
  $("fyd-on").checked = P.fyd_override !== null;
  $("fcd").disabled = P.fcd_override === null;
  $("fyd").disabled = P.fyd_override === null;
  // Otomatik dayanımdaki (devre dışı) kutu hata taşımaz: hesap, kayıt ve rapor kilitlenmez.
  if (P.fcd_override === null) clearField("fcd", "fcd");
  if (P.fyd_override === null) clearField("fyd", "fyd");
  // Yönetmelik kapalıyken bağlı ayarlar etkisizdir; seçim korunur.
  for (const id of ["ecc", "rmin", "rmax"]) $(id).disabled = !P.code_checks;
  if (P.fcd_override === null) $("fcd").value = (P.fck / 1.5).toFixed(2);
  if (P.fyd_override === null) $("fyd").value = (P.fyk / 1.15).toFixed(2);
  // Etkin tasarım dayanımları panel kapalıyken de görünür.
  const fcd = P.fcd_override ?? P.fck / 1.5, fyd = P.fyd_override ?? P.fyk / 1.15;
  const k1 = Math.min(0.85, Math.max(0.70, 0.85 - 0.006 * (P.fck - 25)));
  const tr = (v, d) => v.toFixed(d).replace(".", ",");
  const epsOff = Math.abs(P.eps_cu - 0.003) > 1e-12;
  $("mat-info").textContent = `Kullanılan: fcd ${tr(fcd, 2)} MPa${P.fcd_override !== null ? " (elle)" : ""} · `
    + `k1 ${tr(k1, 3)} · εcu ${String(P.eps_cu).replace(".", ",")}${epsOff ? " (TS500: 0,003)" : ""} · `
    + `fyd ${tr(fyd, 2)} MPa${P.fyd_override !== null ? " (elle)" : ""}`;
  $("mat-info").classList.toggle("warn-text", P.fcd_override !== null || P.fyd_override !== null || epsOff
    || P.fck > 50 || P.fck < 16);
  if (!$("dmin").classList.contains("bad")) {
    // Dosyadan gelen katalog dışı çap (ör. Φ19) geçici seçenekle gösterilir; boş seçim "Sınırsız"
    // sayılıp sınır kaybolmaz.
    diamOption("dmin", P.min_diameter);
    diamOption("dmax", P.max_diameter);
    $("dmin").value = String(P.min_diameter);
    $("dmax").value = P.max_diameter === null ? "" : String(P.max_diameter);
  }
  $("bar-count").textContent = barCountText();
  const [geom, off] = barGeomText();
  $("bar-geom").textContent = geom;
  $("bar-geom").classList.toggle("warn-text", off);
  $("btn-undo").disabled = !undo.length;
  $("btn-redo").disabled = !redo.length;
  if (last && last.rows.length !== P.loads.length) last.rows = [];
  renderLoads();
}

// Var olan donatının ölçülen yerleşimi (Python rebar.layout_stats ile aynı kural): en küçük merkez–sınır
// uzaklığı ve her sınır çevrimi boyunca ardışık merkezlerin aralığı. "Aralık" ve "Paspayı" hedeftir;
// var olan çubuklar onlarla yeniden yerleştirilmez.
function canonicalRing(ring) {
  let pts = ring.map((q) => [+q[0], +q[1]]);
  let area = 0;
  for (let i = 0; i < pts.length; i++) {
    const [x1, y1] = pts[i], [x2, y2] = pts[(i + 1) % pts.length];
    area += x1 * y2 - x2 * y1;
  }
  if (area < 0) pts.reverse();
  let k = 0;
  for (let i = 1; i < pts.length; i++) {
    if (pts[i][0] < pts[k][0] || (pts[i][0] === pts[k][0] && pts[i][1] < pts[k][1])) k = i;
  }
  return pts.slice(k).concat(pts.slice(0, k));
}
// Daire kirişi payı (Python rebar._edge_allowances): art arda en az 6 yumuşak (≤ 20°) köşeden oluşan eğri
// parçasındaki kenara L·α/8 (%1 fazlasıyla), öteki kenarlara 0.
function edgeAllowances(ring) {
  const n = ring.length, E = [], L = [], turn = [];
  for (let i = 0; i < n; i++) {
    const [x1, y1] = ring[i], [x2, y2] = ring[(i + 1) % n];
    E.push([x2 - x1, y2 - y1]);
    L.push(Math.hypot(x2 - x1, y2 - y1));
  }
  for (let i = 0; i < n; i++) {
    const p = E[(i - 1 + n) % n], e = E[i];
    turn.push(Math.abs(Math.atan2(p[0] * e[1] - p[1] * e[0], p[0] * e[0] + p[1] * e[1])));
  }
  const smooth = turn.map((t) => t > 1e-9 && t <= (20 * Math.PI) / 180);
  const inRun = new Array(n).fill(false);
  if (smooth.every(Boolean)) inRun.fill(true);
  else if (smooth.some(Boolean)) {
    const start = smooth.indexOf(false);
    let run = [];
    for (let k = 1; k <= n; k++) {
      const i = (start + k) % n;
      if (smooth[i]) run.push(i);
      else { if (run.length >= 6) for (const j of run) inRun[j] = true; run = []; }
    }
    if (run.length >= 6) for (const j of run) inRun[j] = true;
  }
  return L.map((l, i) => (inRun[i] && inRun[(i + 1) % n] ? ((l * Math.max(turn[i], turn[(i + 1) % n])) / 8) * 1.01 : 0));
}
function layoutStats(outer, holes, bars) {
  const rings = [outer, ...holes].filter((r) => r.length >= 3).map(canonicalRing);
  if (outer.length < 3 || !bars.length) return null;
  const allow = rings.map(edgeAllowances);
  const pos = [];
  let outside = 0;
  const signed = [];
  for (const [x, y] of bars) {
    let best = [Infinity, 0, 0], slack = 0;
    const ringDist = rings.map(() => Infinity);
    rings.forEach((ring, k) => {
      let run = 0;
      for (let i = 0; i < ring.length; i++) {
        const [x1, y1] = ring[i], [x2, y2] = ring[(i + 1) % ring.length];
        const dx = x2 - x1, dy = y2 - y1, L2 = dx * dx + dy * dy;
        const t = L2 === 0 ? 0 : Math.min(1, Math.max(0, ((x - x1) * dx + (y - y1) * dy) / L2));
        const dist = Math.hypot(x - x1 - t * dx, y - y1 - t * dy);
        ringDist[k] = Math.min(ringDist[k], dist);
        if (dist < best[0] - 1e-9) { best = [dist, k, run + t * Math.sqrt(L2)]; slack = allow[k][i]; }
        run += Math.sqrt(L2);
      }
    });
    // Beton dışında (geometry.bars_outside ile aynı kural): uzaklık negatif yazılır.
    const out = !(pointInPolygon(+x, +y, rings[0]) || ringDist[0] <= 1e-6)
      || rings.slice(1).some((h, j) => pointInPolygon(+x, +y, h) && ringDist[j + 1] > 1e-6);
    if (out) outside++;
    signed.push([out ? -best[0] : best[0], slack, out]);
    pos.push([best, +x, +y]);
  }
  let low = 0;
  for (let i = 1; i < signed.length; i++) if (signed[i][0] < signed[low][0]) low = i;
  const cover = Math.min(...pos.map((b) => b[0][0]));
  const limit = cover + Math.max(0.5 * cover, 10) + 1e-9;
  const groups = new Map();
  let inner = 0;                                 // beton dışındaki çubuk iç çubuk sayılmaz
  pos.forEach(([[dist, k, arc], x, y], i) => {
    if (dist > limit) { if (!signed[i][2]) inner++; return; }
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push([arc, x, y]);
  });
  const gaps = [];
  for (const items of groups.values()) {
    if (items.length < 2) continue;
    items.sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2]);
    for (let i = 0; i < items.length; i++) {
      if (items.length === 2 && i === 1) break;
      const [, x1, y1] = items[i], [, x2, y2] = items[(i + 1) % items.length];
      gaps.push(Math.hypot(x2 - x1, y2 - y1));
    }
  }
  let nearest = null;
  for (let i = 0; i < pos.length; i++) {
    for (let j = i + 1; j < pos.length; j++) {
      const d = Math.hypot(pos[i][1] - pos[j][1], pos[i][2] - pos[j][2]);
      if (nearest === null || d < nearest) nearest = d;
    }
  }
  const extra = [signed[low][1], outside];
  return gaps.length ? [signed[low][0], Math.min(...gaps), Math.max(...gaps), nearest, inner, ...extra]
    : [signed[low][0], null, null, nearest, inner, ...extra];
}
function barCountText() {
  const n = P.bars.length;
  return `${n} çubuk`;
}
// Donatı kartının altındaki ölçüm satırı; hedef paspayından ayrılan yerleşim uyarıyla gösterilir.
function barGeomText() {
  const st = P.bars.length <= 2000 ? layoutStats(P.outer, P.holes, P.bars) : null;
  if (!st) return ["", false];
  const [cover, lo, hi, nearest, inner, slack, outside] = st;
  const f = (v) => (Math.abs(v - Math.round(v)) < 0.05 ? v.toFixed(0) : v.toFixed(1)).replace(".", ",");
  let text = `Ölçülen: en küçük merkez paspayı ${f(cover)} mm`;
  if (lo !== null) text += ` · çevre boyunca ardışık aralık ${f(lo)}${hi - lo >= 0.05 ? "–" + f(hi) : ""} mm`;
  if (nearest !== null) text += ` · en yakın iki merkez ${f(nearest)} mm`;
  if (inner) text += ` · ${inner} iç çubuk (çevre aralığına katılmadı)`;
  if (outside) text += ` · ${outside} çubuk beton dışında`;
  // Daire kirişine göre ölçülen paspayı kiriş payı kadar küçük çıkabilir; hata sayılmaz.
  const off = outside > 0 || Math.abs(cover - P.cover) > 0.5 + slack;
  // Daire çok kenarlı çevreyle temsil edilir; kirişe göre ölçülen paspayının kaynağı yazılır.
  if (!off && slack > 0.05 && P.cover - cover > 0.05) text += " (daire çokgenle temsil edilir: kirişe göre ölçüldü, fark kiriş payı içinde)";
  if (off) text += ` · hedef paspayı ${f(P.cover)} mm: yerleşim hedeften farklı, yeniden yerleştirin`;
  return [text, off];
}
function gradeName(prefix, value) { return prefix + String(+value); }
// Paspayı ya da aralık kutusunda hata varken yerleşim üreten işlemler eski değeri kullanmaz.
function placementBlocked(needSpacing = true) {
  const bad = ["Paspayı", ...(needSpacing ? ["Aralık"] : [])].filter((k) => inputErrors.has(k));
  return bad.length ? `${bad.join(" ve ")} kutusunu düzeltin; yerleşim eski değerle yapılmadı.` : "";
}

function setupForm() {
  const tsel = $("tpl");
  for (const t of CAT.templates) tsel.add(new Option(t.title, t.key));
  tsel.addEventListener("change", buildTemplateFields);
  buildTemplateFields();
  for (const name of [...Object.keys(CAT.concrete), "Özel"]) $("con").add(new Option(name, name));
  for (const name of [...Object.keys(CAT.steel), "Özel"]) $("st").add(new Option(name, name));
  for (const d of CAT.diameters) $("dmin").add(new Option("Φ" + d, String(d)));
  $("dmax").add(new Option("Sınırsız", ""));
  for (const d of CAT.diameters) $("dmax").add(new Option("Φ" + d, String(d)));
  $("model-name").textContent = `KolonHesap ${CAT.app_version} · Hesap modeli ${CAT.calc_model}`;

  // Ad ve notlar da yazılırken taslak sayılır: geç yanıt onları ezmez.
  for (const [id, set] of [["name", (p, v) => { p.name = v.trim() || "Kolon"; }], ["notes", (p, v) => { p.notes = v; }]]) {
    const el = $(id);
    el.addEventListener("input", () => markTyping(el));
    el.addEventListener("blur", () => doneTyping(el));
    el.addEventListener("change", () => {
      committing = el;
      try { commit((p) => set(p, el.value)); } finally { committing = null; }
      doneTyping(el);
    });
  }
  bindNumber("cover", "cover", "Paspayı");
  bindNumber("spacing", "spacing", "Aralık");
  bindCheck("hole-bars", "hole_bars");
  // Dayanım elle değişip standart sınıfınkinden ayrılınca ad "B…"/"Ç…" olur.
  // Dayanım değişince elle girilmiş fcd/fyd otomatik değere döner: eski sınıfın değeri yeni sınıfla
  // kullanılmasın. Kullanıcı isterse Gelişmiş'ten yeniden elle girer.
  bindNumber("fck", "fck", "fck", { after: (p, old) => {
    if (p.fck !== old) p.fcd_override = null;
    if (CAT.concrete[p.concrete_name] !== p.fck && (p.concrete_name in CAT.concrete || p.concrete_name === "Özel")) {
      p.concrete_name = gradeName("B", p.fck);
    } else if (!(p.concrete_name in CAT.concrete)) p.concrete_name = gradeName("B", p.fck);
  } });
  bindNumber("fyk", "fyk", "fyk", { after: (p, old) => {
    if (p.fyk !== old) p.fyd_override = null;
    if (!(p.steel_name in CAT.steel) || CAT.steel[p.steel_name] !== p.fyk) p.steel_name = gradeName("Ç", p.fyk);
  } });
  bindNumber("eps", "eps_cu", "εcu");
  // Yönetmelik kapanınca oran kutuları devre dışı kalır: içlerindeki hatalı taslak projenin değerine
  // döner, hesabı kilitlemez. Bu dinleyici bindCheck'ten önce çalışır.
  $("code").addEventListener("change", () => {
    if ($("code").checked) return;
    for (const [id, label] of [["rmin", "ρ min"], ["rmax", "ρ max"]]) clearField(id, label);
  });
  bindCheck("code", "code_checks");
  bindCheck("ecc", "min_eccentricity");
  bindCheck("deduct", "deduct_displaced_concrete");
  // İlişkili sınırlar: ters çift projeye (ve yerel kayda) yazılmaz, kutuda hata olarak kalır.
  const recheck = (id, label, why) => {
    if (inputErrors.get(label) === why) $(id).dispatchEvent(new Event("change"));   // bekleyen değer yeniden denenir
  };
  bindNumber("rmin", "rho_min", "ρ min", { scale: 100, check: (v) => (v > P.rho_max ? "ρ max'tan büyük olamaz" : ""),
    onValid: () => recheck("rmax", "ρ max", "ρ min'den küçük olamaz") });
  bindNumber("rmax", "rho_max", "ρ max", { scale: 100, check: (v) => (v < P.rho_min ? "ρ min'den küçük olamaz" : ""),
    onValid: () => recheck("rmin", "ρ min", "ρ max'tan büyük olamaz") });
  bindNumber("fcd", "fcd_override", "fcd", { nullable: true });
  bindNumber("fyd", "fyd_override", "fyd", { nullable: true });

  // Standart sınıf seçilince dayanım onunkidir; dayanım elle değişince ad "B…"/"Ç…" olur.
  // Standart sınıf seçilince dayanım kutusundaki ve elle dayanım kutusundaki hata da kalkar: kutu
  // sınıfın değerini gösterir. Sınıf kimliği değişince (dayanım aynı kalsa da,
  // B420C -> S420) elle girilen tasarım dayanımı otomatiğe döner.
  $("con").addEventListener("change", () => {
    const n = $("con").value;
    if (n in CAT.concrete) { clearField("fck", "fck"); clearField("fcd", "fcd"); }
    commit((p) => {
      if (n in CAT.concrete) {
        if (p.fck !== CAT.concrete[n] || p.concrete_name !== n) p.fcd_override = null;
        p.concrete_name = n; p.fck = CAT.concrete[n];
      } else {                                 // "Özel": sınıf değişti, elle fcd de sıfırlanır
        if (p.concrete_name !== gradeName("B", p.fck)) p.fcd_override = null;
        p.concrete_name = gradeName("B", p.fck);
      }
    });
    syncForm();
    schedule();
  });
  $("st").addEventListener("change", () => {
    const n = $("st").value;
    if (n in CAT.steel) { clearField("fyk", "fyk"); clearField("fyd", "fyd"); }
    commit((p) => {
      if (n in CAT.steel) {
        if (p.fyk !== CAT.steel[n] || p.steel_name !== n) p.fyd_override = null;
        p.steel_name = n; p.fyk = CAT.steel[n];
      } else {
        if (p.steel_name !== gradeName("Ç", p.fyk)) p.fyd_override = null;
        p.steel_name = gradeName("Ç", p.fyk);
      }
    });
    syncForm();
    schedule();
  });
  $("fcd-on").addEventListener("change", () => { clearField("fcd", "fcd"); schedule(); });
  $("fyd-on").addEventListener("change", () => { clearField("fyd", "fyd"); schedule(); });
  $("fcd-on").addEventListener("change", () => commit((p) => {
    p.fcd_override = $("fcd-on").checked ? +(p.fck / 1.5).toFixed(2) : null;
  }));
  $("fyd-on").addEventListener("change", () => commit((p) => {
    p.fyd_override = $("fyd-on").checked ? +(p.fyk / 1.15).toFixed(2) : null;
  }));
  $("mat-adv").addEventListener("click", () => {
    const box = $("mat-adv-box");
    box.hidden = !box.hidden;
    $("mat-adv").classList.toggle("on", !box.hidden);
  });
  const diamPair = () => {
    const lo = +$("dmin").value, hi = $("dmax").value === "" ? null : +$("dmax").value;
    if (!(lo > 0) || (hi !== null && !(hi > 0))) { syncForm(); return; }   // seçimsiz kutu: proje değişmez
    const why = hi !== null && lo > hi ? "en büyük çaptan büyük olamaz" : "";
    setBad($("dmin"), "En küçük çap", why);
    $("dmax").classList.toggle("bad", !!why);
    if (!why) commit((p) => { p.min_diameter = lo; p.max_diameter = hi; });
    schedule();
  };
  $("dmin").addEventListener("change", diamPair);
  $("dmax").addEventListener("change", diamPair);

  $("load-add").addEventListener("click", () => {
    // Hatalı yük hücresi varken satır eklenmez: yeni satır o hücrenin eski değerini kopyalardı.
    const bad = document.querySelector("#loads input.bad");
    if (bad) {
      alert("Satır eklenmedi; önce hatalı yük hücresini düzeltin.");
      bad.focus();
      return;
    }
    const prev = P.loads.length ? P.loads[P.loads.length - 1] : [0, 0, 0];
    selected = P.loads.length;                 // tablo yeni satır seçili kurulur
    commit((p) => p.loads.push(prev.slice()));
    const el = document.querySelector(`#loads input[data-row="${P.loads.length - 1}"][data-col="0"]`);
    if (el) { el.focus(); el.select(); }
  });

  $("tpl-apply").addEventListener("click", applyTemplate);
  $("btn-auto").addEventListener("click", async () => {
    const blocked = placementBlocked();
    showMsg("bar-err", blocked);
    if (blocked) return;
    const asked = editSeq;
    try {
      const r = await rpc("auto_bars", P);
      if (editSeq !== asked) { showMsg("bar-err", "Proje bu arada değişti; otomatik yerleşim uygulanmadı."); return; }
      if (r.error) { showMsg("bar-err", r.error); return; }
      commit((p) => { p.bars = r.bars; });
    } catch (e) { showMsg("bar-err", e.message); }
  });
  $("btn-clear-bars").addEventListener("click", () => commit((p) => { p.bars = []; }));
  $("btn-coords").addEventListener("click", openCoords);
  $("coords-form").addEventListener("submit", applyCoords);
  $("c-cancel").addEventListener("click", () => $("dlg-coords").close());
  $("dlg-coords").addEventListener("close", () => { coordsSession++; });
}

function showMsg(id, text) {
  const el = $(id);
  el.textContent = text;
  el.hidden = !text;
}

const tplValues = {};
// Her Uygula, şablon türü ya da alan değişikliği önceki isteği geçersiz kılar: yalnız son istek
// uygulanır ya da hata gösterir.
let tplSeq = 0;
function buildTemplateFields() {
  const t = CAT.templates.find((x) => x.key === $("tpl").value);
  const box = $("tpl-fields");
  box.innerHTML = "";
  for (const f of t.fields) {
    const lab = document.createElement("label");
    lab.textContent = f.label;
    lab.htmlFor = "tpl-" + f.key;
    const span = document.createElement("span");
    span.className = "num";
    const inp = document.createElement("input");
    inp.inputMode = "decimal";
    inp.dataset.key = f.key;
    inp.id = "tpl-" + f.key;
    inp.value = fmtNum(tplValues[t.key + "." + f.key] ?? f.default);
    inp.addEventListener("input", () => { tplSeq++; });
    inp.addEventListener("change", () => {
      const v = parseNum(inp.value);
      if (Number.isFinite(v)) tplValues[t.key + "." + f.key] = v;
    });
    const unit = document.createElement("i");
    unit.textContent = "mm";
    span.append(inp, unit);
    box.append(lab, span);
  }
  tplSeq++;
  showMsg("tpl-err", "");
}

async function applyTemplate() {
  const key = $("tpl").value;
  const params = {};
  for (const inp of $("tpl-fields").querySelectorAll("input")) {
    const v = parseNum(inp.value);
    if (!Number.isFinite(v)) { showMsg("tpl-err", `'${inp.dataset.key}' sayı olmalı`); return; }
    params[inp.dataset.key] = v;
  }
  const withBars = $("tpl-bars").checked;
  const blocked = withBars ? placementBlocked() : "";
  if (blocked) { showMsg("tpl-err", blocked); return; }
  const asked = editSeq, mine = ++tplSeq;
  showMsg("tpl-err", "");
  try {
    const r = await rpc("make_template", key, params, P.cover, P.spacing, withBars, P.hole_bars);
    if (mine !== tplSeq) return;                 // daha yeni bir istek ya da alan değişikliği var
    if (editSeq !== asked) { showMsg("tpl-err", "Proje bu arada değişti; şablon uygulanmadı."); return; }
    if (r.error) { showMsg("tpl-err", r.error); return; }
    showMsg("tpl-err", "");
    commit((p) => { p.outer = r.outer; p.holes = r.holes; p.bars = r.bars; }, { refit: true });
  } catch (e) { if (mine === tplSeq) showMsg("tpl-err", e.message); }
}

// ------------------------------------------------------------------ koordinatlar diyaloğu
const fmtPts = (pts) => pts.map((q) => `${fmtNum(q[0])}\t${fmtNum(q[1])}`).join("\n");
// Koordinat satırı: sekme ya da ';' ile (boş hücre yerini korur), boşlukla ya da tek virgülle
// ("x, y", "x,y") ayrılmış iki sayı. Virgüllü ondalık yalnız sekme, ';' ya da boşlukla ayrılmışken okunur.
// Dar ve bölünemez boşluk (U+00A0, U+202F, U+2009, U+2007) ayırıcı değil, sayı kuralındaki gibi binlik
// ayırıcıdır: "1 000" (U+202F) tek sayıdır ve satır "iki sayı değil" diye reddedilir; eskiden (1, 0)
// koordinatı oluyordu. Ayırıcılar sekme, noktalı virgül, düz boşluk ve tek virgüldür.
function splitPair(line) {
  if (/[\t;]/.test(line)) return line.split(/[\t;]/).map((c) => c.trim());   // baştaki/sondaki boş hücre de sayılır
  const s = line.trim();
  const ws = s.split(/ +/);
  if (ws.length === 2 && ws.every((c) => Number.isFinite(parseNum(c)))) return ws;
  if ((s.match(/,/g) || []).length === 1) return s.split(",").map((c) => c.trim());
  return ws;
}
function parsePts(text, label) {
  const out = [];
  text.replace(/\r/g, "").split("\n").forEach((line, k) => {
    if (!line.trim()) return;
    // Dar/bölünemez binlik ayırıcılı satır bütünüyle tek bir sayıysa ("1\u202f000,600" = 1000,6) virgül
    // kendiliğinden x/y ayırıcısı yapılmaz: tek sütunlu ondalık veri sessizce kesite dönüşüyordu
    //. Kullanıcı ayırıcıyı açıkça yazar (sekme, ';' ya da ", ").
    if (!/[\t;]/.test(line) && line.includes(",") && /[\u00a0\u202f\u2009\u2007]/.test(line)
        && Number.isFinite(parseNum(line)))
      throw new Error(`${label}, satır ${k + 1}: "${line.trim()}" belirsiz; tek sayı (${fmtNum(parseNum(line))}) `
        + `olarak da okunabilir. x ve y'yi sekme, ';' ya da ", " ile ayırın.`);
    const cells = splitPair(line);
    const v = cells.map(parseNum);
    if (cells.length === 2 && cells.some((c) => c === "")) throw new Error(`${label}, satır ${k + 1}: boş koordinat`);
    if (v.length !== 2 || !v.every(Number.isFinite)) throw new Error(`${label}, satır ${k + 1}: "${line.trim()}" iki sayı değil`);
    out.push(v);
  });
  return out;
}
let coordsSession = 0;                 // pencere her açılış/kapanışta ve her Uygula isteğinde yenilenir
function openCoords() {
  coordsSession++;
  $("c-outer").value = fmtPts(P.outer);
  $("c-holes").value = P.holes.map(fmtPts).join("\n\n");
  $("c-bars").value = fmtPts(P.bars);
  $("c-pairs").value = "";
  showMsg("c-err", "");
  $("dlg-coords").showModal();
}
// Form gönderimi (Uygula ya da tek satırlı kutuda Enter) buraya gelir. Yanıt gelmeden
// pencere kapanır, yeni bir Uygula başlar ya da proje değişirse yanıt atılır.
async function applyCoords(e) {
  e.preventDefault();
  const session = ++coordsSession, asked = editSeq;
  try {
    const outer = parsePts($("c-outer").value, "Dış çevre");
    const holes = $("c-holes").value.replace(/\r/g, "").split(/\n\s*\n/).map((b, k) => parsePts(b, `Boşluk ${k + 1}`))
      .filter((h) => h.length);
    const bars = parsePts($("c-bars").value, "Donatı");
    if ($("c-pairs").value.trim() && inputErrors.has("Aralık")) throw new Error("Ara çubuklar için Aralık kutusunu düzeltin.");
    const r = await rpc("set_geometry", outer, holes, bars, $("c-pairs").value, P.spacing);
    if (session !== coordsSession || !$("dlg-coords").open) return;
    if (editSeq !== asked) { showMsg("c-err", "Proje bu arada değişti; koordinatlar uygulanmadı."); return; }
    if (r.error) { showMsg("c-err", r.error); return; }
    commit((p) => { p.outer = r.outer; p.holes = r.holes; p.bars = r.bars; }, { refit: true });
    $("dlg-coords").close();
  } catch (err) { showMsg("c-err", err.message); }
}

// ------------------------------------------------------------------ çizim
const svg = $("svg");
const NS = "http://www.w3.org/2000/svg";
const sx = (x) => view.ox + x * view.k;
const sy = (y) => view.oy - y * view.k;
const mx = (px) => (px - view.ox) / view.k;
const my = (py) => (view.oy - py) / view.k;

// Araçlar ve kuralları (yapışma, isabet, sürükleme eşikleri, dizi çubuk sayısı) kesit çizim tuvalinin kurallarıdır.
const TOOLS = {
  select: { name: "Seç / taşı", key: "V", hint: "Köşe ya da donatıyı sürükle · kenara çift tıkla: köşe ekle · boşluğu "
    + "tıklayıp sürükle · Del / ⌫: sil · seçiliyken koordinat yaz: taşı · boş alanı sürükle: kaydır" },
  polygon: { name: "Çokgen", key: "P", hint: "Köşelere tıkla ya da sayı yaz (x y, @dx dy) · ilk noktaya tıkla / çift tıkla "
    + "/ Enter / sağ tık: kapat · Shift: yatay-dikey · ⌫: son noktayı kaldır · Esc: iptal" },
  rect: { name: "Dikdörtgen", key: "R", hint: "Bir köşeden karşı köşeye sürükle ya da iki köşeye tıkla · ya da iki nokta yaz "
    + "(ör. 0 0, sonra @400 600)" },
  circle: { name: "Daire", key: "C", hint: "Merkezden sürükle ya da merkeze ve çembere tıkla · ya da merkezi yaz, sonra "
    + "yarıçapı (ör. 250 ya da 250,5)" },
  hole: { name: "Boşluk", key: "H", hint: "Boşluğun köşelerine tıkla ya da sayı yaz · ilk noktaya tıkla / çift tıkla / "
    + "Enter: kapat · içinde kalan donatı silinir" },
  bar: { name: "Donatı", key: "B", hint: "Donatı koymak için tıkla · koordinat da yazılabilir (x y)" },
  barline: { name: "Donatı dizisi", key: "L", hint: "Başlangıç ve bitişe tıkla: Donatı kartındaki aralığa göre eşit "
    + "dağıtılmış donatı dizisi" },
};
const TOOL_ICONS = {
  select: '<path d="M5 3l10 7.5-4.6.9 2.9 5.6-2 1-2.9-5.6L5 15.5z"/>',
  polygon: '<path d="M4 16l2-11 9-2 2.5 9-7.5 5z"/>',
  rect: '<rect x="3.5" y="5" width="13" height="10"/>',
  circle: '<circle cx="10" cy="10" r="6.5"/>',
  hole: '<rect x="2.5" y="3.5" width="15" height="13"/><rect x="7" y="8" width="6" height="4.5" stroke-dasharray="2 1.5"/>',
  bar: '<circle cx="10" cy="10" r="3.5" fill="currentColor"/>',
  barline: '<circle cx="4" cy="15" r="2" fill="currentColor"/><circle cx="10" cy="10" r="2" fill="currentColor"/>'
    + '<circle cx="16" cy="5" r="2" fill="currentColor"/>',
};
const DRAW_TOOLS = ["polygon", "rect", "circle", "hole", "bar", "barline"];
const DYN_KEYS = "0123456789-+.,@";
const DYN_OFFSET = [18, 46];       // px; koordinat kutusu imlecin sağ altında
const MAX_ARRAY_BARS = 2000;       // tek bir donatı dizisinde en çok çubuk
const BAR_MIN_DISTANCE = 1.0;      // mm; bundan yakın iki nokta aynı sayılır
const COORD_LIMIT = 1e9;           // mm; yazılan koordinatın en büyük mutlak değeri

const ed = {
  tool: "select", draft: [], cursor: null, snapKind: "", sel: null, hover: null, drag: null, pan: null,
  userView: false, grid: 50, snapGrid: true, snapVertex: true, showResult: true, showNum: false, dynFollow: true,
  dynEditing: false, dynPoint: null, mouse: null, space: false, msg: "", msgBad: false, busy: false,
};
let resultKey = null;              // sonucun hesaplandığı geometri (değişince sonuç çizilmez)
const geomKey = () => JSON.stringify([P.outer, P.holes, P.bars]);

// ---------------------------------------------------------------- iletiler ve araç seçimi
function say(text, bad = false) {
  ed.msg = text || "";
  ed.msgBad = bad;
  const m = $("stage-msg");
  m.textContent = ed.msg || TOOLS[ed.tool].hint;
  m.title = m.textContent;
  m.classList.toggle("bad", !!ed.msg && bad);
}
function setTool(t) {
  dynClose();
  ed.tool = t;
  ed.draft = [];
  ed.drag = null;
  ed.hover = null;
  if (t !== "select") ed.sel = null;
  for (const b of $("tools").querySelectorAll("button")) b.classList.toggle("on", b.dataset.tool === t);
  say("");
  setCursorClass();
  draw();
}
function buildTools() {
  const box = $("tools");
  for (const [key, t] of Object.entries(TOOLS)) {
    const b = document.createElement("button");
    b.type = "button";
    b.dataset.tool = key;
    b.title = `${t.name} (${t.key})`;
    b.innerHTML = `<svg viewBox="0 0 20 20">${TOOL_ICONS[key]}</svg><kbd>${t.key}</kbd>`;
    b.addEventListener("click", () => setTool(key));
    box.appendChild(b);
    if (key === "select" || key === "hole") box.appendChild(document.createElement("hr"));
  }
  for (const g of [5, 10, 25, 50, 100, 250]) $("grid-size").add(new Option(`${g} mm`, String(g)));
  $("grid-size").value = String(ed.grid);
  $("grid-size").addEventListener("change", () => { ed.grid = +$("grid-size").value; draw(); });
  const pill = (id, prop) => {
    const b = $(id);
    b.classList.toggle("on", ed[prop]);
    b.addEventListener("click", () => { ed[prop] = !ed[prop]; b.classList.toggle("on", ed[prop]); dynFollow(); draw(); });
  };
  pill("pill-grid", "snapGrid");
  pill("pill-vertex", "snapVertex");
  pill("pill-result", "showResult");
  pill("pill-num", "showNum");
  pill("pill-dyn", "dynFollow");
}
function setCursorClass() {
  svg.classList.toggle("draw", ed.tool !== "select");
  svg.classList.toggle("hover", ed.tool === "select" && !!ed.hover);
}

// ---------------------------------------------------------------- geometri yardımcıları
const polyOf = (pid) => (pid === -1 ? P.outer : P.holes[pid]);
const sameKey = (a, b) => !!a && !!b && a.length === b.length && a.every((v, i) => v === b[i]);
const shortNum = (v) => { const s = v.toFixed(1).replace(/\.0$/, ""); return s === "-0" ? "0" : s; };
const fmtMM = (v) => v.toLocaleString("tr-TR", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
function pointInPolygon(x, y, poly) {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i], [xj, yj] = poly[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}
function validSel(s) {
  if (!s) return null;
  if (s[0] === "v") { const p = polyOf(s[1]); return p && s[2] < p.length ? s : null; }
  if (s[0] === "b") return s[1] < P.bars.length ? s : null;
  if (s[0] === "h") return s[1] < P.holes.length ? s : null;
  return null;
}
function local(e) {
  const r = svg.getBoundingClientRect();
  return [e.clientX - r.left, e.clientY - r.top];
}

// ---------------------------------------------------------------- yapışma ve isabet
function vertexCandidates(exclude) {
  const out = [];
  P.outer.forEach((p, i) => { if (!sameKey(exclude, ["v", -1, i])) out.push(p); });
  P.holes.forEach((h, k) => h.forEach((p, i) => { if (!sameKey(exclude, ["v", k, i])) out.push(p); }));
  out.push(...ed.draft);
  if (["bar", "barline", "select"].includes(ed.tool)) {
    P.bars.forEach((b, i) => { if (!sameKey(exclude, ["b", i])) out.push(b); });
  }
  return out;
}
function snap(px, py, shift = false, exclude = null, base = null) {
  let x = mx(px), y = my(py);
  ed.snapKind = "";
  if (ed.snapVertex && !shift) {
    let best = null, bd = 10;
    for (const p of vertexCandidates(exclude)) {
      const d = Math.hypot(sx(p[0]) - px, sy(p[1]) - py);
      if (d < bd) { best = p; bd = d; }
    }
    if (best) { ed.snapKind = "köşe"; return [+best[0], +best[1]]; }
  }
  if (ed.snapGrid) {
    x = Math.round(x / ed.grid) * ed.grid + 0;
    y = Math.round(y / ed.grid) * ed.grid + 0;
    ed.snapKind = "ızgara";
  }
  base = base || (ed.draft.length ? ed.draft[ed.draft.length - 1] : null);
  if (shift && base) {
    if (Math.abs(x - base[0]) >= Math.abs(y - base[1])) y = base[1]; else x = base[0];
    ed.snapKind = "dik";
  }
  return [x, y];
}
function hitVertex(px, py) {
  let best = null, bd = 9;
  [[-1, P.outer], ...P.holes.map((h, k) => [k, h])].forEach(([pid, poly]) => poly.forEach((p, i) => {
    const d = Math.hypot(sx(p[0]) - px, sy(p[1]) - py);
    if (d < bd) { best = ["v", pid, i]; bd = d; }
  }));
  return best;
}
const barRadiusPx = () => Math.max(3, (selectedDiameter() / 2) * view.k);
function hitBar(px, py) {
  let best = null, bd = Math.max(barRadiusPx(), 7);
  P.bars.forEach((b, i) => {
    const d = Math.hypot(sx(b[0]) - px, sy(b[1]) - py);
    if (d <= bd) { best = ["b", i]; bd = d; }
  });
  return best;
}
function hitEdge(px, py) {
  const x = mx(px), y = my(py);
  let best = null, bd = 7 / view.k;
  [[-1, P.outer], ...P.holes.map((h, k) => [k, h])].forEach(([pid, poly]) => {
    const n = poly.length;
    for (let i = 0; i < n; i++) {
      const [x1, y1] = poly[i], [x2, y2] = poly[(i + 1) % n];
      const dx = x2 - x1, dy = y2 - y1, L2 = dx * dx + dy * dy;
      if (!L2) continue;
      const s = Math.max(0, Math.min(1, ((x - x1) * dx + (y - y1) * dy) / L2));
      const qx = x1 + s * dx, qy = y1 + s * dy;
      const d = Math.hypot(x - qx, y - qy);
      if (d < bd) { best = [pid, i + 1, [qx, qy]]; bd = d; }
    }
  });
  return best;
}
function hitHole(px, py) {
  const x = mx(px), y = my(py);
  const k = P.holes.findIndex((h) => h.length >= 3 && pointInPolygon(x, y, h));
  return k >= 0 ? ["h", k] : null;
}

// ---------------------------------------------------------------- düzenleme işlemleri
function finishEdit(before) {          // sürükleme bitti: tek geri al adımı
  editSeq++;
  undo.push(before);
  if (undo.length > 200) undo.shift();
  redo.length = 0;
  setDirty(true);
  afterChange(false);
}
function emitSelection() {
  const s = ed.sel;
  if (!s) { say(""); return; }
  if (s[0] === "v") {
    const [x, y] = polyOf(s[1])[s[2]];
    const where = s[1] === -1 ? "dış çevre" : `boşluk ${s[1] + 1}`;
    say(`Köşe ${s[2] + 1} (${where}):  x = ${x.toFixed(1)},  y = ${y.toFixed(1)} mm  ·  yeni konum yazılabilir`);
  } else if (s[0] === "b") {
    const [x, y] = P.bars[s[1]];
    say(`Donatı ${s[1] + 1}:  x = ${x.toFixed(1)},  y = ${y.toFixed(1)} mm  ·  yeni konum yazılabilir`);
  } else {
    say(`Boşluk ${s[1] + 1} seçili  ·  sürükleyerek taşı, Del / ⌫ ile sil`);
  }
}
function deleteSelection() {
  const s = validSel(ed.sel);
  if (!s) return;
  if (s[0] === "v" && polyOf(s[1]).length <= 3) {
    if (s[1] === -1) { say("Dış çevre en az 3 köşe olmalı", true); return; }
    commit((p) => { p.holes.splice(s[1], 1); });
  } else if (s[0] === "v") {
    commit((p) => { (s[1] === -1 ? p.outer : p.holes[s[1]]).splice(s[2], 1); });
  } else if (s[0] === "b") {
    commit((p) => { p.bars.splice(s[1], 1); });
  } else {
    commit((p) => { p.holes.splice(s[1], 1); });
  }
  ed.sel = null;
  say("");
  draw();
}
// Kenara köşe ekler; yeni köşe daima kenarın üzerindedir (kesit değişmez). Izgara açıksa ızgara
// noktasının kenar üzerindeki izdüşümü kullanılır.
function splitEdge(px, py, pid, idx, point) {
  const poly = polyOf(pid);
  const a = poly[idx - 1], b = poly[idx % poly.length];
  const dx = b[0] - a[0], dy = b[1] - a[1], L2 = dx * dx + dy * dy;
  const clear = (q) => Math.min(Math.hypot(q[0] - a[0], q[1] - a[1]), Math.hypot(q[0] - b[0], q[1] - b[1])) >= BAR_MIN_DISTANCE;
  let q = point;
  if (ed.snapGrid) {
    const [gx, gy] = snap(px, py);
    const s = Math.max(0, Math.min(1, ((gx - a[0]) * dx + (gy - a[1]) * dy) / L2));
    const g = [a[0] + s * dx, a[1] + s * dy];
    if (clear(g)) q = g;
  }
  if (!clear(q)) { say("Burada zaten bir köşe var", true); return; }
  commit((p) => { (pid === -1 ? p.outer : p.holes[pid]).splice(idx, 0, [q[0], q[1]]); });
  ed.sel = ["v", pid, idx];
  emitSelection();
  draw();
}
// Python'a sorulan çizim işlemi dönene kadar araç, taslak ya da kesit değiştiyse sonuç uygulanmaz.
const editState = () => JSON.stringify([ed.tool, ed.draft, P.outer, P.holes, P.bars]);
async function finishPolygon() {
  if (ed.busy) return;
  const kind = ed.tool === "hole" ? "hole" : "outer";
  const asked = editState();
  ed.busy = true;
  let r;
  try {
    r = await rpc("finish_polygon", kind, ed.draft, P.outer, P.holes, P.bars);
  } catch (e) {
    r = { error: e.message };
  } finally {
    ed.busy = false;
  }
  if (editState() !== asked) return;                       // beklerken araç, taslak ya da kesit değişti
  if (r.error) { say(r.error, true); draw(); return; }      // taslak korunur, düzeltilebilir
  ed.draft = [];
  ed.sel = null;
  commit((p) => { p.outer = r.outer; p.holes = r.holes; p.bars = r.bars; });
  say(r.message);
}
function makeRect(p0, p1) {
  const xa = Math.min(p0[0], p1[0]), xb = Math.max(p0[0], p1[0]);
  const ya = Math.min(p0[1], p1[1]), yb = Math.max(p0[1], p1[1]);
  if (!(xb - xa > 0 && yb - ya > 0)) {
    const err = "Dikdörtgenin genişliği ve yüksekliği sıfırdan büyük olmalı";
    say(err, true);
    return err;
  }
  commit((p) => { p.outer = [[xa, ya], [xa, yb], [xb, yb], [xb, ya]]; p.holes = []; });
  say(`Dikdörtgen ${+(xb - xa).toPrecision(12)} × ${+(yb - ya).toPrecision(12)} mm`);
  return "";
}
async function makeCircle(c, R) {
  if (ed.busy) return "Bekleyin";
  const asked = editState();
  ed.busy = true;
  let r;
  try {
    r = await rpc("make_circle", c[0], c[1], R);
  } catch (e) {
    r = { error: e.message };
  } finally {
    ed.busy = false;
  }
  if (editState() !== asked) return "Çizim değişti; daire eklenmedi";
  if (r.error) { say(r.error, true); return r.error; }
  commit((p) => { p.outer = r.outer; p.holes = []; });
  say(r.message);
  return "";
}
function addBars(pts) {
  const fresh = [];                      // var olanlara ve birbirine BAR_MIN_DISTANCE'tan yakın olmayanlar
  for (const q of pts) {
    const near = (b) => Math.hypot(q[0] - b[0], q[1] - b[1]) < BAR_MIN_DISTANCE;
    if (!P.bars.some(near) && !fresh.some(near)) fresh.push(q);
  }
  if (!fresh.length) return;
  commit((p) => { p.bars.push(...fresh.map((q) => [+q[0], +q[1]])); });
}
const barCount = (L) => Math.max(1, Math.floor(L / P.spacing + 0.5));
function addBarLine(p0, p1) {
  if (inputErrors.has("Aralık")) { const err = "Aralık kutusunu düzeltin; dizi eski aralıkla yapılmadı."; say(err, true); return err; }
  const L = Math.hypot(p1[0] - p0[0], p1[1] - p0[1]);
  if (L < 1e-9) { addBars([p0]); return ""; }
  const n = barCount(L);
  if (n >= MAX_ARRAY_BARS) {
    const err = `Dizi çok uzun: ${n + 1} çubuk (en çok ${MAX_ARRAY_BARS})`;
    say(err, true);
    return err;
  }
  const pts = [];
  for (let k = 0; k <= n; k++) pts.push([p0[0] + ((p1[0] - p0[0]) * k) / n, p0[1] + ((p1[1] - p0[1]) * k) / n]);
  addBars(pts);
  say(`${n + 1} çubuk, aralık ${(L / n).toFixed(1)} mm`);
  return "";
}

// ---------------------------------------------------------------- yazılan koordinatlar
function cmdNum(q) {
  const v = parseNum(q);
  if (!(Number.isFinite(v) && Math.abs(v) <= COORD_LIMIT)) throw new Error(`geçersiz sayı: ${q}`);
  return v;
}
// [göreli mi, sayılar]: "300 450", "300,450", "300, 450", "@0 200", daire yarıçapı "250,5".
// Ayırıcılar düz boşluk, sekme, ';' ve virgüldür. Dar ve bölünemez boşluk (U+00A0, U+202F, U+2009,
// U+2007) sayı kuralındaki gibi binlik ayırıcıdır: "1 250" tek sayıdır (yarıçap 1250). Eskiden her
// boşluktan bölünüp (1, 250) noktası oluyor, ~500 mm çaplı daire uyarısız çiziliyordu.
// Gruplu ve tek virgüllü metin bütünüyle tek sayıysa ("1 000,600") ve iki sayı beklenebiliyorsa (yarıçap
// adımı dışında) virgül kendiliğinden ayırıcı yapılmaz; açık ayırıcı istenir.
function parseNumbers(text) {
  let s = text.trim();
  const rel = s.startsWith("@");
  if (rel) s = s.slice(1);
  s = s.replace(/;/g, " ");
  const radius = ed.tool === "circle" && ed.draft.length > 0 && !rel && text.trim().split(/[ \t]+/).length === 1
    && !text.includes(";") && (s.match(/,/g) || []).length <= 1;
  if (!radius) {
    s = s.replace(/,[ \t]+/g, " ");
    if (!/[ \t]/.test(s.trim()) && (s.match(/,/g) || []).length === 1) {
      if (/[\u00a0\u202f\u2009\u2007]/.test(s) && Number.isFinite(parseNum(s))) {
        const e = new Error(`"${text.trim()}" belirsiz: tek sayı (${fmtNum(parseNum(s))}) olarak da okunabilir; `
          + `x ve y'yi boşlukla ya da ", " ile ayırın`);
        e.shown = true;
        throw e;
      }
      s = s.replace(",", " ");
    }
  }
  const parts = s.trim().split(/[ \t]+/).filter(Boolean);
  return [rel, parts.map(cmdNum)];
}
async function command(text) {
  const s = text.trim();
  if (!s) return "";
  const t = ed.tool;
  if (["k", "kapat", "c", "close"].includes(s.toLowerCase())) {
    if (t === "polygon" || t === "hole") { await finishPolygon(); return ""; }
    return "Kapatılacak çizim yok";
  }
  let rel, nums;
  try { [rel, nums] = parseNumbers(s); } catch (e) { return e.shown ? e.message : `Anlaşılamadı: ${text}`; }
  if (nums.length === 1) {
    if (t === "circle" && ed.draft.length) {
      const err = await makeCircle(ed.draft[0], Math.abs(nums[0]));
      if (err) return err;                 // merkez korunur, yarıçap yeniden yazılabilir
      ed.draft = [];
      draw();
      return "";
    }
    return "İki sayı girin: x y  (göreli: @dx dy)";
  }
  if (nums.length !== 2) return "İki sayı girin: x y  (göreli: @dx dy)";
  const [dx, dy] = nums;
  const sel = validSel(ed.sel);
  if (t === "select" && sel && (sel[0] === "v" || sel[0] === "b")) {
    const target = sel[0] === "v" ? polyOf(sel[1])[sel[2]] : P.bars[sel[1]];
    const [x, y] = rel ? [target[0] + dx, target[1] + dy] : [dx, dy];
    commit((p) => {
      const tg = sel[0] === "v" ? (sel[1] === -1 ? p.outer : p.holes[sel[1]])[sel[2]] : p.bars[sel[1]];
      tg[0] = x; tg[1] = y;
    });
    emitSelection();
    return "";
  }
  const base = ed.draft.length ? ed.draft[ed.draft.length - 1] : [0, 0];
  const pt = rel ? [base[0] + dx, base[1] + dy] : [dx, dy];
  if (t === "polygon" || t === "hole") {
    ed.draft.push(pt);
  } else if (t === "rect") {
    if (!ed.draft.length) ed.draft = [pt];
    else { const err = makeRect(ed.draft[0], pt); if (err) return err; ed.draft = []; }
  } else if (t === "circle") {
    if (!ed.draft.length) {
      ed.draft = [pt];
      draw();
      return "Merkez alındı · yarıçapı yazın (ör. 250,5) ya da çember noktası: x y";
    }
    const err = await makeCircle(ed.draft[0], Math.hypot(pt[0] - ed.draft[0][0], pt[1] - ed.draft[0][1]));
    if (err) return err;
    ed.draft = [];
  } else if (t === "bar") {
    addBars([pt]);
  } else if (t === "barline") {
    if (!ed.draft.length) ed.draft = [pt];
    else { const err = addBarLine(ed.draft[0], pt); if (err) return err; ed.draft = []; }
  } else {
    return "Önce bir köşe/donatı seçin ya da bir çizim aracı seçin";
  }
  draw();
  return "";
}

// ---------------------------------------------------------------- dinamik giriş (imleç yanında kutu)
const dyn = $("dyn");
const dynCanType = () => DRAW_TOOLS.includes(ed.tool)
  || (ed.tool === "select" && !!validSel(ed.sel) && ed.sel[0] !== "h");
function dynPlace() {
  if (ed.dynEditing && !dyn.hidden) return;              // yazarken kutu yerinde kalır
  const W = svg.clientWidth, H = svg.clientHeight;
  let p = ed.mouse;
  if (!p) p = ed.draft.length ? [sx(ed.draft.at(-1)[0]), sy(ed.draft.at(-1)[1])] : [W / 2, H / 2];
  const w = dyn.offsetWidth || 180, h = dyn.offsetHeight || 26;
  dyn.style.left = `${Math.min(Math.max(p[0] + DYN_OFFSET[0], 4), W - w - 4)}px`;
  dyn.style.top = `${Math.min(Math.max(p[1] + DYN_OFFSET[1], 4), H - h - 4)}px`;
}
function dynFollow() {
  if (ed.dynEditing) return;
  if (!ed.dynFollow || !DRAW_TOOLS.includes(ed.tool) || !ed.cursor || !ed.mouse) { dyn.hidden = true; return; }
  dyn.placeholder = `${shortNum(ed.cursor[0])}, ${shortNum(ed.cursor[1])}`;
  dyn.classList.add("follow");
  dyn.hidden = false;
  dynPlace();
}
function dynOpen(ch) {
  ed.dynEditing = true;
  dyn.classList.remove("follow");
  dyn.placeholder = "x y  ·  @dx dy";
  dyn.hidden = false;
  dynPlace();
  dyn.value = ch;
  dyn.focus();
  dynPreview();
}
function dynPreview() {
  if (!ed.dynEditing) return;
  let point = null, nums = [], rel = false;
  try { [rel, nums] = parseNumbers(dyn.value); } catch (e) { nums = []; }
  if (nums.length === 2 && ed.tool !== "select") {
    const base = ed.draft.length ? ed.draft[ed.draft.length - 1] : [0, 0];
    point = rel ? [base[0] + nums[0], base[1] + nums[1]] : nums;
  } else if (nums.length === 1 && ed.tool === "circle" && ed.draft.length) {
    point = [ed.draft[0][0] + Math.abs(nums[0]), ed.draft[0][1]];
  }
  ed.dynPoint = point;
  if (point) { ed.cursor = point; ed.snapKind = ""; }
  drawOverlay();
}
function cursorFromMouse() {
  if (ed.mouse) ed.cursor = ed.tool !== "select" ? snap(...ed.mouse) : [mx(ed.mouse[0]), my(ed.mouse[1])];
  else if (!ed.dynPoint) ed.cursor = null;
}
function dynClose() {
  ed.dynPoint = null;
  const was = ed.dynEditing;
  ed.dynEditing = false;
  dyn.value = "";
  if (was && document.activeElement === dyn) svg.focus({ preventScroll: true });
  cursorFromMouse();
  dynFollow();
  drawOverlay();
}
const snapshot = () => JSON.stringify([ed.draft, P.outer, P.holes, P.bars]);
async function dynCommit() {
  const text = dyn.value.trim();
  if (!text) {                                            // boş Enter: çokgeni kapat
    dynClose();
    if ((ed.tool === "polygon" || ed.tool === "hole") && ed.draft.length) await finishPolygon();
    return;
  }
  const before = snapshot();
  const msg = await command(text);
  const unchanged = snapshot() === before;
  if (msg) say(msg, unchanged);
  if (msg && unchanged) { dyn.select(); return; }         // anlaşılmadı: düzeltilsin diye açık kalır
  dynClose();
  draw();
}
dyn.addEventListener("input", dynPreview);
dyn.addEventListener("keydown", (e) => {
  e.stopPropagation();
  if (e.key === "Enter") { e.preventDefault(); dynCommit(); }
  else if (e.key === "Escape") { e.preventDefault(); dynClose(); }
  else if (e.key === "Backspace" && !dyn.value) {         // boş kutuda geri sil: son noktayı kaldır
    e.preventDefault();
    dynClose();
    if (ed.draft.length) { ed.draft.pop(); draw(); }
  }
});
dyn.addEventListener("blur", () => {
  if (!ed.dynEditing) return;                             // başka yere tıklandı: yazılan bırakılır
  ed.dynEditing = false;
  ed.dynPoint = null;
  dyn.value = "";
  cursorFromMouse();
  dynFollow();
  drawOverlay();
});

// ---------------------------------------------------------------- görünüm
function allPoints() {
  return [...P.outer, ...P.holes.flat(), ...P.bars];
}
function fit() {
  const W = svg.clientWidth || 600, H = svg.clientHeight || 400;
  const pts = allPoints();
  let [x0, y0, x1, y1] = [0, 0, 1000, 1000];
  if (pts.length) {
    x0 = Math.min(...pts.map((q) => q[0])); x1 = Math.max(...pts.map((q) => q[0]));
    y0 = Math.min(...pts.map((q) => q[1])); y1 = Math.max(...pts.map((q) => q[1]));
  }
  const w = Math.max(x1 - x0, 100), h = Math.max(y1 - y0, 100);
  view.k = Math.max(Math.min((W - 140) / w, (H - 120) / h), 1e-4);
  view.ox = W / 2 - ((x0 + x1) / 2) * view.k;
  view.oy = H / 2 + ((y0 + y1) / 2) * view.k;
  view.fitted = true;
  ed.userView = false;
}
function ringPath(pts) {
  return pts.map((q, i) => `${i ? "L" : "M"}${sx(q[0]).toFixed(2)},${sy(q[1]).toFixed(2)}`).join("") + "Z";
}
function niceStep() {
  const target = 60 / view.k;
  const p = Math.pow(10, Math.floor(Math.log10(target)));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= target) return m * p;
  return 10 * p;
}
function el(tag, attrs, parent) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  (parent || svg).appendChild(e);
  return e;
}
function selectedDiameter() {          // seçili satırın çapı (hesap arayüzünden sayı olarak)
  return (last && last.drawing && last.drawing.diameter) || 16;
}

// Sabit katman: ızgara, kesit, sonuç, ölçüler, donatı. İmleç katmanı (drawOverlay) her fare
// hareketinde yalnız kendini yeniler.
function draw() {
  if (!P) return;
  if (!view.fitted) fit();
  ed.sel = validSel(ed.sel);
  ed.hover = validSel(ed.hover);
  const W = svg.clientWidth, H = svg.clientHeight;
  svg.innerHTML = "";
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const step = niceStep();
  const g = el("g", { stroke: "var(--grid)", "stroke-width": 1 });
  for (let x = Math.ceil(mx(0) / step) * step; sx(x) < W; x += step) el("line", { x1: sx(x), y1: 0, x2: sx(x), y2: H }, g);
  for (let y = Math.ceil(my(H) / step) * step; sy(y) > 0; y += step) el("line", { x1: 0, y1: sy(y), x2: W, y2: sy(y) }, g);
  el("line", { x1: sx(0), y1: 0, x2: sx(0), y2: H, stroke: "var(--axis)" });
  el("line", { x1: 0, y1: sy(0), x2: W, y2: sy(0), stroke: "var(--axis)" });
  el("text", { x: W - 14, y: sy(0) - 6 }).textContent = "x";
  el("text", { x: sx(0) + 6, y: 14 }).textContent = "y";
  const hasSection = P.outer.length >= 3;
  let dr = null;
  if (hasSection) {
    const d = ringPath(P.outer) + P.holes.map(ringPath).join("");
    const defs = el("defs", {});
    const cp = el("clipPath", { id: "sec-clip" }, defs);
    el("path", { d, "clip-rule": "evenodd" }, cp);
    el("path", { d, "fill-rule": "evenodd", fill: "var(--section)", stroke: "var(--section-edge)", "stroke-width": 1.4 });
    const fresh = last && last.drawing && resultKey === geomKey() && !(ed.drag && ed.drag.moved);
    dr = fresh && ed.showResult ? last.drawing : null;
    // Sonuca ait her şey tek katmanda: girdi değişince yalnız o soluklaşır, kesit değil.
    const layer = el("g", { class: "result-layer" });
    if (dr && dr.compression.length >= 3) {
      el("path", { d: ringPath(dr.compression), fill: "var(--comp)", "clip-path": "url(#sec-clip)" }, layer);
    }
    if (dr && dr.c !== null && dr.T) {
      axisLine(dr, dr.t, { stroke: "var(--ite)", "stroke-width": 1.6, "stroke-dasharray": "7 5" }, "iTE", layer);
      axisLine(dr, dr.c, { stroke: "var(--te)", "stroke-width": 1, "stroke-dasharray": "2 4" }, "TE", layer);
      el("circle", { cx: sx(dr.T[0]), cy: sy(dr.T[1]), r: 6, fill: "none", stroke: "var(--ite)", "stroke-width": 1.4 }, layer);
    }
    drawDims();
  }
  // Basınç alanı, eksenler ve akma renkleri teorik çözüme aittir (seçilen donatının kendi dengesi değil).
  if (dr && dr.title) el("text", { x: 10, y: 18, class: "draw-title result-layer" }).textContent = dr.title;
  const r = barRadiusPx();
  const yielded = dr && dr.yielded.length === P.bars.length ? dr.yielded : null;
  P.bars.forEach((b, i) => {
    const y = yielded && yielded[i];
    el("circle", { cx: sx(b[0]), cy: sy(b[1]), r, fill: y ? "var(--yield)" : "var(--bar)",
      stroke: "var(--bar-edge)", "stroke-width": 1, ...(y ? { class: "yielded" } : {}) });
    if (ed.showNum) el("text", { x: sx(b[0]) + r + 2, y: sy(b[1]) - r - 2, style: "fill: var(--accent)" }).textContent = i + 1;
  });
  el("g", { id: "over" });
  drawOverlay();
}
function drawDims() {
  const xs = P.outer.map((q) => q[0]), ys = P.outer.map((q) => q[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
  const g = el("g", { stroke: "var(--faint)", "stroke-width": 1, opacity: 0.8 });
  const yb = sy(y0) + 30, xl = sx(x0) - 30;
  el("line", { x1: sx(x0), y1: yb, x2: sx(x1), y2: yb }, g);
  for (const x of [sx(x0), sx(x1)]) el("line", { x1: x, y1: yb - 5, x2: x, y2: yb + 5 }, g);
  el("line", { x1: xl, y1: sy(y0), x2: xl, y2: sy(y1) }, g);
  for (const y of [sy(y0), sy(y1)]) el("line", { x1: xl - 5, y1: y, x2: xl + 5, y2: y }, g);
  el("text", { x: (sx(x0) + sx(x1)) / 2, y: yb + 15, "text-anchor": "middle" }).textContent = `${+(x1 - x0).toPrecision(12)} mm`;
  const cy = (sy(y0) + sy(y1)) / 2;
  el("text", { x: xl - 8, y: cy, "text-anchor": "middle", transform: `rotate(-90 ${xl - 8} ${cy})` })
    .textContent = `${+(y1 - y0).toPrecision(12)} mm`;
}
function label(over, x, y, text) {
  const t = el("text", { x: x + 18, y: y + 25, style: "fill: var(--text)" }, over);
  t.textContent = text;
  let w = text.length * 6.5;
  try { w = t.getComputedTextLength(); } catch (e) { /* */ }
  over.insertBefore(el("rect", { x: x + 12, y: y + 12, width: w + 12, height: 18, rx: 5, fill: "var(--card)",
    stroke: "var(--line)" }, over), t);
}
function drawOverlay() {
  if (!P) return;
  let over = svg.querySelector("#over");
  if (!over) { draw(); return; }
  over.innerHTML = "";
  $("empty-hint").hidden = P.outer.length >= 3 || ed.draft.length > 0;
  // köşe tutamakları, seçili/üstündeki donatı ve boşluk
  const showAll = ["select", "polygon", "hole"].includes(ed.tool);
  [[-1, P.outer], ...P.holes.map((h, k) => [k, h])].forEach(([pid, poly]) => {
    const dense = poly.length > 48;
    poly.forEach((v, i) => {
      const key = ["v", pid, i];
      const active = sameKey(key, ed.sel) || sameKey(key, ed.hover);
      if (!active && (!showAll || dense)) return;
      const s = active ? 5 : 3.5;
      el("rect", { x: sx(v[0]) - s, y: sy(v[1]) - s, width: 2 * s, height: 2 * s, stroke: "var(--handle)",
        "stroke-width": 1.4, fill: active ? "var(--handle)" : "var(--bg)" }, over);
    });
  });
  for (const s of [ed.hover, ed.sel]) {
    if (s && s[0] === "b") {
      const b = P.bars[s[1]];
      el("circle", { cx: sx(b[0]), cy: sy(b[1]), r: barRadiusPx() + 3, fill: "none", stroke: "var(--handle)",
        "stroke-width": s === ed.sel ? 2 : 1.2 }, over);
    }
  }
  if (ed.sel && ed.sel[0] === "h") {
    el("path", { d: ringPath(P.holes[ed.sel[1]]), fill: "none", stroke: "var(--handle)", "stroke-width": 2,
      "stroke-dasharray": "6 4" }, over);
  }
  // taslak
  const cur = ed.cursor, t = ed.tool, D = ed.draft;
  if (D.length) {
    const line = { stroke: "var(--draft)", "stroke-width": 1.6, fill: "none" };
    const fill = { fill: "var(--draft)", "fill-opacity": 0.16 };
    if (t === "polygon" || t === "hole") {
      const pts = cur ? [...D, cur] : D.slice();
      if (pts.length >= 3) el("path", { d: ringPath(pts), ...fill }, over);
      el("polyline", { points: pts.map((q) => `${sx(q[0])},${sy(q[1])}`).join(" "), ...line }, over);
      for (const q of D) el("circle", { cx: sx(q[0]), cy: sy(q[1]), r: 3.5, fill: "var(--draft)" }, over);
      if (cur) {
        const b = D[D.length - 1];
        label(over, sx(cur[0]), sy(cur[1]), `${Math.hypot(cur[0] - b[0], cur[1] - b[1]).toFixed(0)} mm`);
      }
    } else if (t === "rect" && cur) {
      const a = D[0];
      el("rect", { x: Math.min(sx(a[0]), sx(cur[0])), y: Math.min(sy(a[1]), sy(cur[1])),
        width: Math.abs(sx(cur[0]) - sx(a[0])), height: Math.abs(sy(cur[1]) - sy(a[1])), ...line, ...fill }, over);
      label(over, sx(cur[0]), sy(cur[1]), `${Math.abs(cur[0] - a[0]).toFixed(0)} × ${Math.abs(cur[1] - a[1]).toFixed(0)} mm`);
    } else if (t === "circle") {
      const c = D[0];
      el("circle", { cx: sx(c[0]), cy: sy(c[1]), r: 3, fill: "var(--draft)" }, over);
      if (cur) {
        const R = Math.hypot(cur[0] - c[0], cur[1] - c[1]);
        el("circle", { cx: sx(c[0]), cy: sy(c[1]), r: R * view.k, ...line, ...fill }, over);
        el("line", { x1: sx(c[0]), y1: sy(c[1]), x2: sx(cur[0]), y2: sy(cur[1]), ...line }, over);
        label(over, sx(cur[0]), sy(cur[1]), `D = ${(2 * R).toFixed(0)} mm`);
      }
    } else if (t === "barline" && cur) {
      const a = D[0];
      el("line", { x1: sx(a[0]), y1: sy(a[1]), x2: sx(cur[0]), y2: sy(cur[1]), ...line, "stroke-dasharray": "6 4",
        "stroke-width": 1.2 }, over);
      const L = Math.hypot(cur[0] - a[0], cur[1] - a[1]);
      const n = L > 0 ? barCount(L) : 0;
      const tooMany = n >= MAX_ARRAY_BARS;   // önizleme de sınırı uygular: yalnız uçlar çizilir
      const ks = tooMany ? [0, n] : [...Array(n + 1).keys()];
      for (const k of ks) {
        const s = n ? k / n : 0;
        el("circle", { cx: sx(a[0] + (cur[0] - a[0]) * s), cy: sy(a[1] + (cur[1] - a[1]) * s), r: 3.5,
          fill: "var(--draft)" }, over);
      }
      if (tooMany) label(over, sx(cur[0]), sy(cur[1]), `${n + 1} çubuk · en çok ${MAX_ARRAY_BARS}`);
      else if (n) label(over, sx(cur[0]), sy(cur[1]), `${n + 1} çubuk · ${(L / n).toFixed(0)} mm`);
    }
  }
  // yapışma işareti
  if (cur && t !== "select") {
    const qx = sx(cur[0]), qy = sy(cur[1]);
    const st = { stroke: "var(--snap)", "stroke-width": 1.5, fill: "none" };
    if (ed.snapKind === "köşe") el("rect", { x: qx - 6, y: qy - 6, width: 12, height: 12, ...st }, over);
    else {
      el("line", { x1: qx - 7, y1: qy, x2: qx + 7, y2: qy, ...st }, over);
      el("line", { x1: qx, y1: qy - 7, x2: qx, y2: qy + 7, ...st }, over);
    }
  }
}
function axisLine(dr, depth, attrs, labelText, parent) {
  const u = [Math.cos(dr.theta), Math.sin(dr.theta)];
  const n = [-u[1], u[0]];
  const base = [dr.T[0] - depth * u[0], dr.T[1] - depth * u[1]];
  const xs = P.outer.map((q) => q[0]), ys = P.outer.map((q) => q[1]);
  const m = 22 / view.k;
  let lo = -Infinity, hi = Infinity;
  for (const [dd, b0, a1, a2] of [[n[0], base[0], Math.min(...xs) - m, Math.max(...xs) + m],
                                  [n[1], base[1], Math.min(...ys) - m, Math.max(...ys) + m]]) {
    if (Math.abs(dd) < 1e-12) { if (b0 < a1 || b0 > a2) return; continue; }
    const s1 = (a1 - b0) / dd, s2 = (a2 - b0) / dd;
    lo = Math.max(lo, Math.min(s1, s2));
    hi = Math.min(hi, Math.max(s1, s2));
  }
  if (lo >= hi) return;
  const a = [base[0] + lo * n[0], base[1] + lo * n[1]], b = [base[0] + hi * n[0], base[1] + hi * n[1]];
  el("line", { x1: sx(a[0]), y1: sy(a[1]), x2: sx(b[0]), y2: sy(b[1]), ...attrs }, parent);
  el("text", { x: sx(b[0]) + 5, y: sy(b[1]) - 5 }, parent).textContent = labelText;
}

// ---------------------------------------------------------------- fare
function startPan(e) {
  ed.pan = { x: e.clientX, y: e.clientY, ox: view.ox, oy: view.oy };
  svg.setPointerCapture(e.pointerId);
  svg.classList.add("drag");
}
svg.addEventListener("contextmenu", (e) => e.preventDefault());
svg.addEventListener("pointerdown", (e) => {
  if (!P || !CAT) return;
  svg.focus({ preventScroll: true });
  const [px, py] = local(e);
  ed.mouse = [px, py];
  if (e.button === 1 || (e.button === 0 && ed.space)) { e.preventDefault(); startPan(e); return; }
  const t = ed.tool;
  if (e.button === 2) {                                    // sağ tık: çokgeni kapat ya da taslağı bırak
    if ((t === "polygon" || t === "hole") && ed.draft.length >= 3) finishPolygon();
    else { ed.draft = []; drawOverlay(); }
    return;
  }
  if (e.button !== 0 || ed.busy) return;
  if (t === "select") {
    const hit = hitVertex(px, py) || hitBar(px, py);
    if (hit) {
      ed.sel = hit;
      ed.drag = { kind: hit, sx: px, sy: py, moved: false };
      svg.setPointerCapture(e.pointerId);
    } else {
      const hh = hitHole(px, py);
      ed.sel = hh;
      if (hh) {
        ed.drag = { kind: hh, sx: px, sy: py, moved: false, orig: clone(P.holes[hh[1]]), m0: [mx(px), my(py)] };
        svg.setPointerCapture(e.pointerId);
      } else startPan(e);
    }
    emitSelection();
    drawOverlay();
    return;
  }
  const pt = snap(px, py, e.shiftKey);
  if (t === "polygon" || t === "hole") {
    if (ed.draft.length >= 3 && Math.hypot(sx(ed.draft[0][0]) - px, sy(ed.draft[0][1]) - py) < 10) {
      finishPolygon();
      return;
    }
    const lastPt = ed.draft[ed.draft.length - 1];
    if (!lastPt || lastPt[0] !== pt[0] || lastPt[1] !== pt[1]) ed.draft.push(pt);
  } else if (t === "rect" || t === "circle") {
    if (!ed.draft.length) ed.draft = [pt];               // var olan ilk nokta (yazılmış ya da başarısız denemeden) korunur
    svg.setPointerCapture(e.pointerId);
  } else if (t === "bar") {
    addBars([pt]);
  } else if (t === "barline") {
    if (!ed.draft.length) ed.draft = [pt];
    else if (!addBarLine(ed.draft[0], pt)) ed.draft = [];  // başarısızsa ilk nokta kalır
  }
  drawOverlay();
});
svg.addEventListener("pointermove", (e) => {
  if (!P || !CAT) return;
  const [px, py] = local(e);
  ed.mouse = [px, py];
  if (ed.pan) {
    view.ox = ed.pan.ox + e.clientX - ed.pan.x;
    view.oy = ed.pan.oy + e.clientY - ed.pan.y;
    ed.userView = true;
    draw();
    return;
  }
  if (ed.drag) {
    const d = ed.drag, k = d.kind;
    if (!d.moved) {
      if (Math.abs(px - d.sx) + Math.abs(py - d.sy) < 4) return;
      d.moved = true;
      d.before = JSON.stringify(P);
      editSeq++;                 // sürükleme başladı: bekleyen yanıtlar eski projeye aittir
    }
    if (k[0] === "v") {
      const poly = polyOf(k[1]);
      const base = e.shiftKey ? poly[(k[2] - 1 + poly.length) % poly.length] : null;
      poly[k[2]] = snap(px, py, e.shiftKey, k, base);
      ed.cursor = poly[k[2]];
    } else if (k[0] === "b") {
      P.bars[k[1]] = snap(px, py, e.shiftKey, k);
      ed.cursor = P.bars[k[1]];
    } else {
      let dx = mx(px) - d.m0[0], dy = my(py) - d.m0[1];
      if (ed.snapGrid) { dx = Math.round(dx / ed.grid) * ed.grid; dy = Math.round(dy / ed.grid) * ed.grid; }
      P.holes[k[1]] = d.orig.map(([x, y]) => [x + dx, y + dy]);
    }
    emitSelection();
    draw();
    return;
  }
  if (!ed.dynPoint) ed.cursor = ed.tool !== "select" ? snap(px, py, e.shiftKey) : [mx(px), my(py)];
  if (ed.tool === "select") ed.hover = hitVertex(px, py) || hitBar(px, py) || hitHole(px, py);
  setCursorClass();
  const [x, y] = ed.cursor;
  let info = `x ${fmtMM(x)}   y ${fmtMM(y)} mm`;
  if (ed.snapKind && ed.tool !== "select") info += `  ·  ${ed.snapKind}`;
  if (ed.draft.length) {
    const [bx, by] = ed.draft[ed.draft.length - 1];
    info += `  ·  L ${Math.hypot(x - bx, y - by).toFixed(1)}  ∠ ${(Math.atan2(y - by, x - bx) * 180 / Math.PI).toFixed(1)}°`;
  }
  $("coord").textContent = info;
  dynFollow();
  drawOverlay();
});
svg.addEventListener("pointerup", (e) => {
  if (ed.pan) { ed.pan = null; svg.classList.remove("drag"); return; }
  if (ed.drag) {
    const d = ed.drag;
    ed.drag = null;
    if (d.moved) finishEdit(d.before);
    return;
  }
  const t = ed.tool;
  if (e.button === 0 && (t === "rect" || t === "circle") && ed.draft.length && !ed.busy) {
    const [px, py] = local(e);
    const p0 = ed.draft[0], p1 = snap(px, py, e.shiftKey);
    // Sürükleme ya da ikinci tıklama şekli tamamlar; aynı yere bırakılırsa ilk nokta bekler.
    if (Math.hypot(p1[0] - p0[0], p1[1] - p0[1]) * view.k > 4) {
      if (t === "rect") { if (!makeRect(p0, p1)) ed.draft = []; drawOverlay(); }
      else makeCircle(p0, Math.hypot(p1[0] - p0[0], p1[1] - p0[1])).then((err) => { if (!err) ed.draft = []; drawOverlay(); });
    }
  }
});
// Sürükleme iptal edilirse (dokunmatik hareket, tarayıcı, Esc) proje sürükleme öncesine döner; hesap ve
// geri al kilitli kalmaz.
function cancelDrag() {
  const d = ed.drag;
  ed.drag = null;
  if (ed.pan) { ed.pan = null; svg.classList.remove("drag"); }
  if (d && d.moved) {
    P = JSON.parse(d.before);
    editSeq++;
    afterChange(false);
    say("Sürükleme iptal edildi");
  }
}
svg.addEventListener("pointercancel", () => { if (ed.drag || ed.pan) cancelDrag(); });
svg.addEventListener("pointerleave", () => {
  if (ed.pan || ed.drag) return;
  ed.mouse = null;
  if (!ed.dynEditing) { dyn.hidden = true; ed.cursor = null; }
  ed.hover = null;
  $("coord").textContent = "x —, y —";
  drawOverlay();
});
svg.addEventListener("dblclick", (e) => {
  const [px, py] = local(e);
  if (ed.tool === "polygon" || ed.tool === "hole") { if (ed.draft.length >= 3) finishPolygon(); return; }
  if (ed.tool === "select") {
    const hit = hitEdge(px, py);
    if (hit) splitEdge(px, py, ...hit);
  }
});
svg.addEventListener("wheel", (e) => {
  e.preventDefault();
  const f = Math.exp(-e.deltaY * 0.0015);
  const [px, py] = local(e);
  const x = mx(px), y = my(py);
  view.k = Math.min(Math.max(view.k * f, 1e-4), 1e3);
  view.ox = px - x * view.k;
  view.oy = py + y * view.k;
  ed.userView = true;
  draw();
}, { passive: false });
new ResizeObserver(() => { if (!ed.userView) view.fitted = false; draw(); }).observe(svg);

// ---------------------------------------------------------------- klavye
function onKey(e) {
  const ae = document.activeElement;
  if (ae && /^(INPUT|TEXTAREA|SELECT)$/.test(ae.tagName)) return;     // yazı alanı (dinamik kutu dahil)
  if (document.querySelector("dialog[open]")) return;
  const mod = e.ctrlKey || e.metaKey;
  if (mod && e.key.toLowerCase() === "z") {
    e.preventDefault();
    if (ed.drag || ed.busy) return;                       // sürükleme ya da çizim işlemi sürüyor
    if (e.shiftKey) undoStep(redo, undo); else undoStep(undo, redo);
    return;
  }
  if (mod || e.altKey || !P || !CAT) return;
  if (e.key === " ") { ed.space = true; e.preventDefault(); return; }
  if (DYN_KEYS.includes(e.key) && dynCanType()) { e.preventDefault(); dynOpen(e.key); return; }
  const k = e.key.toLowerCase();
  if (k === "k" && (ed.tool === "polygon" || ed.tool === "hole") && ed.draft.length) {   // yardımdaki "k: kapat"
    e.preventDefault();
    finishPolygon();
    return;
  }
  const tool = Object.keys(TOOLS).find((name) => TOOLS[name].key.toLowerCase() === k);
  if (tool && e.key.length === 1) { setTool(tool); return; }
  if (k === "f" && e.key.length === 1) { view.fitted = false; draw(); }
  else if (k === "a" && e.key.length === 1) $("btn-auto").click();
  else if (k === "t" && e.key.length === 1) { $("tpl").focus(); $("tpl").scrollIntoView({ block: "center" }); }
  else if (e.key === "Escape") {
    if (ed.drag || ed.pan) { cancelDrag(); return; }        // kaydırma da iptal edilir
    if (ed.draft.length) ed.draft = []; else ed.sel = null;
    say("");
    drawOverlay();
  } else if (e.key === "Enter" && (ed.tool === "polygon" || ed.tool === "hole")) {
    e.preventDefault();
    finishPolygon();
  } else if (e.key === "Backspace" && ed.draft.length) {
    e.preventDefault();
    ed.draft.pop();
    drawOverlay();
  } else if ((e.key === "Delete" || e.key === "Backspace") && validSel(ed.sel)) {
    e.preventDefault();
    deleteSelection();
  }
}
document.addEventListener("keydown", onKey);
document.addEventListener("keyup", (e) => { if (e.key === " ") ed.space = false; });
window.addEventListener("blur", () => { ed.space = false; });

// ------------------------------------------------------------------ dosya ve üst çubuk
// Ekrandaki hatalı giriş projeye yazılmaz (proje eski değeri tutar); kayıt ve rapor o eski değerle
// üretilmesin diye hesapla aynı denetimden geçer. İlk hatalı kutu gösterilir.
function blockedByInput(what) {
  if (!inputErrors.size) return false;
  alert(`${what}; önce hatalı girişleri düzeltin:\n\n` + [...inputErrors].map(([k, why]) => `• ${k}: ${why}`).join("\n"));
  const bad = document.querySelector("input.bad, select.bad");     // çap menüsü de
  if (bad) { bad.scrollIntoView({ block: "center" }); bad.focus(); }
  return true;
}
function confirmDiscard() {
  return !dirty || confirm("Kaydedilmemiş değişiklikler var. Devam edilsin mi?");
}
function clearBad() {
  inputErrors.clear();
  document.querySelectorAll("input.bad, select.bad").forEach((x) => { x.classList.remove("bad"); x.title = ""; });
}
// Kırmızı işaretli her kutu ekran okuyucuya da hatalı bildirilir.
new MutationObserver((list) => {
  for (const m of list) {
    const t = m.target;
    if (/^(INPUT|SELECT|TEXTAREA)$/.test(t.tagName)) t.setAttribute("aria-invalid", t.classList.contains("bad") ? "true" : "false");
  }
}).observe(document.body, { subtree: true, attributes: true, attributeFilter: ["class"] });
function isBlank(p) {
  const strip = (q) => { const c = clone(q); delete c.calc_model; delete c.version; return JSON.stringify(c); };
  return strip(p) === strip(CAT.project);
}
function loadProject(p, { clearHistory = true } = {}) {
  P = p;
  editSeq++;
  selected = -1;
  last = null;
  clearBad();
  if (clearHistory) { undo.length = 0; redo.length = 0; }
  ed.sel = ed.hover = null;
  afterChange(true);
  setTool(P.outer.length >= 3 ? "select" : "rect");   // boş projede çizime hazır
}
function download(name, text, type) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name;
  document.body.appendChild(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}
const safeName = (s) => (s || "kolon").replace(/[\\/:*?"<>|]+/g, "_").trim() || "kolon";

// Okunamayan yerel kayıtların yedekleri: son BROKEN_KEEP kayıt, en yenisi başta, tek bir anahtarda JSON
// listesi olarak (BROKEN_LIST). Liste tek yazmada değişir: yer kalmazsa yazma bütünüyle başarısız olur,
// eldeki yedekler sırası ve içeriğiyle kalır ve false döner. Ayrı anahtarlar arasında kaydırma, kota
// yarıda dolunca bir yedeği yitiriyordu. Eski sürümün ayrı anahtarları (BROKEN, BROKEN.1 …
// .3) okunur ve liste yazıldıktan sonra silinir.
const BROKEN_LIST = "kolonhesap.proje.okunamayanlar";
const BROKEN_KEEP = 4;
const legacyBrokenKeys = () => [BROKEN, BROKEN + ".1", BROKEN + ".2", BROKEN + ".3"];
// Yedek listesi; okunamazsa null (üzerine yazılmasın diye).
function readBackups() {
  const raw = localStorage.getItem(BROKEN_LIST);
  if (raw === null) return legacyBrokenKeys().map((k) => localStorage.getItem(k)).filter((t) => t !== null);
  try {
    const list = JSON.parse(raw);
    return Array.isArray(list) && list.every((t) => typeof t === "string") ? list : null;
  } catch (e) { return null; }
}
function backupBroken(text) {
  try {
    const list = readBackups();
    if (list === null) return false;
    if (list[0] === text) return true;                                 // aynı kayıt zaten yedekte
    const json = JSON.stringify([text, ...list].slice(0, BROKEN_KEEP));
    localStorage.setItem(BROKEN_LIST, json);                            // tek yazma: ya hep ya hiç
    if (localStorage.getItem(BROKEN_LIST) !== json) return false;
    for (const k of legacyBrokenKeys()) localStorage.removeItem(k);
    return true;
  } catch (e) { return false; }
}
function storedBackups() {
  try { return readBackups() || []; } catch (e) { return []; }
}
function showBackups() {
  const n = storedBackups().length;
  $("backup-row").hidden = n === 0;
  $("backup-count").textContent = String(n);
}
function downloadBackups() {
  storedBackups().forEach((t, i) => download(`okunamayan-kayit-${i}.kolon`, t, "application/json"));
}

function setupHeader() {
  $("btn-new").onclick = () => {
    if (!confirmDiscard()) return;
    loadProject(clone(CAT.project));
    setDirty(false);
  };
  $("btn-open").onclick = () => { if (confirmDiscard()) $("file").click(); };
  $("file").onchange = async () => {
    const f = $("file").files[0];
    $("file").value = "";
    if (!f) return;
    // Dosya okunurken ya da çözümlenirken proje değişir ya da başka bir dosya açılırsa geç gelen yanıt
    // güncel projeyi ezmez.
    // Onaylanmamış girdi (yazılan ama change gelmemiş metin, hatalı kutu) de değişiklik sayılır.
    const mine = ++openSeq, asked = editSeq, drafted = draftSeq;
    try {
      const r = await rpc("load_text", await f.text());
      if (mine !== openSeq) return;                       // daha sonra başka bir dosya seçildi
      if (editSeq !== asked || draftSeq !== drafted || typing.size) {
        alert(`Proje bu arada değişti; "${f.name}" açılmadı.`);
        return;
      }
      loadProject(r.project);
      setDirty(false);
      if (r.notice) alert(r.notice);
    } catch (e) { if (mine === openSeq) alert("Dosya açılamadı: " + e.message); }
  };
  $("btn-save").onclick = async () => {
    if (blockedByInput("Kaydedilmedi")) return;
    const asked = editSeq, name = safeName(P.name);     // ad ve içerik aynı anın projesinden
    try {
      const text = await rpc("save_text", P);
      download(name + ".kolon", text, "application/json");
      // Dosya istek anındaki projedir; bu arada değişiklik olduysa proje kaydedilmemiş sayılır.
      if (editSeq !== asked) return;
      P.calc_model = JSON.parse(text).calc_model;
      // İndirme bağlantısı dosyanın diske yazıldığını bildirmez: okunamayan özgün kayıt yedeklenemediyse
      // kilit yalnız yedek alınabilince ya da kullanıcı açıkça kabul edince kalkar.
      if (holdAutosave && !retryBrokenBackup()) {
        holdAutosave = !confirm("Okunamayan eski yerel kayıt hâlâ yedeklenemedi (depolama dolu).\n\n"
          + "İndirilen dosyanın diske yazıldığını program doğrulayamaz. Dosyayı kontrol ettiyseniz bu "
          + "tarayıcıdaki eski kaydın yerine güncel proje yazılsın mı?\n\nİptal: eski kayıt korunur, otomatik "
          + "kayıt kapalı kalır.");
      }
      storeLocal();
      setDirty(false);
      schedule();                                 // kart ve durum yeni model kimliğiyle
    } catch (e) { alert("Proje kaydedilmedi: " + e.message); }
  };
  $("btn-report").onclick = async () => {
    if (blockedByInput("Rapor üretilmedi")) return;
    const w = window.open("", "_blank");
    if (w) w.document.write("<p style='font-family:sans-serif'>Rapor hazırlanıyor…</p>");
    // Ad ve içerik aynı anın projesinden: yanıt beklenirken ad değişse de dosya adı raporla eşleşir
    //.
    const name = safeName(P.name);
    try {
      const html = await rpc("report", clone(P), selected);
      if (w && !w.closed) { w.document.open(); w.document.write(html); w.document.close(); }
      else download(name + "-rapor.html", html, "text/html");   // sekme yok ya da kapatıldı
    } catch (e) {
      if (w) w.close();
      alert("Rapor üretilemedi: " + e.message);
    }
  };
  $("btn-undo").onclick = () => undoStep(undo, redo);
  $("btn-redo").onclick = () => undoStep(redo, undo);
  $("btn-help").onclick = () => { showBackups(); $("dlg-help").showModal(); };
  $("btn-backups").onclick = downloadBackups;
  $("btn-theme").onclick = () => {
    const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = t;
    try { localStorage.setItem(THEME, t); } catch (e) { /* */ }
  };
  $("btn-fit").onclick = () => { view.fitted = false; draw(); };
}

// ------------------------------------------------------------------ açılış
(async function start() {
  try {
    const t = localStorage.getItem(THEME);
    if (t) document.documentElement.dataset.theme = t;
  } catch (e) { /* */ }
  setupHeader();
  try {
    CAT = await rpc("catalog");
  } catch (e) {
    engineFailed(e.message);
    return;
  }
  setupForm();
  buildTools();
  let p = clone(CAT.project), recovered = null;
  let saved = null;
  try { saved = localStorage.getItem(STORE); } catch (e) { /* */ }
  let loadNotice = "";
  if (saved) {
    try {
      const r = await rpc("load_text", saved);
      p = r.project;
      loadNotice = r.notice || "";     // hesap modeli farkı vb. yenilemede de bildirilir
    } catch (e) {
      // Okunamayan kayıt ezilmez: önce ayrı anahtara saklanır, sonra geçersiz alanlar varsayılana
      // döndürülerek kurtarılır. Önceki yedekler kaydırılarak korunur.
      const backed = backupBroken(saved);
      // Yedek yazılamadıysa özgün kayıt ezilmesin: bu oturumda otomatik kayıt kapalı kalır.
      if (!backed) { holdAutosave = true; brokenPending = saved; }
      const where = backed ? `\nKaydın özgün hali tarayıcıda saklandı (son ${BROKEN_KEEP} okunamayan kayıt, `
          + `"${BROKEN_LIST}" anahtarında); Yardım penceresinden indirilebilir.`
        : "\nÖzgün kayıt yedeklenemedi; üzerine yazılmasın diye bu oturumda otomatik kayıt kapalı. "
          + "Projeyi Kaydet ile dosyaya indirin.";
      try {
        const r = await rpc("recover_text", saved);
        p = r.project;
        recovered = `Yerel kayıt okunamadı (${e.message}).\n\nProje kurtarıldı`
          + (r.fixed.length ? `; şu ayarlar varsayılana döndü: ${r.fixed.join(", ")}.` : ".")
          + (r.notice ? `\n${r.notice}` : "") + where;
      } catch (e3) {
        recovered = `Yerel kayıt okunamadı ve kurtarılamadı (${e.message}); boş proje açıldı.` + where;
      }
    }
  }
  $("loading").hidden = true;
  let wasDirty = false;
  try { wasDirty = localStorage.getItem(DIRTY) === "1"; } catch (e) { /* */ }
  loadProject(p);
  // Kesitsiz taslak da (yalnız yük, not ya da malzeme) kaydedilmemiş olabilir; boş projeyle aynıysa
  // değildir.
  setDirty((wasDirty || !!recovered) && !isBlank(p));
  storeLocal();
  if (recovered) setTimeout(() => alert(recovered), 0);
  else if (loadNotice) setTimeout(() => alert(loadNotice), 0);
  showBackups();
})();
