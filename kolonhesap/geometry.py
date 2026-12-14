"""Çokgen kesit geometrisi.

Doküman kuralı: dış noktalar saat yönünde, boşluk (iç) noktaları saatin ters
yönünde numaralanır; dıştan boşluğa geçiş ve dönüş aynı köprü kenarı üzerinden
yapılır. Böylece boşluklu kesit tek bir nokta dizisiyle tanımlanır ve
(1.4)-(1.6) bağıntıları doğrudan geçerlidir.

Bu modül noktaları saat yönünde (dokümandaki A > 0 işaretiyle) tutar; ters
yönde verilen dizi otomatik ters çevrilir.
"""
from __future__ import annotations

import math
from typing import Iterable, List, Sequence, Tuple

import numpy as np

Point = Tuple[float, float]


def _as_array(points: Iterable[Sequence[float]]) -> np.ndarray:
    P = np.asarray(list(points), dtype=float)
    if P.ndim != 2 or P.shape[1] != 2:
        raise ValueError("Noktalar (x, y) çiftleri olmalıdır")
    if not np.isfinite(P).all():
        raise ValueError("Koordinatlarda sayı olmayan ya da sonsuz değer var")
    # Kapanış tekrarı: mutlak koordinattan bağımsız, kesit boyutuna göre tolerans
    # (np.allclose'un göreli toleransı büyük koordinatlarda gerçek köşeleri silerdi).
    span = float(np.ptp(P, axis=0).max()) if len(P) else 0.0
    if len(P) > 3 and np.all(np.abs(P[0] - P[-1]) <= 1e-9 * max(span, 1.0)):
        P = P[:-1]
    if len(P) < 3:
        raise ValueError("Kesit en az 3 noktadan oluşmalıdır")
    return P


def area_centroid(P: np.ndarray) -> Tuple[float, float, float]:
    """(1.4)-(1.6): alan ve ağırlık merkezi. Saat yönünde dizi için A > 0."""
    x, y = P[:, 0], P[:, 1]
    x1, y1 = np.roll(x, -1), np.roll(y, -1)
    A = 0.5 * np.sum((x1 - x) * (y1 + y))
    if abs(A) < 1e-12:
        return 0.0, 0.0, 0.0
    xg = -np.sum((y1 - y) * (x * x + x * x1 + x1 * x1)) / (6.0 * A)
    yg = np.sum((x1 - x) * (y * y + y * y1 + y1 * y1)) / (6.0 * A)
    return float(A), float(xg), float(yg)


def origin_inertia(P: np.ndarray) -> Tuple[float, float, float]:
    """Orijine göre Ix, Iy, Ixy (saat yönünde dizi için pozitif Ix, Iy).

    Not: Dokümandaki (1.7)-(1.9) bağıntıları da orijine göredir ve (1.8)'de
    saat yönündeki numaralamada bir eksi işareti eksiktir; burada düzeltilmiştir.
    """
    x, y = P[:, 0], P[:, 1]
    x1, y1 = np.roll(x, -1), np.roll(y, -1)
    Ix = np.sum((x1 - x) * (y1 + y) * (y1 * y1 + y * y)) / 12.0
    Iy = -np.sum((y1 - y) * (x1 + x) * (x1 * x1 + x * x)) / 12.0
    Ixy = np.sum((x1 - x) * (2 * x * y * y + (y1 + y) ** 2 * (x1 + x) + 2 * x1 * y1 * y1)) / 24.0
    return float(Ix), float(Iy), float(Ixy)


def clip_halfplane(P: np.ndarray, u: np.ndarray, d0: float) -> np.ndarray:
    """u·p >= d0 yarı düzlemi içinde kalan çokgeni döndürür (Sutherland-Hodgman).

    Dokümandaki basınç alanı algoritmasının vektörel karşılığıdır: uzaklığı
    pozitif/sıfır olan noktalar ile iTE'nin kenarları kestiği noktalar alınır.
    Konkav ve köprülü (boşluklu) kesitlerde de alan ve ağırlık merkezi doğrudur.
    """
    s = P @ u - d0
    Q = np.roll(P, -1, axis=0)
    sq = np.roll(s, -1)
    in_p = s >= 0.0
    cross = in_p != (sq >= 0.0)
    out = np.empty((len(P), 2, 2))
    out[:, 0] = P
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.where(cross, s / (s - sq), 0.0)
    out[:, 1] = P + t[:, None] * (Q - P)
    mask = np.stack([in_p, cross], axis=1)
    return out[mask]


class Section:
    """Boşluklu/boşluksuz genel çokgen kesit (mm)."""

    def __init__(self, points: Iterable[Sequence[float]], name: str = ""):
        P = _as_array(points)
        ref = P.min(axis=0)
        A, _, _ = area_centroid(P - ref)
        if A < 0:
            P = P[::-1].copy()
            A = -A
        if A <= 0:
            raise ValueError("Kesit alanı sıfır")
        try:
            outer, holes = split_ring(P)
        except ValueError as e:
            raise ValueError(f"Geçersiz kesit: {e}") from None
        problems = validate_geometry(outer, holes)
        if problems:
            raise ValueError("Geçersiz kesit: " + "; ".join(problems))
        vertices = {point for ring in [outer, *holes] for point in ring}
        if any(tuple(p) not in vertices for p in P):
            raise ValueError("Geçersiz kesit: köprü uçları çevrimin köşelerinde olmalı")
        self.points = P
        self.name = name
        # Sınır mesafesi ve içerme hesabı yalnız gerçek çevrimlere bakar.
        edges = [_edges(r) for r in [outer, *holes]]
        self._edge_from = np.vstack([start for start, _ in edges])
        self._edge_to = np.vstack([end for _, end in edges])
        # Sayısal kararlılık: integraller kesitin sol-alt köşesine taşınmış yerel
        # koordinatlarla hesaplanır (büyük mutlak koordinatlarda sadeleşme kaybı olmaz).
        L = P - ref
        self.area, xl, yl = area_centroid(L)
        Ix, Iy, Ixy = origin_inertia(L)
        self.Ixg = Ix - self.area * yl ** 2
        self.Iyg = Iy - self.area * xl ** 2
        self.Ixyg = Ixy - self.area * xl * yl
        self.xg, self.yg = float(xl + ref[0]), float(yl + ref[1])

    @property
    def bbox(self) -> Tuple[float, float, float, float]:
        (xmin, ymin), (xmax, ymax) = self.points.min(axis=0), self.points.max(axis=0)
        return float(xmin), float(ymin), float(xmax), float(ymax)

    @property
    def width(self) -> float:
        xmin, _, xmax, _ = self.bbox
        return xmax - xmin

    @property
    def height(self) -> float:
        _, ymin, _, ymax = self.bbox
        return ymax - ymin

    def contains(self, x: float, y: float, tol: float = 1e-6) -> bool:
        """Nokta betonun içinde mi (sınır dahil). Yalnız gerçek çevre ve boşluk kenarları
        kullanılır; köprü kenarları ne sınır sayılır ne de ışın sayımına girer."""
        p, q = self._edge_from, self._edge_to
        if _dist_to_segments(x, y, p, q) <= tol:
            return True
        cross = (p[:, 1] > y) != (q[:, 1] > y)
        p, q = p[cross], q[cross]
        xi = p[:, 0] + (y - p[:, 1]) * (q[:, 0] - p[:, 0]) / (q[:, 1] - p[:, 1])
        return bool(np.count_nonzero(x < xi) % 2)

    def boundary_distance(self, x: float, y: float) -> float:
        """Noktanın en yakın gerçek sınır kenarına (dış çevre ya da boşluk) uzaklığı."""
        return _dist_to_segments(x, y, self._edge_from, self._edge_to)

    def __repr__(self) -> str:
        return f"Section({self.name!r}, n={len(self.points)}, A={self.area:.1f} mm²)"


# --------------------------------------------------------------------------
# Kesit üreteçleri (orijin sol-alt köşede, kesit 1. bölgede)
# --------------------------------------------------------------------------

def _orient(points: Sequence[Point], clockwise: bool) -> List[Point]:
    P = np.asarray(points, float)
    A, _, _ = area_centroid(P - P[0])
    is_cw = A > 0
    pts = list(points)
    return pts if is_cw == clockwise else pts[::-1]


def split_ring(points: Iterable[Sequence[float]]) -> Tuple[List[Point], List[List[Point]]]:
    """Dokümandaki köprülü tek diziyi dış çevre + boşluklara ayırır.

    Bir köşe tekrar görüldüğünde aradaki kapalı yol ayrılır. İki köşeli
    geri dönüşler köprüdür. Kenarları topluca iptal etmek, bir boşluğun
    dış çevreyle paylaştığı kenarı da silebilirdi. Koordinatlar yuvarlanmaz.
    """
    P = _as_array(points)
    if area_centroid(P - P[0])[0] < 0:
        P = P[::-1]
    nodes = [tuple(map(float, point)) for point in P]
    path: List[Point] = []
    index: dict[Point, int] = {}
    outers: List[List[Point]] = []
    holes: List[List[Point]] = []
    for point in nodes + nodes[:1]:
        stop = index.get(point)
        if stop is None:
            index[point] = len(path)
            path.append(point)
            continue
        cycle = path[stop:]
        for vertex in cycle[1:]:
            del index[vertex]
        del path[stop + 1:]
        if len(cycle) < 3:
            continue
        ring = np.asarray(cycle, float) - cycle[0]
        area = area_centroid(ring)[0]
        if area == 0.0:
            raise ValueError("Bir çevrimin alanı sıfır")
        (outers if area > 0.0 else holes).append(cycle)
    if not outers:
        raise ValueError("Dış çevre bulunamadı")
    if len(outers) > 1:
        raise ValueError("Kesit birden çok ayrık parçadan oluşuyor")
    return outers[0], holes


def point_in_polygon(x: float, y: float, poly: Sequence[Sequence[float]]) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _segment_hits(P1, P2, Q1, Q2, tol: float) -> np.ndarray:
    """P1P2 (m kenar) ile Q1Q2 (k kenar) kesişim matrisi; değme ve çakışma dahil."""
    def orient(a, b, c):
        return ((b[..., 0] - a[..., 0]) * (c[..., 1] - a[..., 1])
                - (b[..., 1] - a[..., 1]) * (c[..., 0] - a[..., 0]))

    a, b = P1[:, None, :], P2[:, None, :]
    c, d = Q1[None, :, :], Q2[None, :, :]
    o1, o2 = orient(a, b, c), orient(a, b, d)
    o3, o4 = orient(c, d, a), orient(c, d, b)
    proper = (((o1 > 0) & (o2 < 0)) | ((o1 < 0) & (o2 > 0))) & (
        ((o3 > 0) & (o4 < 0)) | ((o3 < 0) & (o4 > 0)))

    def on_seg(p, q, r, o):        # r, pq doğru parçası üzerinde mi (o ~ 0 iken)
        return ((np.abs(o) <= tol) & (np.minimum(p[..., 0], q[..., 0]) - 1e-9 <= r[..., 0])
                & (r[..., 0] <= np.maximum(p[..., 0], q[..., 0]) + 1e-9)
                & (np.minimum(p[..., 1], q[..., 1]) - 1e-9 <= r[..., 1])
                & (r[..., 1] <= np.maximum(p[..., 1], q[..., 1]) + 1e-9))

    touch = on_seg(a, b, c, o1) | on_seg(a, b, d, o2) | on_seg(c, d, a, o3) | on_seg(c, d, b, o4)
    return proper | touch


def _edges(poly) -> Tuple[np.ndarray, np.ndarray]:
    P = np.asarray(poly, float)
    return P, np.roll(P, -1, axis=0)


def validate_geometry(outer: Sequence[Point], holes: Sequence[Sequence[Point]] = ()) -> List[str]:
    """Kesit tanımındaki geometrik hataları döndürür (boş liste: geçerli).

    Kendini kesen çevre, dış çevrenin dışına taşan ya da ona değen boşluk ve
    birbirini kesen boşluklar alan/atalet integrallerini anlamsız kılar.
    """
    problems: List[str] = []
    rings = [("Dış çevre", list(outer))] + [(f"Boşluk {k + 1}", list(h)) for k, h in enumerate(holes)]
    pts = [p for _, r in rings for p in r]
    if len(outer) < 3:
        return ["Dış çevre en az 3 köşe olmalı"]
    bad = [name for name, r in rings if len(r) and not np.isfinite(np.asarray(r, float)).all()]
    if bad:     # NaN karşılaştırmaları yanlış döndüğü için diğer denetimler güvenilmez
        return [f"{name}: sayı olmayan ya da sonsuz koordinat" for name in bad]
    ref = np.asarray(pts, float).min(axis=0)        # büyük koordinatlarda yerel çerçeve
    outer = [tuple(np.asarray(p, float) - ref) for p in outer]
    holes = [[tuple(np.asarray(p, float) - ref) for p in h] for h in holes]
    rings = [("Dış çevre", outer)] + [(f"Boşluk {k + 1}", h) for k, h in enumerate(holes)]
    pts = [p for _, r in rings for p in r]
    span = float(np.ptp(np.asarray(pts, float), axis=0).max()) or 1.0
    tol = 1e-12 * span * span
    for name, r in rings:
        if len(r) < 3:
            problems.append(f"{name} en az 3 köşe olmalı")
            continue
        # Önce kesişme: papyon gibi şekillerde işaretli alan sıfır çıkabilir; asıl hata kesişmedir.
        P1, P2 = _edges(r)
        hit = _segment_hits(P1, P2, P1, P2, tol)
        n = len(r)
        idx = np.arange(n)
        adj = ((idx[:, None] - idx[None, :]) % n <= 1) | ((idx[None, :] - idx[:, None]) % n <= 1)
        if (hit & ~adj).any():
            problems.append(f"{name} kendini kesiyor")
        elif abs(area_centroid(np.asarray(r, float))[0]) <= 1e-9 * span * span:
            problems.append(f"{name}: alan sıfır")
    for k, h in enumerate(holes):
        if len(h) < 3:
            continue
        if not all(point_in_polygon(x, y, outer) for x, y in h):
            problems.append(f"Boşluk {k + 1} dış çevrenin içinde değil")
            continue
        if _segment_hits(*_edges(h), *_edges(outer), tol).any():
            problems.append(f"Boşluk {k + 1} dış çevreye değiyor ya da onu kesiyor")
        for j in range(k):
            o = holes[j]
            if len(o) < 3:
                continue
            if (_segment_hits(*_edges(h), *_edges(o), tol).any()
                    or point_in_polygon(*h[0], o) or point_in_polygon(*o[0], h)):
                problems.append(f"Boşluk {j + 1} ile boşluk {k + 1} çakışıyor")
    return problems


def _dist_to_edges(x: float, y: float, poly) -> float:
    return _dist_to_segments(x, y, *_edges(poly))


def _dist_to_segments(x: float, y: float, P1: np.ndarray, P2: np.ndarray) -> float:
    d = P2 - P1
    L2 = (d * d).sum(axis=1)
    L2[L2 == 0] = 1.0
    t = np.clip(((x - P1[:, 0]) * d[:, 0] + (y - P1[:, 1]) * d[:, 1]) / L2, 0.0, 1.0)
    px, py = P1[:, 0] + t * d[:, 0], P1[:, 1] + t * d[:, 1]
    return float(np.hypot(px - x, py - y).min())


BAR_MIN_DISTANCE = 1.0      # mm; merkezleri bundan yakın iki çubuk üst üste sayılır


def coincident_bars(bars, min_distance: float = BAR_MIN_DISTANCE) -> List[Tuple[int, int]]:
    """Üst üste gelen donatı çiftleri (0 tabanlı sıra numaraları)."""
    B = np.asarray(bars, float).reshape(-1, 2)
    pairs: List[Tuple[int, int]] = []
    for i in range(len(B) - 1):
        d = np.hypot(*(B[i + 1:] - B[i]).T)
        pairs += [(i, i + 1 + int(j)) for j in np.nonzero(d < min_distance)[0]]
    return pairs


def describe_coincident(pairs) -> str:
    shown = ", ".join(f"{i + 1}–{j + 1}" for i, j in pairs[:6]) + (" …" if len(pairs) > 6 else "")
    return f"{len(pairs)} donatı çifti üst üste (no: {shown})"


def bars_outside(outer, holes, bars, tol: float = 1e-6) -> List[int]:
    """Beton dışında (dış çevrenin dışında ya da bir boşluğun içinde) kalan çubukların sırası.
    Sınır üzerindeki çubuklar (tol içinde) içeride sayılır."""
    bad = []
    for i, (x, y) in enumerate(bars):
        if not (math.isfinite(x) and math.isfinite(y)):
            bad.append(i)
            continue
        inside = point_in_polygon(x, y, outer) or _dist_to_edges(x, y, outer) <= tol
        for h in holes:
            if len(h) >= 3 and point_in_polygon(x, y, h) and _dist_to_edges(x, y, h) > tol:
                inside = False
        if not inside:
            bad.append(i)
    return bad


def describe_outside(bad) -> str:
    nos = ", ".join(str(i + 1) for i in bad[:8]) + (" …" if len(bad) > 8 else "")
    return f"{len(bad)} donatı betonun dışında ya da boşlukta (no: {nos})"


def polygon_with_holes(outer: Sequence[Point], holes: Sequence[Sequence[Point]] = ()) -> List[Point]:
    """Dış çevre + boşluklar -> dokümandaki tek dizi (köprülü) numaralama."""
    ring = _orient(outer, clockwise=True)
    for hole in holes:
        h = _orient(hole, clockwise=False)
        R, H = np.asarray(ring, float), np.asarray(h, float)
        d = ((R[:, None, :] - H[None, :, :]) ** 2).sum(axis=2)
        i, j = np.unravel_index(np.argmin(d), d.shape)
        hole_seq = h[j:] + h[:j] + [h[j]]
        ring = ring[: i + 1] + hole_seq + ring[i:]
    return [tuple(map(float, p)) for p in ring]


def _check_sizes(**sizes) -> None:
    for name, v in sizes.items():
        if not (math.isfinite(v) and v > 0):
            raise ValueError(f"Kesit ölçüsü {name} sonlu ve pozitif olmalı (verilen: {v!r})")


def rectangle(b: float, h: float) -> List[Point]:
    _check_sizes(b=b, h=h)
    return [(0.0, 0.0), (0.0, h), (b, h), (b, 0.0)]


def circle(D: float, n_seg: int = 120) -> List[Point]:
    _check_sizes(D=D)
    r = D / 2.0
    # saat yönünde, 0 derecede başlayarak
    return [(r + r * math.cos(-2 * math.pi * k / n_seg), r + r * math.sin(-2 * math.pi * k / n_seg))
            for k in range(n_seg)]


def ring(D: float, t: float, n_seg: int = 120) -> List[Point]:
    _check_sizes(D=D, t=t)
    if not t < D / 2.0:
        raise ValueError("Halka: et kalınlığı t, D/2'den küçük olmalı")
    r, ri = D / 2.0, D / 2.0 - t
    outer = circle(D, n_seg)
    inner = [(r + ri * math.cos(2 * math.pi * k / n_seg), r + ri * math.sin(2 * math.pi * k / n_seg))
             for k in range(n_seg)]
    return outer + [outer[0]] + inner + [inner[0]]


def octagon(D: float) -> List[Point]:
    """Düzgün sekizgen; D karşılıklı kenarlar arası mesafe."""
    _check_sizes(D=D)
    a = D / (1.0 + math.sqrt(2.0))  # kenar uzunluğu
    c = (D - a) / 2.0
    return [(c, 0.0), (0.0, c), (0.0, c + a), (c, D), (c + a, D), (D, c + a), (D, c), (c + a, 0.0)]


def box(B: float, H: float, tx: float, ty: float = None) -> List[Point]:
    """Kutu kesit: dış B x H, yan duvar tx, alt/üst duvar ty."""
    ty = tx if ty is None else ty
    _check_sizes(B=B, H=H, tx=tx, ty=ty)
    if not (tx < B / 2.0 and ty < H / 2.0):
        raise ValueError("Kutu: duvar kalınlıkları tx < B/2 ve ty < H/2 olmalı")
    outer = [(0.0, 0.0), (0.0, H), (B, H), (B, 0.0)]
    # Programdaki gibi sağ-üst köşeden boşluğa geçilir
    hole = [(B - tx, H - ty), (tx, H - ty), (tx, ty), (B - tx, ty)]
    return outer[:3] + hole + [hole[0], outer[2]] + outer[3:]
