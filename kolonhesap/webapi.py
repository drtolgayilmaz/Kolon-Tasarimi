"""Web sürümü (tarayıcıda Pyodide) için JSON köprüsü.

Qt kullanmaz. Girdi ve çıktılar JSON'a çevrilebilen sözlüklerdir; proje sözlüğü `.kolon`
dosyasıyla aynı biçimdedir (`Project.to_dict`). Hesap
`Project.compute` / `common_selection` yolundan geçer. Durum göstergesi, sonuç kartı ve kesit
bilgisi metinleri burada üretilir; tarayıcı yalnız gösterir.
"""
from __future__ import annotations

import html
import json
import math
from typing import List, Optional

from . import geometry as g
from . import rebar as r
from . import templates as tpl
from .design import SCOPE_NOTE, STANDARD_DIAMETERS, STRAIN_NOTE, input_number_text, needs_attention
from .materials import CONCRETE_CLASSES, STEEL_CLASSES
from .project import (APP_VERSION, FIELD_RANGES, FILE_VERSION, Project, _is_int, _reject_constant, all_solved, governing,
                      is_solved, parse_project_json)
from .report import report_html
from .solver import CALC_MODEL, CALC_MODEL_NAME

_last = {"key": None}          # son hesap (rapor aynı hesabı yeniden yapmasın)


def _num(v) -> Optional[float]:
    """JSON'a uygun sayı: NaN ve sonsuz None olur."""
    if v is None:
        return None
    v = float(v)
    return v if math.isfinite(v) else None


def _fmt(v: float, nd: int = 0) -> str:
    return f"{v:,.{nd}f}".replace(",", " ")


def new_project() -> dict:
    """Boş proje (kesit, donatı ve yük yok)."""
    return Project(name="Yeni kolon", outer=[], holes=[], bars=[], loads=[]).to_dict()


def catalog() -> dict:
    """Arayüzün seçenek listeleri ve boş proje."""
    return {
        "templates": [{"key": t.key, "title": t.title,
                       "fields": [{"key": k, "label": lab, "default": v} for k, lab, v in t.fields]}
                      for t in tpl.TEMPLATES.values()],
        "concrete": dict(CONCRETE_CLASSES), "steel": dict(STEEL_CLASSES),
        "diameters": list(STANDARD_DIAMETERS), "ranges": {k: list(v) for k, v in FIELD_RANGES.items()},
        "calc_model": f"{CALC_MODEL}: {CALC_MODEL_NAME}", "file_version": FILE_VERSION, "app_version": APP_VERSION,
        "project": new_project(),
    }


def _project(data: dict) -> Project:
    return Project.from_dict(dict(data))


def make_template(key: str, params: dict, cover: float, spacing: float, with_bars: bool = True,
                  hole_bars: bool = False) -> dict:
    """Şablondan kesit (ve isteğe bağlı çevre donatısı). Hata metni `error` alanındadır."""
    try:
        if key not in tpl.TEMPLATES:
            raise ValueError(f"Bilinmeyen şablon: {key}")
        outer, holes, bars = tpl.build(key, {k: float(v) for k, v in params.items()}, float(cover), float(spacing),
                                       with_bars, bool(hole_bars))
    except (ValueError, TypeError) as e:
        return {"error": str(e)}
    return {"error": "", "outer": [list(q) for q in outer], "holes": [[list(q) for q in h] for h in holes],
            "bars": [list(b) for b in bars]}


def auto_bars(data: dict) -> dict:
    """Projenin paspayı ve aralığıyla çevreye otomatik donatı (var olan donatının yerine)."""
    try:
        p = _project(data)
        if len(p.outer) < 3:
            raise ValueError("Önce kesiti tanımlayın")
        bars = p.auto_bars()
    except ValueError as e:
        return {"error": str(e)}
    return {"error": "", "bars": [list(map(float, b)) for b in bars]}


def set_geometry(outer: list, holes: list, bars: list, pairs: str = "", spacing: float = 150.0) -> dict:
    """Koordinat tablolarından geometri: proje modeliyle aynı geometri ve donatı denetimleri
    ("t i j" ara çubuk komutları dahil)."""
    try:
        outer = [[float(x), float(y)] for x, y in outer]
        holes = [[[float(x), float(y)] for x, y in h] for h in holes if len(h)]
        bars = [(float(x), float(y)) for x, y in bars]
        if len(outer) < 3:
            raise ValueError("Dış çevre en az 3 köşe olmalı")
        for k, h in enumerate(holes):
            if len(h) < 3:
                raise ValueError(f"Boşluk {k + 1} en az 3 köşe olmalı")
        jobs = r.parse_pairs(pairs or "")
        if jobs:
            bars = r.interpolate_bars(bars, [tuple(q) for q in jobs], float(spacing))
        problems = g.validate_geometry([tuple(q) for q in outer], [[tuple(q) for q in h] for h in holes])
        if problems:
            raise ValueError("; ".join(problems))
        bad = g.bars_outside(outer, holes, bars)
        if bad:
            raise ValueError(g.describe_outside(bad))
        dups = g.coincident_bars(bars)
        if dups:
            raise ValueError(g.describe_coincident(dups))
    except (ValueError, TypeError) as e:
        return {"error": str(e)}
    return {"error": "", "outer": outer, "holes": holes, "bars": [list(map(float, b)) for b in bars]}


def _clean_points(pts) -> list:
    """Art arda yinelenen noktaları ve kapanış tekrarını atar."""
    out = []
    for x, y in pts:
        q = [float(x), float(y)]
        if not out or abs(q[0] - out[-1][0]) > 1e-9 or abs(q[1] - out[-1][1]) > 1e-9:
            out.append(q)
    if len(out) > 1 and out[0] == out[-1]:
        out.pop()
    return out


def finish_polygon(kind: str, pts: list, outer: list, holes: list, bars: list) -> dict:
    """Çizilen çokgeni kapatır. `kind` "outer": yeni dış çevre (boşluklar silinir, donatı kalır);
    "hole": yeni boşluk (kesit bütün olarak doğrulanır, içinde kalan donatı silinir).
    Geçersizse `error` doludur ve hiçbir şey değişmez (taslak düzeltilebilir)."""
    try:
        pts = _clean_points(pts)
        outer = [[float(x), float(y)] for x, y in outer]
        holes = [[[float(x), float(y)] for x, y in h] for h in holes]
        bars = [[float(x), float(y)] for x, y in bars]
    except (TypeError, ValueError) as e:
        return {"error": f"Geçersiz nokta: {e}"}
    if len(pts) < 3:
        return {"error": "Kapalı bir çokgen için en az 3 nokta gerekir"}
    if kind == "hole":
        if len(outer) < 3:
            return {"error": "Boşluk dış çevrenin içinde kalmalı"}
        new_holes = holes + [pts]
        problems = g.validate_geometry([tuple(q) for q in outer], [[tuple(q) for q in h] for h in new_holes])
        if problems:
            return {"error": "Boşluk eklenmedi: " + "; ".join(problems)}
        keep = [b for b in bars if not any(g.point_in_polygon(b[0], b[1], h) for h in new_holes)]
        removed = len(bars) - len(keep)
        return {"error": "", "outer": outer, "holes": new_holes, "bars": keep,
                "message": "Boşluk eklendi" + (f"; içinde kalan {removed} donatı silindi" if removed else "")}
    problems = g.validate_geometry([tuple(q) for q in pts], [])
    if problems:
        return {"error": "Dış çevre değiştirilmedi: " + "; ".join(problems)
                         + " · son noktayı geri alıp (⌫) düzeltin ya da Esc ile vazgeçin"}
    return {"error": "", "outer": pts, "holes": [], "bars": bars,
            "message": "Dış çevre çizildi · donatı için Donatı / Dizi araçları ya da Çevreye otomatik yerleştir"}


def make_circle(cx: float, cy: float, R: float) -> dict:
    """Merkez ve yarıçaptan dairesel dış çevre (120 kenarlı çokgen, şablonlarla aynı)."""
    try:
        cx, cy, R = float(cx), float(cy), float(R)
    except (TypeError, ValueError):
        return {"error": "Geçersiz sayı"}
    if not (math.isfinite(cx) and math.isfinite(cy) and math.isfinite(R)) or not R > 0:
        return {"error": "Yarıçap sıfırdan büyük olmalı"}
    return {"error": "", "outer": [[cx - R + x, cy - R + y] for x, y in g.circle(2 * R)],
            "message": f"Daire D = {2 * R:g} mm (120 kenarlı çokgen)"}


def _section_info(model, n_vertices: int, n_holes: int) -> dict:
    s = model.section
    return {"Alan": f"{_fmt(s.area)} mm²", "Ağırlık merkezi": f"G ({s.xg:.1f}, {s.yg:.1f}) mm",
            "Ixg / Iyg": f"{s.Ixg:.3e} / {s.Iyg:.3e} mm⁴", "Ixyg": f"{s.Ixyg:.3e} mm⁴",
            "Geometri": f"{n_vertices} köşe, {n_holes} boşluk, {s.width:g} × {s.height:g} mm"}


def _row_text(d, gov: bool) -> dict:
    """Yük tablosunun sonuç hücresi."""
    mark = "  ◀" if gov else ""
    exact = {"As_required": _num(d.As_required), "As_calc": _num(d.As_calc), "selection": d.selection}
    warn = needs_attention(d)                   # UYARI ya da teorik uzama aşımı: satırda işaret
    if d.solution.status == "cozum_yok" or d.As_required != d.As_required:
        if d.diameter:                          # teorik alan yok, çap seçili: durum "Uyarı var"
            return {"text": f"— · {d.selection} ⚠{mark}", "bad": False, "warn": True, **exact}
        return {"text": f"çözüm yok{mark}", "bad": True, **exact}
    return {"text": _fmt(d.As_required) + (" ⚠" if warn else "") + mark, "bad": False, "warn": warn, **exact}


def _card(d, n_bars: int, idx: int, n_cases: int, gov: bool, rho_min: float, rho_max: float, code: bool) -> dict:
    """Sonuç kartı metinleri."""
    s = d.solution
    theory = s.status != "cozum_yok" and d.As_required == d.As_required
    solved = theory or bool(d.diameter)
    tag = ("  ·  belirleyici" if gov else "") if solved else "  ·  ÇÖZÜLEMEDİ"
    if solved and not theory:
        tag += "  ·  teorik alan bulunamadı"
    out = {"case": f"Yük durumu {idx + 1} / {n_cases}{tag}",
           "loads": f"Nd {input_number_text(d.Nd)} kN  ·  Mxd {input_number_text(d.Mxd)} kN.m  ·  Myd {input_number_text(d.Myd)} kN.m",
           "big": _fmt(d.As_required) if d.As_required == d.As_required else "—", "calc": "",
           "sel": "", "prov": "", "rho": "", "rho_frac": 0.0}
    if d.As_required > d.As_calc + 0.5:
        out["calc"] = f"hesaplanan {_fmt(d.As_calc)} mm² · " + (d.min_area_source or "en az donatı oranı (ρmin)")
    elif solved and not theory:
        out["calc"] = f"teorik Ast bulunamadı · {d.selection} taşıma denetimiyle seçildi"
    if d.diameter:
        out["sel"] = d.selection
        out["prov"] = f"{_fmt(d.As_provided)} mm² yerleşen"
        rho = d.rho_provided
        out["rho"] = f"Donatı oranı ρ = %{rho * 100:.2f}" + (
            f"   ·   sınırlar %{rho_min * 100:g} – %{rho_max * 100:g}" if code else "")
        out["rho_frac"] = min(rho / max(rho_max * 1.25, 1e-9), 1.0)
    elif not solved:
        out["sel"] = "Çözüm yok"
    else:
        out["sel"] = f"{n_bars} çubuk: çap yok"
        out["rho_frac"] = 1.0
    out["sel_bad"] = any(m.startswith(("UYARI", "Hesaplanan", "Çözüm")) for m in d.messages) or not d.diameter
    msgs = [(m, "bad" if m.startswith(("UYARI", "Hesaplanan", "Çözüm", "Gerekli alan çok")) else
             ("warn" if m.startswith(("Uyarı", STRAIN_NOTE)) else "info")) for m in d.messages]
    if s.message:
        msgs.append((s.message, "info"))
    if code:
        msgs.append((SCOPE_NOTE, "info"))
    out["messages"] = [{"text": t, "kind": k} for t, k in msgs]
    det = {}
    if math.isfinite(s.c):
        root = f" (Ast = {_fmt(s.Ast)} mm² kökü)" if s.status == "ok" and not theory else ""
        det["Tarafsız eksen"] = f"c = {s.c:.1f} mm · t = {s.t:.1f} mm · θ = {math.degrees(s.theta):.1f}°{root}"
        det["Basınç alanı"] = f"Acc = {_fmt(s.Acc)} mm²"
    else:
        det["Tarafsız eksen"] = s.uniform_state() if s.c == math.inf else "—"
        # Düzgün kısalmada bütün kesit basınçtadır; çizimdeki taralı alanla aynı bilgi.
        det["Basınç alanı"] = (f"Acc = {_fmt(s.Acc)} mm² (bütün kesit)" if s.c == math.inf and s.Acc > 0
                               else "—")
    # Akma, teorik çözümün durumudur (alanı s.Ast); seçilen donatının kendi dengesi değildir. Ast = 0'da
    # çubuk yoktur, sayı yanıltıcı olur.
    ny = int(s.yielded.sum()) if len(s.yielded) else 0
    det["Akmış donatı"] = (f"{ny} / {n_bars} (teorik durumda)" if math.isfinite(s.Ast) and s.Ast > 0
                           else "—")
    det["Çözüm"] = s.method_text()
    out["details"] = det
    return out


def _common(common, n_cases: int, row_selection: str) -> Optional[dict]:
    """Bütün yükler için proje donatısı (tek yükte ve satırla aynıysa gösterilmez)."""
    if common is None or (n_cases == 1 and common.diameter and common.selection == row_selection):
        return None
    if common.diameter:
        text = f"Bütün yükler için: {common.selection} ({_fmt(common.As_provided)} mm², ρ = %{common.rho * 100:.2f})"
        extra = list(common.messages)
        kind = ("bad" if any(m.startswith("UYARI") for m in extra) else "warn") if extra else "info"
    else:
        text = common.messages[0] if common.messages else "Bütün yükleri birlikte taşıyan çap yok"
        extra = list(common.messages[1:])
        kind = "bad"
    return {"text": "\n".join([text] + extra), "kind": kind}


def _drawing(d) -> dict:
    """Çizim: teorik denge (ya da kapasite) durumu. Çubuk çapı satırın seçimidir; durum yerleşen
    donatıya değil teorik alana aittir, başlık bunu söyler."""
    s = d.solution
    T = [_num(v) for v in s.T] if s.T is not None else []
    if s.status == "beton_yeterli":
        title = "Kapasite durumu · beton tek başına yeterli (Ast = 0)"
    elif math.isfinite(s.Ast):
        title = f"Teorik denge durumu · Ast = {_fmt(s.Ast)} mm²"
    else:
        title = ""
    has_steel = math.isfinite(s.Ast) and s.Ast > 0
    return {"compression": [list(map(float, q)) for q in s.compression_polygon],
            "T": T if len(T) == 2 and None not in T else None,   # tam çekme/düzgün kısalmada T yoktur
            "theta": _num(s.theta), "t": _num(s.t), "c": _num(s.c),
            "yielded": [bool(v) for v in s.yielded] if has_steel else [],
            "diameter": d.diameter, "title": title}


def _empty(status: str, kind: str, error: str, n_bars: int = 0) -> dict:
    return {"status": status, "kind": kind, "error": error, "section": None, "rows": [], "governing": -1,
            "selected": -1, "card": None, "common": None, "drawing": None, "n_bars": n_bars}


# Hesaba girmeyen alanlar: ad, notlar ve dosyanın hesap modeli kimliği. Yalnız bunlar değişince mekanik
# hesap yinelenmez, ama kart, durum ve rapor güncel projeyle yeniden kurulur.
_NOT_CALC = ("name", "notes", "calc_model")


def _calc_key(data: dict) -> str:
    return json.dumps({k: v for k, v in data.items() if k not in _NOT_CALC}, sort_keys=True)


def _cached_project(data: dict):
    """Son hesap bu verinin hesabıysa güncel ad/not/model kimliğiyle kurulmuş proje, değilse None."""
    if _last["key"] is None or not _last.get("results") or _last["key"] != _calc_key(data):
        return None
    try:
        return _project(data)
    except (ValueError, TypeError):
        return None


def compute(data: dict, selected: int = -1) -> dict:
    """Projeyi hesaplar; durum göstergesi, yük tablosu, sonuç kartı ve çizim verisini döndürür.

    Proje son hesaptakiyle aynıysa (yalnız seçili yük ya da ad/not/model kimliği değişti) sonuçlar yeniden
    kullanılır."""
    key = _calc_key(data)
    p = _cached_project(data)
    if p is not None:
        _last["project"] = p
        return _output(p, _last["model"], _last["results"], _last["common"], _last["section"], selected)
    _last["key"] = None
    try:
        p = _project(data)
    except (ValueError, TypeError) as e:
        return _empty("Hatalı giriş", "bad", str(e))
    if not p.outer and not p.holes and not p.bars:
        return _empty("Boş proje", "", "")       # henüz kesit yok: hata değil
    try:
        model = p.build_model()
    except Exception as e:                       # noqa: BLE001  (geçersiz kesit: iletisi gösterilir)
        return _empty("Eksik giriş", "warn", str(e), len(p.bars))
    section = _section_info(model, len(p.outer), len(p.holes))
    if not p.loads:
        out = _empty("Yük yok", "warn", "Yük durumu yok: Tasarım kuvvetleri kartından ekleyin", len(p.bars))
        out["section"] = section
        return out
    try:
        results = p.compute(model)
        common = p.common_selection(model, results)
    except Exception as e:                       # noqa: BLE001
        out = _empty("Hata", "bad", f"Hesap hatası: {e}", len(p.bars))
        out["section"] = section
        return out
    _last.update(key=key, project=p, model=model, results=results, common=common, section=section)
    return _output(p, model, results, common, section, selected)


def _output(p, model, results, common, section, selected: int) -> dict:
    gov = governing(results)
    # Seçim yoksa belirleyici (çözülemeyen varsa ilki) gösterilir; kullanıcının seçtiği satır, başka bir
    # yük çözülemese de korunur.
    sel = selected if 0 <= selected < len(results) else gov
    if not all_solved(results):
        status, kind = f"{sum(not is_solved(d) for d in results)} yük çözülemedi", "bad"
    elif common is not None and common.diameter is None and all(d.diameter for d in results):
        status, kind = "Ortak çap yok", "bad"
    else:
        bad = any(needs_attention(d) for d in results)
        bad = bad or (common is not None and any(m.startswith("UYARI") for m in common.messages))
        status, kind = ("Uyarı var", "warn") if bad else ("Güncel ✓", "ok")
    # Dosyanın hesap modeli bu programınkinden farklıysa yalnız açılışta değil kartta da sürekli görünür
    #. Kaydedince dosya güncel modelin olur.
    model_note = p.model_notice()
    if model_note and kind == "ok":
        status, kind = "Uyarı var", "warn"
    d = results[sel]
    card = _card(d, model.n_bars, sel, len(results), sel == gov, p.rho_min, p.rho_max, p.code_checks)
    if model_note:
        card["messages"].insert(0, {"text": model_note, "kind": "warn"})
    # Başka satırdaki teorik uzama aşımı ve kapalı denetimler gösterilen satırdan da görünür.
    others = [str(i + 1) for i, x in enumerate(results)
              if i != sel and any(m.startswith(STRAIN_NOTE) for m in x.messages)]
    if others:
        card["messages"].append({"text": f"Not: {', '.join(others)}. yükte teorik çelik uzaması %10'u aşıyor "
                                         f"(o satırı seçip ayrıntıya bakın).", "kind": "warn"})
    if not p.code_checks:
        card["messages"].insert(0, {"text": "Yönetmelik kontrolleri kapalı: en az ve en çok donatı, en küçük "
                                            "dışmerkezlik, eksenel kuvvet sınırları ve TS500 7.4.1/7.12 "
                                            "uygulanmadı.", "kind": "warn"})
    return {"status": status, "kind": kind, "error": "", "section": section,
            "rows": [_row_text(x, i == gov) for i, x in enumerate(results)], "governing": gov, "selected": sel,
            "card": card, "common": _common(common, len(results), d.selection), "drawing": _drawing(d),
            "n_bars": model.n_bars}


def report(data: dict, selected: int = -1) -> str:
    """Tam HTML rapor (bütün girdiler ve seçili yükün sonucu)."""
    p = _cached_project(data)
    if p is None:
        res = compute(data, selected)
        if _last["key"] is None:
            raise ValueError(res["error"] or res["status"])
        p = _last["project"]
    model, results, common = _last["model"], _last["results"], _last["common"]
    gov = governing(results)
    idx = selected if 0 <= selected < len(results) else gov
    body = report_html(p, model, results, idx, gov, common)
    return ("<!DOCTYPE html><html lang='tr'><head><meta charset='utf-8'><title>"
            f"{html.escape(p.name)} · KolonHesap raporu</title></head>"
            f"<body style='font-family:sans-serif;max-width:1100px;margin:24px auto;padding:0 16px'>{body}</body></html>")


def load_text(text: str) -> dict:
    """`.kolon` dosya metni -> proje sözlüğü ve (varsa) hesap modeli bildirimi."""
    p = Project.from_dict(parse_project_json(text))
    d = p.to_dict()
    d["calc_model"] = p.calc_model               # dosyadaki kimlik korunur (bildirim için)
    return {"project": d, "notice": p.load_notice()}


def _valid_row(base: dict, key: str, row) -> bool:
    """Tek bir yük ya da donatı satırı proje kurallarına (tür, sonluluk) uyuyor mu."""
    try:
        Project.from_dict({**base, key: [row]})
        return True
    except (ValueError, TypeError):
        return False


# Çift üyelerinin tek başına sınanmasında eş: üyeyle hiçbir geçerli değerde çelişmez.
NEUTRAL_PARTNER = {"min_diameter": {"max_diameter": None}, "max_diameter": {"min_diameter": 1},
                   "rho_min": {"rho_max": FIELD_RANGES["rho_max"][1]}, "rho_max": {"rho_min": FIELD_RANGES["rho_min"][0]}}


def recover_text(text: str) -> dict:
    """Okunamayan yerel kayıttan (`load_text` reddetti) kurtarılabilen proje.

    Her alan boş projenin üzerine tek tek denenir; geçerli olanlar korunur, geçersizler varsayılana
    döner. Birlikte geçersiz olan çiftler (en küçük/en büyük çap, ρmin/ρmax) gerekirse birlikte
    varsayılana döner. {"project": sözlük, "fixed": [varsayılana dönen alanlar]}; JSON nesnesi
    değilse ValueError."""
    dup = []

    def last_wins(pairs):                            # kurtarmada sonuncu alınır, ama bildirilir
        out = {}
        for k, v in pairs:
            if k in out:
                dup.append(k)
            out[k] = v
        return out

    raw = json.loads(text, parse_constant=_reject_constant, object_pairs_hook=last_wins)
    if not isinstance(raw, dict):
        raise ValueError("Kayıt bir JSON nesnesi değil")
    base = new_project()
    # Kaydın kimliği korunur, tanınmayan alanlar adıyla bildirilir.
    version, model = raw.get("version"), raw.get("calc_model")
    dropped = sorted(k for k in raw if k not in base)
    notes = []
    if not (_is_int(version) and 1 <= version <= FILE_VERSION):
        notes.append(f"Kaydın dosya sürümü {version!r}; bu program en çok v{FILE_VERSION} okur, kayıt bu "
                     f"sürüme göre yorumlandı.")
    if dropped:
        notes.append(f"Tanınmayan alanlar atıldı: {', '.join(dropped)}.")
    if dup:
        notes.append(f"Yinelenen alanlarda sonuncu alındı: {', '.join(sorted(set(dup)))}.")
    model = model if _is_int(model) and model >= 1 else None
    raw = {k: v for k, v in raw.items() if k in base and k not in ("version", "calc_model")}
    # Sınıf adı ile dayanım birlikte anlamlıdır: dayanım bozuk ya da eksikse bilinen sınıfın değeri
    # alınır; ad tanınmıyorsa ikisi birlikte varsayılana döner.
    fixed = []
    for name_key, value_key, classes in (("concrete_name", "fck", CONCRETE_CLASSES),
                                         ("steel_name", "fyk", STEEL_CLASSES)):
        if name_key not in raw and value_key not in raw:
            continue                                 # ikisi de yok: varsayılan sınıf (boş proje)
        try:
            Project.from_dict({**base, value_key: raw[value_key]})
            continue
        except (KeyError, ValueError, TypeError):
            pass
        name = raw.get(name_key)
        if isinstance(name, str) and name in classes:
            raw[value_key] = float(classes[name])
            fixed.append(f"{value_key} ({name} değeri)")
        else:
            fixed += [k for k in (name_key, value_key) if k in raw or k == value_key]
            raw.pop(value_key, None)
            raw.pop(name_key, None)
    pairs = (("min_diameter", "max_diameter"), ("rho_min", "rho_max"))
    paired = {k for pair in pairs for k in pair}
    keep = {}
    for k, v in raw.items():
        if k in paired:
            continue
        try:
            Project.from_dict({**base, k: v})
            keep[k] = v
        except (ValueError, TypeError):
            # Yük ve donatı listelerinde yalnız bozuk satırlar atılır; geçerli satırlar sırasıyla kalır ve
            # atılanlar özgün satır numarasıyla bildirilir. Kesit çevreleri satır satır kurtarılmaz: eksik köşe şekli değiştirir.
            if k in ("loads", "bars") and isinstance(v, list):
                # Tek geçiş: geçerliler sırasıyla, atılanlar özgün numarasıyla.
                good, lost = [], []
                for i, r in enumerate(v):
                    if _valid_row(base, k, r):
                        good.append(r)
                    else:
                        lost.append(i + 1)
                keep[k] = good
                label = "yük" if k == "loads" else "donatı"
                fixed.append(f"{k} ({label} satırı {', '.join(map(str, lost))} atıldı)")
            else:
                fixed.append(k)
    # İlişkili çiftler tekil döngüye girmez: her çift ham kayıttan birlikte sınanır. Birlikte geçersizse ve üyelerden biri kendi
    # başına (tür, aralık) bozuksa yalnız o döner, öteki varsayılan eşiyle uyuşuyorsa kalır; üyeler
    # tek tek geçerli ama birbiriyle çelişiyorsa (ρmin > ρmax) çift birlikte döner. Eksik üye varsayılandır.
    def valid(values):
        try:
            Project.from_dict({**base, **values})
            return True
        except (ValueError, TypeError):
            return False

    for pair in pairs:
        values = {k: raw[k] for k in pair if k in raw}
        if valid(values):
            keep.update(values)
            continue
        # Üye kendi başına, eşiyle çelişemeyeceği nötr bir eşle sınanır; varsayılan eşle sınanırsa
        # Φ12 > Φ10 ya da %6 > %5 çiftinin yalnız bir üyesi dönerdi.
        alone = {k: v for k, v in values.items() if valid({**NEUTRAL_PARTNER[k], k: v})}
        if len(alone) == len(values):            # üyeler birbiriyle çelişiyor
            alone = {}
        # Kalan üye, bozuk eşinin yerine gelecek varsayılanla da uyuşmalı (Φ"x" + Φ12: varsayılan Φ14 > Φ12;
        # %5 + ρmax "x": %5 > %4); uyuşmuyorsa çift birlikte varsayılana döner.
        if alone and not valid(alone):
            alone = {}
        fixed += [k for k in pair if k not in alone and (k in values or alone != values)]
        keep.update(alone)
    p = Project.from_dict({**base, **keep})          # hâlâ geçersizse ValueError
    d = p.to_dict()
    d["calc_model"] = model                          # kaydın kimliği (bilinmiyorsa None)
    p.calc_model = model
    notice = "\n".join(notes + ([p.model_notice()] if p.model_notice() else []))
    return {"project": d, "fixed": fixed, "dropped": dropped, "notice": notice}


def save_text(data: dict) -> str:
    """Proje sözlüğü -> `.kolon` dosya metni (`Project.save` ile aynı biçim ve geri okuma denetimi)."""
    p = _project(data)
    text = json.dumps(p.to_dict(), ensure_ascii=False, indent=2, allow_nan=False)
    Project.from_dict(json.loads(text))
    return text


_API = {"catalog": catalog, "new_project": new_project, "make_template": make_template, "auto_bars": auto_bars,
        "set_geometry": set_geometry, "finish_polygon": finish_polygon, "make_circle": make_circle,
        "compute": compute, "report": report, "load_text": load_text,
        "recover_text": recover_text, "save_text": save_text}


def call(name: str, args_json: str) -> str:
    """Tarayıcıdan tek giriş noktası: JSON argüman listesi -> JSON {"ok": sonuç} ya da {"error": metin}."""
    try:
        fn = _API[name]
        value = fn(*json.loads(args_json))
        return json.dumps({"ok": value}, ensure_ascii=False, allow_nan=False)
    except (ValueError, TypeError, KeyError) as e:
        return json.dumps({"error": str(e)}, ensure_ascii=False)
    except Exception as e:                       # noqa: BLE001  (beklenmeyen hata da kullanıcıya gösterilir)
        return json.dumps({"error": f"Beklenmeyen hata ({type(e).__name__}): {e}"}, ensure_ascii=False)
