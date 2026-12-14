"""Donatı yerleşim üreteçleri.

Paspayı donatı merkezine kadar ölçülür. Donatı aralığından çubuk sayısı
türetilirken şu kurallar kullanılır:

* Dikdörtgen/kutu kenarı: aralık sayısı = floor(L / s)  (aralık >= s)
* Daire/halka/sekizgen:   çubuk sayısı = round(çevre / s)
* Çokgen kenarları ve "t i j" ara çubukları: aralık sayısı = round(L / s)

Otomatik çokgen yerleşiminde yalnız belirgin kırıklıklar (> 20°) köşe sayılır;
daireyi temsil eden çok kenarlı çevre tek bir eğri olarak eşit aralıkla donatılır.
"""
from __future__ import annotations

import math
import re
from typing import Iterable, List, Optional, Sequence, Tuple

import numpy as np

from .geometry import Point, _dist_to_edges, _orient, bars_outside, validate_geometry

RULES = {   # 1e-6 göreli tolerans: 72.99999 gibi kayan nokta oranları 73 sayılır
    "floor": lambda r: math.floor(r * (1 + 1e-6) + 1e-9),
    "ceil": lambda r: math.ceil(r * (1 - 1e-6) - 1e-9),
    "round": lambda r: int(math.floor(r + 0.5)),
}


def _positive_spacing(s) -> None:
    if not (s is not None and math.isfinite(s) and s > 0):
        raise ValueError(f"Donatı aralığı sonlu ve pozitif olmalı (verilen: {s!r})")


def _check_cover(*covers) -> None:
    for c in covers:
        if not (math.isfinite(c) and c >= 0):
            raise ValueError(f"Paspayı sonlu ve negatif olmayan bir değer olmalı (verilen: {c!r})")


def _check_count(n, minimum: int, what: str) -> None:
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) or n < minimum:
        raise ValueError(f"{what} en az {minimum} olan bir tam sayı olmalı (verilen: {n!r})")


def _n_intervals(L: float, s: Optional[float], rule: str) -> int:
    """s verilmezse (None) kenar tek aralıktır; verilirse sonlu ve pozitif olmalıdır."""
    if s is None:
        return 1
    _positive_spacing(s)
    return max(1, RULES[rule](L / s))


def _line(p: Point, q: Point, n_int: int, include_end: bool = False) -> List[Point]:
    k_end = n_int + 1 if include_end else n_int
    return [(p[0] + (q[0] - p[0]) * k / n_int, p[1] + (q[1] - p[1]) * k / n_int) for k in range(k_end)]


def perimeter_bars(corners: Sequence[Point], spacing=None, counts=None, rule: str = "floor") -> List[Point]:
    """Kapalı bir çokgenin köşelerine ve kenarlarına çubuk yerleştirir.

    counts verilirse her kenardaki aralık sayısıdır (köşeler dahil değil).
    """
    bars: List[Point] = []
    n = len(corners)
    for i in range(n):
        p, q = corners[i], corners[(i + 1) % n]
        if counts is not None:
            n_int = int(counts[i])
        else:
            s = spacing[i] if isinstance(spacing, (list, tuple)) else spacing
            n_int = _n_intervals(math.dist(p, q), s, rule)
        bars += _line(p, q, n_int)
    return bars


def rect_bars(b: float, h: float, cover_x: float, cover_y: Optional[float] = None,
              s_x: Optional[float] = None, s_y: Optional[float] = None,
              n_x: Optional[int] = None, n_y: Optional[int] = None,
              x0: float = 0.0, y0: float = 0.0) -> List[Point]:
    """Dikdörtgen çevre donatısı.

    n_x: b kenarındaki çubuk sayısı (köşeler dahil), n_y: h kenarındaki.
    None ya da 0 ise sayı s_x, s_y aralıklarından floor kuralıyla bulunur.
    """
    cover_y = cover_x if cover_y is None else cover_y
    _check_cover(cover_x, cover_y)
    for n_ in (n_x, n_y):
        if n_ is not None and not (n_ == 0 and not isinstance(n_, bool)):
            _check_count(n_, 2, "Bir kenardaki çubuk sayısı (iki köşe dahil)")
    Lx, Ly = b - 2 * cover_x, h - 2 * cover_y
    if Lx <= 0 or Ly <= 0:
        raise ValueError("Paspayı kesit boyutlarına göre çok büyük")
    ix = (n_x - 1) if n_x else _n_intervals(Lx, s_x, "floor")
    iy = (n_y - 1) if n_y else _n_intervals(Ly, s_y, "floor")
    c = [(x0 + cover_x, y0 + cover_y), (x0 + cover_x, y0 + h - cover_y),
         (x0 + b - cover_x, y0 + h - cover_y), (x0 + b - cover_x, y0 + cover_y)]
    return perimeter_bars(c, counts=[iy, ix, iy, ix])


def circle_bars(D: float, cover: float, spacing: Optional[float] = None, n: Optional[int] = None,
                center: Optional[Point] = None, start_deg: float = 0.0) -> List[Point]:
    """Daire, halka ve sekizgen kesitlerde çember üzerine eşit aralıklı çubuklar."""
    cx, cy = center if center else (D / 2.0, D / 2.0)
    _check_cover(cover)
    r = D / 2.0 - cover
    if r <= 0:
        raise ValueError("Paspayı kesit yarıçapına göre çok büyük")
    if n is None:
        _positive_spacing(spacing)
        n = max(3, RULES["round"](2 * math.pi * r / spacing))
    else:
        _check_count(n, 1, "Çubuk sayısı")
    a0 = math.radians(start_deg)
    return [(cx + r * math.cos(a0 + 2 * math.pi * k / n), cy + r * math.sin(a0 + 2 * math.pi * k / n))
            for k in range(n)]


CORNER_TURN_DEG = 20.0      # bundan büyük yön değişimi köşe sayılır (köşeye çubuk konur)
MAX_CHAMFER_TURN_DEG = 120.0
MIN_CORNER_GAP = 25.0       # mm; otomatik yerleşimde bundan yakın iki köşe çubuğu birleşir


def _cross(a, b) -> float:
    return float(a[0] * b[1] - a[1] * b[0])


def _line_corners(base, direction, N, d: float) -> np.ndarray:
    """d kadar ötelenmiş ardışık kenar doğrularının kesişimleri (köşe i: kenar i-1 ile i)."""
    out = []
    for i in range(len(base)):
        j = i - 1
        p1, d1 = base[j] + d * N[j], direction[j]
        p2, d2 = base[i] + d * N[i], direction[i]
        den = _cross(d1, d2)
        if abs(den) < 1e-12 * (np.linalg.norm(d1) * np.linalg.norm(d2)):
            out.append(base[i] + d * N[i])
        else:
            out.append(p1 + _cross(p2 - p1, d2) / den * d1)
    return np.asarray(out, float)


def _removable_edge(E, i: int) -> bool:
    """Ötelemede yok olabilecek kısa kenar: aynı yöne dönen iki küçük kırıklık arasında
    (pah ya da yuvarlatılmış köşe). Daralan bir kol (toplam dönüş 180°) buna girmez."""
    a, b, c = E[i - 1], E[i], E[(i + 1) % len(E)]
    t1 = math.atan2(_cross(a, b), float(a @ b))
    t2 = math.atan2(_cross(b, c), float(b @ c))
    return t1 * t2 > 0 and abs(t1 + t2) <= math.radians(MAX_CHAMFER_TURN_DEG)


def path_bars(points: Sequence[Point], spacing: float, rule: str = "round") -> List[Point]:
    """Kapalı çevreye donatı: her köşeye bir çubuk, köşeler arasındaki yol boyunca eşit
    aralık. Çubukların üst üste geleceği kadar yakın (< 25 mm) iki köşe tek çubukta birleşir."""
    _positive_spacing(spacing)
    P = np.asarray(points, float)
    P = P[np.linalg.norm(np.roll(P, -1, axis=0) - P, axis=1) > 1e-9]
    E = np.roll(P, -1, axis=0) - P
    L = np.linalg.norm(E, axis=1)
    s = np.concatenate([[0.0], np.cumsum(L)])          # köşelerin yay uzunluğu
    total = float(s[-1])
    corners = []
    for i in range(len(P)):
        a, b = E[i - 1], E[i]
        if abs(math.atan2(_cross(a, b), float(a @ b))) > math.radians(CORNER_TURN_DEG):
            corners.append(float(s[i]))
    while len(corners) > 1:                            # çok yakın köşeleri birleştir
        gaps = [(corners[(k + 1) % len(corners)] - c) % total for k, c in enumerate(corners)]
        k = int(np.argmin(gaps))
        if gaps[k] >= min(MIN_CORNER_GAP, spacing / 3.0):
            break
        mid = (corners[k] + gaps[k] / 2.0) % total
        drop = {k, (k + 1) % len(corners)}
        corners = sorted([c for m, c in enumerate(corners) if m not in drop] + [mid])
    if len(corners) < 2:                               # düzgün eğri (ör. daire)
        start = corners[0] if corners else 0.0
        n = max(3, RULES[rule](total / spacing))
        stations = [start + total * k / n for k in range(n)]
    else:
        stations = []
        for k, a in enumerate(corners):
            length = (corners[(k + 1) % len(corners)] - a) % total
            n = _n_intervals(length, spacing, rule)
            stations += [a + length * m / n for m in range(n)]
    out = []
    for t in stations:
        t %= total
        i = min(int(np.searchsorted(s, t, side="right")) - 1, len(P) - 1)
        q = P[i] + E[i] * ((t - s[i]) / L[i])
        out.append((float(q[0]), float(q[1])))
    return out


def offset_polygon(points: Sequence[Point], d: float, check: bool = True) -> List[Point]:
    """Boşluksuz basit çokgeni d kadar içe öteler (d < 0: dışa). Köşeler komşu kenar
    doğrularının kesişimidir.

    check=True iken öteleme denetlenir: kenar yönü tersine dönerse, ötelenmiş
    çevre kendini keserse ya da bir köşe asıl çevreye |d|'den yakın kalırsa
    (paspayı sağlanamıyorsa) ValueError verilir.
    """
    P = np.asarray(_orient(points, clockwise=True), float)
    keep = np.linalg.norm(np.roll(P, -1, axis=0) - P, axis=1) > 1e-9    # sıfır uzunluklu kenarlar
    P = P[keep]
    n = len(P)
    if n < 3:
        raise ValueError("Ötelenecek çevre en az 3 köşe olmalı")
    E = np.roll(P, -1, axis=0) - P
    L = np.linalg.norm(E, axis=1)
    N = np.stack([E[:, 1], -E[:, 0]], axis=1) / L[:, None]  # saat yönünde iç normal
    base = P
    while True:
        Q = _line_corners(base, E, N, d)
        reversed_ = ((np.roll(Q, -1, axis=0) - Q) * E).sum(axis=1) <= 0      # kenar yön değiştirdi
        drop = [i for i in np.nonzero(reversed_)[0] if len(E) > 3 and _removable_edge(E, int(i))]
        if not drop:
            break
        keep = np.arange(len(E)) != drop[0]            # ör. paspayından kısa pah kenarı kaybolur
        base, E, N = base[keep], E[keep], N[keep]
    if check and d != 0:
        msg = f"Paspayı ({abs(d):g} mm) bu çevre için çok büyük: ötelenmiş çevre çöküyor"
        if reversed_.any():
            raise ValueError(msg)
        if validate_geometry([tuple(q) for q in Q]):           # kendini kesiyor / alan sıfır
            raise ValueError(msg)
        tol = 1e-6 * max(abs(d), 1.0)
        if any(_dist_to_edges(x, y, P) < abs(d) - tol for x, y in Q):
            raise ValueError(msg)
    return [(float(x), float(y)) for x, y in Q]


def polygon_bars(points: Sequence[Point], cover: float, spacing: float, rule: str = "round") -> List[Point]:
    """Boşluksuz çokgen: paspayı kadar içeri ötelenmiş çevre üzerine çubuklar."""
    return path_bars(offset_polygon(points, cover), spacing, rule)


MAX_BARS = 2000             # otomatik yerleşim, şablon ve "t i j" ile üretilebilecek en çok çubuk


def interpolate_bars(bars: Sequence[Point], pairs: Iterable[Tuple[int, int]], spacing: float,
                     rule: str = "round") -> List[Point]:
    """Dokümandaki "t i j" komutu: i ve j nolu (1 tabanlı) çubuklar arasına
    donatı aralığına en yakın eşit aralıkla ara çubuklar ekler. Toplam çubuk sayısı
    koordinatlar üretilmeden önce MAX_BARS ile sınırlanır."""
    out = [tuple(map(float, b)) for b in bars]
    n0 = len(out)
    pairs = list(pairs)
    counts = []
    for i, j in pairs:
        if not (isinstance(i, int) and isinstance(j, int)) or not (1 <= i <= n0 and 1 <= j <= n0):
            raise ValueError(f"'t {i} {j}': çubuk numaraları 1–{n0} aralığında olmalı")
        if i == j:
            raise ValueError(f"'t {i} {j}': iki uç aynı çubuk olamaz")
        counts.append(_n_intervals(math.dist(out[i - 1], out[j - 1]), spacing, rule))
    total = n0 + sum(n - 1 for n in counts)            # iki uç zaten var
    if total > MAX_BARS:
        raise ValueError(f"Ara çubuklarla toplam {total} çubuk olur (en çok {MAX_BARS}); aralığı büyütün")
    for (i, j), n_int in zip(pairs, counts):
        out += _line(out[i - 1], out[j - 1], n_int)[1:]
    return out


_PAIR = re.compile(r"^\s*t?\s*(\d+)\s*[\s,\-]\s*(\d+)\s*$", re.IGNORECASE)


def parse_pairs(text: str) -> List[List[int]]:
    """'t2 3', '2 3', '2-3', '2,3' biçimindeki ara çubuk komutları (satır ya da ';' ile ayrılır).
    Anlaşılamayan satır ValueError verir; sessizce atlanmaz."""
    out = []
    for k, part in enumerate(re.split(r"[\n;]+", text), 1):
        if not part.strip():
            continue
        m = _PAIR.match(part)
        if not m:
            raise ValueError(f"Ara çubuk komutu {k}: '{part.strip()}' anlaşılamadı (biçim: t i j)")
        out.append([int(m.group(1)), int(m.group(2))])
    return out


SMOOTH_TURN_DEG = 20.0          # bundan küçük kırılmalar eğri (daire) parçası sayılabilir
MIN_CURVE_RUN = 6               # eğri sayılmak için art arda en az bu kadar yumuşak köşe


def _edge_allowances(ring) -> np.ndarray:
    """Her kenar için paspayı payı. Daire çok kenarlı çevreyle temsil edildiği için çembere
    göre yerleşen çubuk kirişe en çok sehim kadar (L·α/8) yakındır. Pay yalnız art arda
    en az MIN_CURVE_RUN yumuşak köşeden oluşan eğri parçalarındaki kenarlara verilir;
    tek bir küçük kırılma ya da düz kenar pay almaz."""
    P = np.asarray(ring, float)
    E = np.roll(P, -1, axis=0) - P
    L = np.hypot(E[:, 0], E[:, 1])
    prev = np.roll(E, 1, axis=0)
    turn = np.abs(np.arctan2(prev[:, 0] * E[:, 1] - prev[:, 1] * E[:, 0], (prev * E).sum(axis=1)))
    smooth = (turn > 1e-9) & (turn <= np.radians(SMOOTH_TURN_DEG))     # köşe i: kenar i-1 ile i arası
    n = len(P)
    in_run = np.zeros(n, bool)
    if smooth.all():
        in_run[:] = True
    elif smooth.any():
        start = int(np.argmin(smooth))                  # yumuşak olmayan bir köşeden başla
        run = []
        for k in range(1, n + 1):
            i = (start + k) % n
            if smooth[i]:
                run.append(i)
            else:
                if len(run) >= MIN_CURVE_RUN:
                    in_run[run] = True
                run = []
        if len(run) >= MIN_CURVE_RUN:
            in_run[run] = True
    curved = in_run & np.roll(in_run, -1)              # kenarın iki ucu da eğri parçasında
    return np.where(curved, L * np.maximum(turn, np.roll(turn, -1)) / 8.0 * 1.01, 0.0)


def _canonical_ring(ring):
    """Çevrim saat yönü tersine ve en küçük (x, y) köşesinden başlayacak biçimde: ölçüm, çevrimin
    hangi köşeden ve hangi yönde yazıldığından bağımsız olur."""
    pts = [tuple(map(float, q)) for q in ring]
    area = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]))
    if area < 0:
        pts.reverse()
    k = min(range(len(pts)), key=lambda i: pts[i])
    return pts[k:] + pts[:k]


def layout_stats(outer, holes, bars):
    """Var olan donatının ölçülen yerleşimi [mm]: (en küçük merkez–sınır uzaklığı, çevre çubuklarının
    ardışık aralığının en küçüğü, en büyüğü, en yakın iki merkezin uzaklığı, iç çubuk sayısı, eğri payı,
    beton dışındaki çubuk sayısı); çubuk ya da dış çevre yoksa None.

    Uzaklık işaretlidir: beton dışındaki (dış çevrenin dışında ya da boşlukta) çubuğunki negatiftir,
    "40 mm paspayı" gibi görünmez. Eğri payı, en küçük uzaklığın ölçüldüğü kenarın daire kirişi payıdır
    (`_edge_allowances`, şablon paspayı denetimiyle aynı): çembere göre yerleşen çubuk kirişe bu kadar
    yakındır, ölçüm hedefle karşılaştırılırken bu pay hata sayılmaz.

    Çevre çubukları, sınıra uzaklığı en küçük merkez paspayından en çok max(0,5·paspayı, 10 mm) fazla
    olanlardır; öteki çubuklar iç çubuktur ve çevre dizisine katılmaz. Her çevre çubuğu en yakın sınır
    çevrimine atanır, o çevrim boyunca izdüşümünün konumuna göre sıralanır; aralık aynı çevrimdeki
    ardışık merkezlerin uzaklığıdır (uzun açıklığı gizlemez). Çevrimler kurallı yazılır (`_canonical_ring`):
    sonuç çubukların sırasından, çevrimin başlangıç köşesinden ve yönünden bağımsızdır. Tek çubuklu
    çevrimde aralık yoktur (None). Tarayıcı arayüzündeki `layoutStats` bunun kopyasıdır."""
    rings = [_canonical_ring(r) for r in [outer, *holes] if len(r) >= 3]
    if len(outer) < 3 or not len(bars):
        return None
    allow = [_edge_allowances(ring) for ring in rings]
    pos = []
    for b in bars:
        x, y = float(b[0]), float(b[1])
        best = (math.inf, 0, 0.0, 0.0)
        for k, ring in enumerate(rings):
            run = 0.0
            for i in range(len(ring)):
                (x1, y1), (x2, y2) = ring[i], ring[(i + 1) % len(ring)]
                dx, dy = x2 - x1, y2 - y1
                L2 = dx * dx + dy * dy
                t = 0.0 if L2 == 0 else min(1.0, max(0.0, ((x - x1) * dx + (y - y1) * dy) / L2))
                dist = math.hypot(x - x1 - t * dx, y - y1 - t * dy)
                if dist < best[0] - 1e-9:
                    best = (dist, k, run + t * math.sqrt(L2), float(allow[k][i]))
                run += math.sqrt(L2)
        pos.append((best[:3], x, y, best[3]))
    out_idx = set(bars_outside(outer, [h for h in holes if len(h) >= 3], [(p[1], p[2]) for p in pos]))
    signed = [-p[0][0] if i in out_idx else p[0][0] for i, p in enumerate(pos)]
    low = min(range(len(pos)), key=lambda i: signed[i])
    slack = pos[low][3]
    cover = min(b[0][0] for b in pos)
    limit = cover + max(0.5 * cover, 10.0) + 1e-9
    groups = {}
    inner = 0                                   # beton dışındaki çubuk iç çubuk sayılmaz
    for i, ((dist, k, arc), x, y, _) in enumerate(pos):
        if dist <= limit:
            groups.setdefault(k, []).append((arc, x, y))
        elif i not in out_idx:
            inner += 1
    gaps = []
    for items in groups.values():
        if len(items) < 2:
            continue
        items.sort()
        for i in range(len(items)):
            (_, x1, y1), (_, x2, y2) = items[i], items[(i + 1) % len(items)]
            if len(items) == 2 and i == 1:
                break
            gaps.append(math.hypot(x2 - x1, y2 - y1))
    xy = np.asarray([(x, y) for _, x, y, _ in pos], float)
    nearest = None
    if len(xy) >= 2:
        d = np.hypot(xy[:, None, 0] - xy[None, :, 0], xy[:, None, 1] - xy[None, :, 1])
        np.fill_diagonal(d, np.inf)
        nearest = float(d.min())
    extra = (slack, len(out_idx))
    if not gaps:
        return (signed[low], None, None, nearest, inner) + extra
    return (signed[low], min(gaps), max(gaps), nearest, inner) + extra
