"""Hazır kesit şablonları: dış çevre + boşluklar + varsayılan donatı.

Şablonlar yalnızca başlangıç geometrisi üretir; sonuç düzenlenebilir
çokgendir. Orijin kesitin sol-alt köşesindedir.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Dict, List, Sequence, Tuple

import numpy as np

from . import geometry as g
from . import rebar as r

Pt = Tuple[float, float]
Geometry = Tuple[List[Pt], List[List[Pt]]]


@dataclass(frozen=True)
class Template:
    key: str
    title: str
    fields: Sequence[Tuple[str, str, float]]      # (anahtar, etiket, varsayılan mm)
    shape: Callable[[Dict[str, float]], Geometry]
    bar_rule: str = "polygon"                     # rect | circle | box | polygon


def _rect(p):
    return g.rectangle(p["b"], p["h"]), []


def _circle(p):
    return g.circle(p["D"]), []


def _ring(p):
    D, t = p["D"], p["t"]
    n = 120
    r0, ri = D / 2, D / 2 - t
    inner = [(r0 + ri * math.cos(2 * math.pi * k / n), r0 + ri * math.sin(2 * math.pi * k / n)) for k in range(n)]
    return g.circle(D), [inner]


def _octagon(p):
    return g.octagon(p["D"]), []


def _box(p):
    B, H, tx, ty = p["B"], p["H"], p["tx"], p["ty"]
    return g.rectangle(B, H), [[(tx, ty), (B - tx, ty), (B - tx, H - ty), (tx, H - ty)]]


def _L(p):
    b, h, tw, tf = p["b"], p["h"], p["tw"], p["tf"]
    return [(0, 0), (0, h), (tw, h), (tw, tf), (b, tf), (b, 0)], []


def _T(p):
    b, h, tf, tw = p["b"], p["h"], p["tf"], p["tw"]
    c = (b - tw) / 2
    return [(c, 0), (c, h - tf), (0, h - tf), (0, h), (b, h), (b, h - tf), (c + tw, h - tf), (c + tw, 0)], []


def _I(p):
    b, h, tf, tw = p["b"], p["h"], p["tf"], p["tw"]
    c = (b - tw) / 2
    return [(0, 0), (0, tf), (c, tf), (c, h - tf), (0, h - tf), (0, h), (b, h), (b, h - tf), (c + tw, h - tf),
            (c + tw, tf), (b, tf), (b, 0)], []


def _C(p):
    b, h, tf, tw = p["b"], p["h"], p["tf"], p["tw"]
    return [(0, 0), (0, h), (b, h), (b, h - tf), (tw, h - tf), (tw, tf), (b, tf), (b, 0)], []


def _plus(p):
    b, h, t = p["b"], p["h"], p["t"]
    x1, x2, y1, y2 = (b - t) / 2, (b + t) / 2, (h - t) / 2, (h + t) / 2
    return [(0, y1), (0, y2), (x1, y2), (x1, h), (x2, h), (x2, y2), (b, y2), (b, y1), (x2, y1), (x2, 0),
            (x1, 0), (x1, y1)], []


TEMPLATES: Dict[str, Template] = {t.key: t for t in [
    Template("rect", "Dikdörtgen", [("b", "Genişlik b", 400), ("h", "Yükseklik h", 600)], _rect, "rect"),
    Template("circle", "Daire", [("D", "Çap D", 500)], _circle, "circle"),
    Template("ring", "Halka", [("D", "Dış çap D", 800), ("t", "Et kalınlığı t", 150)], _ring, "circle"),
    Template("octagon", "Sekizgen", [("D", "Karşılıklı kenar D", 500)], _octagon, "circle"),
    Template("box", "Kutu", [("B", "Genişlik B", 1000), ("H", "Yükseklik H", 1000),
                             ("tx", "Yan duvar tx", 200), ("ty", "Alt/üst duvar ty", 200)], _box, "box"),
    Template("L", "L kesit", [("b", "Genişlik b", 600), ("h", "Yükseklik h", 600),
                              ("tw", "Dikey kol kalınlığı", 250), ("tf", "Yatay kol kalınlığı", 250)], _L),
    Template("T", "T kesit", [("b", "Başlık genişliği b", 800), ("h", "Toplam yükseklik h", 700),
                              ("tf", "Başlık kalınlığı", 250), ("tw", "Gövde kalınlığı", 250)], _T),
    Template("I", "I kesit", [("b", "Başlık genişliği b", 800), ("h", "Toplam yükseklik h", 1000),
                              ("tf", "Başlık kalınlığı", 200), ("tw", "Gövde kalınlığı", 250)], _I),
    Template("C", "C / U kesit", [("b", "Genişlik b", 600), ("h", "Yükseklik h", 1000),
                                  ("tf", "Başlık kalınlığı", 200), ("tw", "Gövde kalınlığı", 250)], _C),
    Template("plus", "Artı kesit", [("b", "Genişlik b", 900), ("h", "Yükseklik h", 900),
                                    ("t", "Kol kalınlığı t", 300)], _plus),
]}


# Şablon ölçüleri arasındaki zorunlu ilişkiler (ihlalde hata metni)
LIMITS: Dict[str, Callable[[Dict[str, float]], str]] = {
    "ring": lambda p: "" if p["t"] < p["D"] / 2 else "et kalınlığı t, D/2'den küçük olmalı",
    "box": lambda p: "" if p["tx"] < p["B"] / 2 and p["ty"] < p["H"] / 2
    else "duvar kalınlıkları tx < B/2 ve ty < H/2 olmalı",
    "L": lambda p: "" if p["tw"] < p["b"] and p["tf"] < p["h"] else "kol kalınlıkları b ve h'den küçük olmalı",
    "T": lambda p: "" if p["tw"] < p["b"] and p["tf"] < p["h"] else "tw < b ve tf < h olmalı",
    "I": lambda p: "" if p["tw"] < p["b"] and 2 * p["tf"] < p["h"] else "tw < b ve 2·tf < h olmalı",
    "C": lambda p: "" if p["tw"] < p["b"] and 2 * p["tf"] < p["h"] else "tw < b ve 2·tf < h olmalı",
    "plus": lambda p: "" if p["t"] < p["b"] and p["t"] < p["h"] else "kol kalınlığı t, b ve h'den küçük olmalı",
}


def defaults(key: str) -> Dict[str, float]:
    return {k: v for k, _, v in TEMPLATES[key].fields}


def build(key: str, params: Dict[str, float], cover: float = 40.0, spacing: float = 150.0,
          with_bars: bool = True, hole_bars: bool = False):
    """Şablon -> (dış çevre, boşluklar, donatılar). hole_bars: boşlukların çevresine de (otomatik
    yerleşimdeki gibi) donatı; dış çevrenin şablon kuralı değişmez."""
    t = TEMPLATES[key]
    p = defaults(key)
    p.update(params)
    for k, v in p.items():
        if not (math.isfinite(v) and v > 0):
            raise ValueError(f"{t.title}: '{k}' sonlu ve pozitif olmalı")
    err = LIMITS.get(key, lambda _: "")(p)
    if err:
        raise ValueError(f"{t.title}: {err}")
    outer, holes = t.shape(p)
    problems = g.validate_geometry(outer, holes)       # ör. et kalınlığı kesitten büyük
    if problems:
        raise ValueError(f"{t.title}: " + "; ".join(problems))
    bars: List[Pt] = []
    if with_bars:
        if not (math.isfinite(cover) and cover > 0 and math.isfinite(spacing) and spacing > 0):
            raise ValueError("Paspayı ve donatı aralığı otomatik yerleşim için sonlu ve pozitif olmalı")
        if t.bar_rule in ("rect", "box"):
            b_, h_ = (p["b"], p["h"]) if t.bar_rule == "rect" else (p["B"], p["H"])
            _check_bar_count([g.rectangle(max(b_ - 2 * cover, 0), max(h_ - 2 * cover, 0))], spacing)
        elif t.bar_rule == "circle":
            _check_bar_count([g.circle(max(p["D"] - 2 * cover, 1e-9))], spacing)
        else:
            _check_bar_count([_offset_or(outer, cover)], spacing)
        if hole_bars and holes:
            _check_bar_count([_offset_or(h, -cover) for h in holes], spacing)
        if t.bar_rule == "rect":
            bars = r.rect_bars(p["b"], p["h"], cover, cover, spacing, spacing)
        elif t.bar_rule == "circle":
            bars = r.circle_bars(p["D"], cover, spacing)
        elif t.bar_rule == "box":
            bars = r.rect_bars(p["B"], p["H"], cover, cover, spacing, spacing)
        else:
            bars = r.polygon_bars(outer, cover, spacing)
        if hole_bars:
            for h in holes:
                bars += r.path_bars(r.offset_polygon(h, -cover), spacing)
        _check_exact_count(bars)
        check_clearance(outer, holes, bars, cover)
    return [tuple(map(float, q)) for q in outer], [[tuple(map(float, q)) for q in h] for h in holes], \
        [tuple(map(float, b)) for b in bars]


MAX_AUTO_BARS = r.MAX_BARS    # otomatik yerleşim ve şablonda en çok çubuk
def _curve_allowance(ring) -> float:
    """Çevredeki en büyük kenar payı (bilgi ve test için)."""
    return float(r._edge_allowances(ring).max())


def _check_bar_count(paths, spacing: float) -> None:
    """Çubuklar üretilmeden, çubukların dizileceği yolların uzunluğundan sayıyı denetler
    (çok küçük aralıkta arayüz donmasın). Kesin sınır üretimden sonra _check_exact_count'tadır."""
    length = 0.0
    for path in paths:
        P = np.asarray(path, float)
        length += float(np.hypot(*(np.roll(P, -1, axis=0) - P).T).sum())
    if length / spacing > MAX_AUTO_BARS * 1.05 + 4 * sum(len(p) for p in paths):
        raise ValueError(f"Çok fazla çubuk: yaklaşık {length / spacing:.0f} (en çok {MAX_AUTO_BARS}); "
                         f"aralığı büyütün")


def _check_exact_count(bars) -> None:
    if len(bars) > MAX_AUTO_BARS:
        raise ValueError(f"Çok fazla çubuk: {len(bars)} (en çok {MAX_AUTO_BARS}); aralığı büyütün")


def _offset_or(ring, d):
    """Sayı tahmini için ötelenmiş yol; öteleme olanaksızsa asıl çevre (hata üretimde verilir)."""
    try:
        return r.offset_polygon(ring, d, check=False)
    except ValueError:
        return ring


def check_clearance(outer, holes, bars, cover: float) -> None:
    """Her çubuğun beton içinde ve bütün sınırlara (dış çevre, boşluklar) en az
    paspayı kadar uzak olduğunu denetler; değilse ValueError.

    Eğri (daire) sınırlarda kirişin yaydan içeride kalma payı kadar, düz kenarlarda
    yalnız kayan nokta hatası kadar tolerans tanınır.
    """
    rings = [list(outer)] + [list(h) for h in holes if len(h) >= 3]
    span = float(np.ptp(np.asarray(outer, float), axis=0).max())
    eps = 1e-9 * span + 1e-6
    edges = []                                          # (başlangıç, bitiş, kenar payı) her sınır kenarı
    for ring in rings:
        P = np.asarray(ring, float)
        edges.append((P, np.roll(P, -1, axis=0), r._edge_allowances(ring)))
    P1 = np.vstack([e[0] for e in edges])
    P2 = np.vstack([e[1] for e in edges])
    allow = np.concatenate([e[2] for e in edges])
    d = P2 - P1
    L2 = (d * d).sum(axis=1)
    L2[L2 == 0] = 1.0
    bad = g.bars_outside(outer, rings[1:], bars)
    for i, (x, y) in enumerate(bars):
        if i in bad:
            continue
        t = np.clip(((x - P1[:, 0]) * d[:, 0] + (y - P1[:, 1]) * d[:, 1]) / L2, 0.0, 1.0)
        dist = np.hypot(P1[:, 0] + t * d[:, 0] - x, P1[:, 1] + t * d[:, 1] - y)
        if (dist < cover - allow - eps).any():        # her kenar kendi payıyla
            bad.append(i)
    if bad:
        raise ValueError(f"Paspayı ({cover:g} mm) sağlanamıyor: {len(bad)} çubuk beton sınırına çok yakın "
                         f"ya da beton dışında")
    dups = g.coincident_bars(bars)
    if dups:
        raise ValueError(f"Paspayı ({cover:g} mm) ile bu kesite donatı sığmıyor: {g.describe_coincident(dups)}")


def auto_perimeter_bars(outer, holes=(), cover: float = 40.0, spacing: float = 150.0, include_holes: bool = False):
    """Çizilmiş kesit için çevreye otomatik donatı (boşluk çevresi isteğe bağlı)."""
    if not (math.isfinite(cover) and cover > 0 and math.isfinite(spacing) and spacing > 0):
        raise ValueError("Paspayı ve donatı aralığı otomatik yerleşim için sonlu ve pozitif olmalı")
    # Geçersiz kesite (taşan ya da kesişen boşluk, kendini kesen çevre) boşluk donatısı istenmese de
    # yerleşim yapılmaz: üretilen donatı hesapta yine reddedilirdi.
    problems = g.validate_geometry(outer, holes)
    if problems:
        raise ValueError("Kesit geçersiz: " + "; ".join(problems))
    _check_bar_count([_offset_or(outer, cover)] + ([_offset_or(h, -cover) for h in holes] if include_holes else []),
                     spacing)
    bars = r.polygon_bars(outer, cover, spacing)
    if include_holes:
        for h in holes:
            bars += r.path_bars(r.offset_polygon(h, -cover), spacing)
    _check_exact_count(bars)
    check_clearance(outer, holes, bars, cover)
    return bars
