// Hesap motoru: Pyodide (tarayıcıda Python) + numpy + kolonhesap paketi.
// Ana sayfa {id, fn, args} gönderir; yanıt {id, ok} ya da {id, error}.
const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.27.2/full/";
let call = null, fatal = "";
// CDN'e ulaşılamazsa ayrıntı ana sayfaya iletilir; bekleyen istekler aynı nedenle reddedilir.
try {
  importScripts(PYODIDE + "pyodide.js");
} catch (e) {
  fatal = "Pyodide alınamadı (" + PYODIDE + "): " + String(e && e.message ? e.message : e);
}
const ready = (async () => {
  if (fatal) throw new Error(fatal);
  postMessage({ progress: "Python yükleniyor…" });
  const py = await loadPyodide({ indexURL: PYODIDE });
  postMessage({ progress: "numpy yükleniyor…" });
  await py.loadPackage("numpy");
  postMessage({ progress: "Hesap motoru yükleniyor…" });
  const res = await fetch("kolonhesap.zip", { cache: "no-cache" });
  if (!res.ok) throw new Error("kolonhesap.zip alınamadı (" + res.status + ")");
  py.unpackArchive(await res.arrayBuffer(), "zip");
  call = py.pyimport("kolonhesap.webapi").call;
  postMessage({ ready: true });
})().catch((e) => {
  fatal = fatal || String(e && e.message ? e.message : e);
  postMessage({ fatal });
});

onmessage = async (ev) => {
  const { id, fn, args } = ev.data;
  try {
    await ready;
    if (!call) throw new Error(fatal || "Hesap motoru yüklenemedi");
    const out = JSON.parse(call(fn, JSON.stringify(args || [])));
    postMessage({ id, ...out });
  } catch (e) {
    postMessage({ id, error: String(e && e.message ? e.message : e) });
  }
};
