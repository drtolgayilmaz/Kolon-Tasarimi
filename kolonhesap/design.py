"""Tasarım katmanı: yönetmelik kontrolleri (TS500-2000, Deprem Yönetmeliği-2007)
ve donatı çapı seçimi. Çözücü (solver.py) saf mekanik hesabı yapar; burada
dokümandaki yönetmelik kuralları uygulanır.
"""
from __future__ import annotations

import math
import numbers

import numpy as np
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

from .geometry import coincident_bars, describe_outside, split_ring
from .solver import ColumnModel, ColumnSolver, Solution

ZERO_MOMENT = 1e-9   # kNm; bundan küçük moment bileşeninin yönü tanımsız sayılır

STANDARD_DIAMETERS = (8, 10, 12, 14, 16, 18, 20, 22, 24, 26, 28, 30, 32, 36, 40, 50)


def bar_area(d: float) -> float:
    return math.pi * d * d / 4.0


# TS500 (Şubat 2000) §7.4.1: ρt ≥ 0,01 (7.8); gerekli donatının en az 1,3 katı sağlanırsa sınır 0,005'e
# kadar azaltılabilir. Boyuna çubuk Φ14'ten küçük olamaz; bindirme bölgeleri dışında ρt ≤ 0,04 (7.9).
TS500_RHO_MIN = 0.01
TS500_RHO_REDUCED = 0.005
TS500_REDUCTION = 1.3
TS500_MIN_DIAMETER = 14
TS500_RHO_MAX = 0.04


def _pct(ratio: float, digits: Optional[int] = None) -> str:
    """Oranı Türkçe ondalıkla yüzde olarak yazar (0.005 -> "0,5")."""
    text = f"{100 * ratio:g}" if digits is None else f"{100 * ratio:.{digits}f}"
    return text.replace(".", ",")


def moment_text(value: float) -> str:
    """Moment [kNm] metni: iki ondalığa kadar, sıfırdan farklı değer sıfır yazılmaz, "-0" olmaz."""
    if value == 0:
        return "0"
    text = f"{round(value, 2):g}"
    if float(text) == 0:
        text = f"{value:.2g}"
    return text


def _dec(value: float, digits: int) -> str:
    """Sayıyı Türkçe ondalık virgülle yazar."""
    return f"{value:.{digits}f}".replace(".", ",")


def area_floor(opts: "DesignOptions", A: float, As_theory: float) -> Tuple[float, str, str]:
    """Yönetmelik denetiminde en az donatı alanı [mm²], (varsa) açıklama notu ve alt sınırın kaynağı
.

    Kullanıcının ρmin'i %1'in altındaysa bu bir indirimdir; TS500 indirime yalnız sağlanan donatı
    gerekli olanın en az 1,3 katıysa izin verir: alt sınır max(ρmin·A, min(%1·A, 1,3·As)). Teorik alan
    bilinmiyorsa indirim doğrulanamaz ve %1 uygulanır."""
    if not opts.code_checks:
        return 0.0, "", ""
    own = opts.rho_min * A
    if opts.rho_min >= TS500_RHO_MIN - 1e-12:
        return own, "", f"en az donatı oranı ρmin %{_pct(opts.rho_min)} = {own:.0f} mm²"
    full = TS500_RHO_MIN * A
    full_src = f"en az donatı oranı %1 = {full:.0f} mm²"
    if not math.isfinite(As_theory):
        return full, (f"Not: ρmin %{_pct(opts.rho_min)} indirimi doğrulanamadı (teorik alan bilinmiyor; "
                      f"TS500 7.4.1 gerekli alanın 1,3 katını ister); %1 uygulandı."), full_src
    reduced = TS500_REDUCTION * max(As_theory, 0.0)
    floor = max(own, min(full, reduced))
    if floor >= full - 1e-9:
        if As_theory >= full:                     # gerekli alan zaten %1'in üstünde: indirim konusu değil
            return full, "", full_src
        return full, (f"Not: ρmin %{_pct(opts.rho_min)} indirimi kullanılamadı: %1'in altında kalınca "
                      f"TS500 7.4.1 gerekli alanın 1,3 katını ister ({reduced:.0f} mm² ≥ %1); %1 uygulandı."), full_src
    if reduced > own:
        return floor, "", (f"1,3 × Ast = {reduced:.0f} mm² belirliyor (ρmin %{_pct(opts.rho_min)} tabanı "
                           f"{own:.0f} mm²; TS500 7.4.1 indirimi)")
    return floor, "", (f"ρmin %{_pct(opts.rho_min)} = {own:.0f} mm² (TS500 7.4.1 indirimi; 1,3 × Ast = "
                       f"{reduced:.0f} mm²)")


def _convex_hull(points: np.ndarray) -> np.ndarray:
    """Noktaların dışbükey örtüsü (saat yönü tersine; tekrar ve doğrusal ara noktalar olmadan)."""
    pts = sorted(set(map(tuple, np.asarray(points, float))))
    if len(pts) < 3:
        return np.asarray(pts, float)

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for q in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], q) <= 0:
            lower.pop()
        lower.append(q)
    for q in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], q) <= 0:
            upper.pop()
        upper.append(q)
    return np.asarray(lower[:-1] + upper[:-1], float)


def _in_hull(point, hull: np.ndarray, tol: float) -> bool:
    """Nokta örtünün içinde ya da ona `tol`'dan yakın mı (örtü doğru parçası ya da nokta olabilir)."""
    q = np.asarray(point, float)
    if len(hull) == 0:
        return False
    if len(hull) == 1:
        return float(np.hypot(*(q - hull[0]))) <= tol
    nxt = np.roll(hull, -1, axis=0)
    seg = nxt - hull
    rel = q - hull
    if len(hull) >= 3:
        cross = seg[:, 0] * rel[:, 1] - seg[:, 1] * rel[:, 0]
        if np.all(cross >= -tol * np.hypot(*seg.T)):
            return True
    t = np.clip(np.einsum("ij,ij->i", rel, seg) / np.maximum(np.einsum("ij,ij->i", seg, seg), 1e-300), 0, 1)
    dist = np.hypot(*(rel - seg * t[:, None]).T)
    return bool(dist.min() <= tol)


def _load_point(model: ColumnModel, Nd: float, Mxd: float, Myd: float):
    """Eksenel kuvvetin etki noktası: Mx = Σ F·(yg − y), My = Σ F·(x − xg) olduğundan (xg + My/N, yg − Mx/N)."""
    sec, N = model.section, Nd * 1e3
    return sec.xg + Myd * 1e6 / N, sec.yg - Mxd * 1e6 / N


def _tension_capacity(q: np.ndarray, tol: float) -> float:
    """En büyük S = Σsi; 0 ≤ si ≤ 1, |Σsi·qi|∞ ≤ tol·S (sınırlı değişkenli primal simpleks, dört satır).

    qi = pi − P (boyutsuz). Bu, kuvvet payları wi = si/S ile "Σwi = 1, |Σwi·pi − P|∞ ≤ tol, wi ≤ 1/S"
    probleminin tam doğrusal programıdır; gereken en büyük pay c = 1/S. Değişkenler: si (n), fx+, fx−, fy+, fy− ≥ 0, z3, z4 ≥ 0 (gevşek),
    a1, a2 = 0 (yapay; başlangıç tabanı). Satırlar: Σsi·qxi + fx+ − fx− + a1 = 0, Σsi·qyi + fy+ − fy− + a2 = 0,
    fx+ + fx− − tol·Σsi + z3 = 0, fy+ + fy− − tol·Σsi + z4 = 0. Başlangıç (her şey 0) uygundur. Giren
    değişken en büyük indirgenmiş maliyetle seçilir; art arda yozlaşmış adımlarda Bland kuralına geçilir
    (döngü olmaz)."""
    n = len(q)
    m = 4
    N = n + 8
    A = np.zeros((m, N))
    A[0, :n], A[1, :n] = q[:, 0], q[:, 1]
    A[2, :n] = A[3, :n] = -tol
    A[0, n], A[0, n + 1] = 1.0, -1.0
    A[1, n + 2], A[1, n + 3] = 1.0, -1.0
    A[2, n], A[2, n + 1] = 1.0, 1.0
    A[3, n + 2], A[3, n + 3] = 1.0, 1.0
    A[2, n + 4] = A[3, n + 5] = 1.0
    A[0, n + 6] = A[1, n + 7] = 1.0
    cost = np.zeros(N)
    cost[:n] = 1.0
    lo = np.zeros(N)
    hi = np.full(N, np.inf)
    hi[:n] = 1.0
    hi[n + 6:] = 0.0
    x = np.zeros(N)
    basis = [n + 6, n + 7, n + 4, n + 5]
    is_basic = np.zeros(N, bool)
    is_basic[basis] = True
    eps_d, eps_p = 1e-12, 1e-11
    stall = 0
    for _ in range(50 * N + 1000):
        B = A[:, basis]
        Binv = np.linalg.inv(B)
        nb = ~is_basic
        xb = -Binv @ (A[:, nb] @ x[nb])
        x[basis] = xb
        y = cost[basis] @ Binv
        d = cost - y @ A
        up = nb & (d > eps_d) & (x < hi - 1e-15)
        down = nb & (d < -eps_d) & (x > lo + 1e-15)
        cand = np.nonzero(up | down)[0]
        if not len(cand):
            break
        j = int(cand[0]) if stall > 30 else int(cand[np.argmax(np.abs(d[cand]))])
        sign = 1.0 if up[j] else -1.0
        alpha = Binv @ A[:, j]
        step, leave, leave_to = hi[j] - lo[j], -1, 0.0
        for r in range(m):
            a = sign * alpha[r]
            k = basis[r]
            if a > eps_p:
                t = (xb[r] - lo[k]) / a
                bound = lo[k]
            elif a < -eps_p:
                t = (hi[k] - xb[r]) / -a if np.isfinite(hi[k]) else np.inf
                bound = hi[k]
            else:
                continue
            t = max(t, 0.0)
            if t < step - 1e-15 or (leave >= 0 and t <= step + 1e-15 and stall > 30 and k < basis[leave]):
                step, leave, leave_to = t, r, bound
        if not np.isfinite(step):
            raise ArithmeticError("sınırsız doğrusal program")
        stall = stall + 1 if step <= 1e-15 else 0
        x[j] += sign * step
        if leave < 0:                                  # giren kendi öteki sınırına geçti
            continue
        k = basis[leave]
        x[k] = leave_to
        is_basic[k], is_basic[j] = False, True
        basis[leave] = j
    else:
        raise ArithmeticError("doğrusal program yakınsamadı")
    return float(np.clip(x[:n], 0.0, 1.0).sum())


def tension_only_area(model: ColumnModel, Nd: float, Mxd: float, Myd: float) -> float:
    """Yükün yalnız çubuk çekme kuvvetleriyle (her biri 0 ≤ Ti ≤ fyd·As/n, beton basıncı yok) dengelenebildiği
    en küçük toplam donatı alanı [mm²]; basınçta ya da yük donatı örtüsünün dışındaysa sonsuz.

    Kuvvet payları wi = Ti/|N| ≥ 0, Σwi = 1, Σwi·pi = P ve wi ≤ c olmalıdır; gereken en küçük c doğrusal
    programla tam çözülür. Eski yöntem 120 çubuğun üstünde 2048 yön örnekliyordu ve döndürülmüş 143 çubukta tek
    çubuğun taşıması gereken yükü yayılabilir sayıyordu. Konum toleransı 1e-9·D'dir (yük noktası en çok bu
    kadar kayabilir). Düzlem kesit uyumu aranmaz: bu gerekli bir koşuldur."""
    if not Nd < 0:
        return math.inf
    bars = np.asarray(model.bars, float)
    n = len(bars)
    point = np.asarray(_load_point(model, Nd, Mxd, Myd))
    D = max(model.section.width, model.section.height)
    if n == 0 or not _in_hull(point, _convex_hull(bars), 1e-9 * D):
        return math.inf
    S = _tension_capacity((bars - point) / D, 1e-9 / math.sqrt(2))   # kare tolerans dairenin içinde
    if not S > 0:
        return math.inf
    c_need = min(1.0, max(1.0 / n, 1.0 / S))
    return n * c_need * abs(Nd) * 1e3 / model.steel.fyd


def whole_section_tension(model: ColumnModel, Nd: float, Mxd: float, Myd: float,
                          As: Optional[float] = None) -> bool:
    """Kesitin tamamı çekmede olabilir mi: çekme kuvveti (Nd < 0) yalnız çubuk kuvvetleriyle dengelenebiliyor mu.

    As verilmezse yalnız yer koşulu: yük donatı merkezlerinin dışbükey örtüsünde. As verilirse kuvvet koşulu da: her çubuk en çok fyd·As/n
    taşır."""
    if not Nd < 0:
        return False
    if As is None:
        D = max(model.section.width, model.section.height)
        return _in_hull(_load_point(model, Nd, Mxd, Myd), _convex_hull(model.bars), 1e-9 * D)
    return As >= tension_only_area(model, Nd, Mxd, Myd) * (1 - 1e-9)


def tension_floor(model: ColumnModel, Nd: float, Mxd: float, Myd: float,
                  As: Optional[float] = None) -> Tuple[float, str]:
    """Bütün kesit çekmedeyken TS500 Denklem 7.12 alt sınırı: ρt ≥ 1,5·fctd/fyd.

    Kesitin tamamının çekmede olup olmadığı statikten bulunur (`whole_section_tension`; As verilirse o
    alanla yalnız çekmeyle denge kurulabilmesi aranır); çözücünün şekil değiştirme durumuna bakılmaz:
    modelde en çok kısalan lif hep εcu'dadır. fctk = 0,35·√fck (Denklem 3.1), fctd = fctk/γmc.
    Dönüş: (alan, kaynak metni)."""
    if not whole_section_tension(model, Nd, Mxd, Myd, As):
        return 0.0, ""
    con, st = model.concrete, model.steel
    fctd = 0.35 * math.sqrt(con.fck) / con.gamma_mc
    ratio = 1.5 * fctd / st.fyd
    area = ratio * model.section.area
    return area, (f"tam çekme: ρ ≥ 1,5·fctd/fyd = %{_pct(ratio, 3)} = {area:.0f} mm² (TS500 7.12; "
                  f"fctk = 0,35√fck = {_dec(0.35 * math.sqrt(con.fck), 2)} MPa)")


def code_deviations(opts: "DesignOptions", diameter: Optional[int], rho: float) -> List[str]:
    """Kullanıcı ayarlarıyla seçilen donatının TS500 §7.4.1'den sapmaları (yönetmelik denetimi açıkken)."""
    if not opts.code_checks or not diameter:
        return []
    out = []
    if diameter < TS500_MIN_DIAMETER:
        out.append(f"UYARI: Φ{diameter} < Φ{TS500_MIN_DIAMETER} (TS500 7.4.1: kolon boyuna çubuğu en az "
                   f"Φ{TS500_MIN_DIAMETER}; en küçük çap ayarı bunun altında).")
    if rho < TS500_RHO_REDUCED - 1e-12:
        out.append(f"UYARI: ρ = %{_pct(rho, 2)} < %0,5 (TS500 7.4.1 indirimle bile en az %0,5; ρmin ayarı "
                   f"bunun altında).")
    if rho > TS500_RHO_MAX + 1e-12 and opts.rho_max > TS500_RHO_MAX + 1e-12:
        out.append(f"UYARI: ρ = %{_pct(rho, 2)} > %4 (TS500 7.4.1: bindirme bölgeleri dışında en çok %4; "
                   f"ρmax ayarı bunun üstünde).")
    return out


TS500_RECT_MIN_WIDTH = 250.0      # §7.4.1: dikdörtgen kolon genişliği
TS500_CIRCLE_MIN_D = 300.0        # §7.4.1: daire kolon çapı
TS500_K1_TABLE_MAX_FCK = 50.0     # Çizelge 7.1 C16–C50
TS500_K1_TABLE_MIN_FCK = 16.0
TS500_EPS_CU = 0.003              # §7.1: beton ezilme birim kısalması
TS500_STEEL_STRAIN = 0.10         # §7.1: hesapta çelik uzaması en çok 0,10


def _simplify_ring(ring: np.ndarray, tol: float) -> np.ndarray:
    """Çakışan ardışık köşeleri ve aynı doğru üzerinde iki komşusunun arasında kalan köşeleri atar."""
    pts = [tuple(q) for q in ring]
    changed = True
    while changed and len(pts) > 3:
        changed = False
        for i in range(len(pts)):
            a, b, c = (np.asarray(pts[i - 1]), np.asarray(pts[i]), np.asarray(pts[(i + 1) % len(pts)]))
            u, v = b - a, c - b
            lu, lv = math.hypot(*u), math.hypot(*v)
            if lu <= tol or lv <= tol or (abs(u[0] * v[1] - u[1] * v[0]) <= 1e-9 * lu * lv and u @ v > 0):
                del pts[i]
                changed = True
                break
    return np.asarray(pts, float)


def _outline_kind(model: ColumnModel):
    """Dış çevre eksene paralel olmayabilen bir dikdörtgense ("rect", en kısa kenar), düzgün bir çokgen
    daire yaklaşımıysa ("circle", çap); boşluklu ya da başka kesitte (None, 0).

    Tanıma yerel koordinatta, kapanış tekrarı ve doğrusal ara köşeler atılarak yapılır: aynı geometri
    köşe yazımından ya da büyük koordinattan bağımsız tanınır."""
    if model.section.area <= 0:
        return None, 0.0
    outer, holes = split_ring(model.section.points)
    if holes:
        return None, 0.0
    pts = np.asarray(outer, float)
    D = float(np.ptp(pts, axis=0).max())
    pts = _simplify_ring(pts - pts.mean(axis=0), 1e-9 * D)
    if len(pts) < 3:
        return None, 0.0
    edges = np.roll(pts, -1, axis=0) - pts
    lengths = np.hypot(*edges.T)
    if len(pts) == 4:
        dots = [abs(float(edges[i] @ edges[(i + 1) % 4])) for i in range(4)]
        if max(dots) <= 1e-9 * float(lengths.max()) ** 2:
            return "rect", float(lengths.min())
    if len(pts) >= 24:
        G = pts.mean(axis=0)
        r = np.hypot(*(pts - G).T)
        if float(r.max() - r.min()) <= 1e-6 * float(r.max()):
            return "circle", 2.0 * float(r.mean())
    return None, 0.0


def model_notes(model: ColumnModel, opts: "DesignOptions") -> List[str]:
    """Malzeme ve kesitin TS500 kapsamı ve tutarlılığıyla ilgili iletiler.

    Elle girilen fcd/fyd, sınıf değişince eski değerle kalmış olabilir (dosya, geri alma, kurtarma):
    otomatik değerden farklıysa yazılır, karakteristik dayanımı aşıyorsa UYARI'dır. C50 üstü beton
    Çizelge 7.1'in dışındadır. Dikdörtgen ve daire kesitlerde §7.4.1 en küçük boyutları denetlenir;
    serbest çokgende bu koşullar denetlenmez (rapor kapsamında yazar)."""
    con, st = model.concrete, model.steel
    out = []
    auto_fcd = con.fck / con.gamma_mc
    if con.fcd_override is not None and abs(con.fcd_override - auto_fcd) > 1e-3 * auto_fcd:
        tag = "UYARI" if con.fcd_override > con.fck else "Not"
        out.append(f"{tag}: fcd elle {_dec(con.fcd_override, 2)} MPa kullanılıyor (fck/{_dec(con.gamma_mc, 2)} = "
                   f"{_dec(auto_fcd, 2)} MPa); beton sınıfıyla uyumunu denetleyin.")
    auto_fyd = st.fyk / st.gamma_ms
    if st.fyd_override is not None and abs(st.fyd_override - auto_fyd) > 1e-3 * auto_fyd:
        tag = "UYARI" if st.fyd_override > st.fyk else "Not"
        out.append(f"{tag}: fyd elle {_dec(st.fyd_override, 2)} MPa kullanılıyor (fyk/{_dec(st.gamma_ms, 2)} = "
                   f"{_dec(auto_fyd, 2)} MPa); çelik sınıfıyla uyumunu denetleyin.")
    if con.fck > TS500_K1_TABLE_MAX_FCK + 1e-9:
        out.append(f"Not: fck = {con.fck:g} MPa TS500 Çizelge 7.1'in (C16–C50) dışında; k1 = {_dec(con.k1, 2)} "
                   f"alındı (C50 değeri sürdürüldü).")
    elif con.fck < TS500_K1_TABLE_MIN_FCK - 1e-9:
        out.append(f"Not: fck = {con.fck:g} MPa TS500 Çizelge 7.1'in (C16–C50) dışında; k1 = {_dec(con.k1, 2)} "
                   f"alındı (C16 değeri sürdürüldü).")
    if abs(con.eps_cu - TS500_EPS_CU) > 1e-12:
        out.append(f"Not: εcu = {con.eps_cu:g}, TS500 7.1'deki {TS500_EPS_CU:g}'ten farklı; sonuç bu kabule "
                   f"göredir.")
    if opts.code_checks:
        kind, size = _outline_kind(model)
        if kind == "rect" and size < TS500_RECT_MIN_WIDTH - 1e-6:
            out.append(f"UYARI: Dikdörtgen kolon genişliği {size:.0f} mm < {TS500_RECT_MIN_WIDTH:.0f} mm "
                       f"(TS500 7.4.1).")
        elif kind == "circle" and size < TS500_CIRCLE_MIN_D - 1e-6:
            out.append(f"UYARI: Daire kolon çapı {size:.0f} mm < {TS500_CIRCLE_MIN_D:.0f} mm (TS500 7.4.1).")
        out += bar_layout_warnings(model)
    return out


TS500_CORNER_TURN_DEG = 50.0      # bundan keskin dönen dış köşe "köşe" sayılır (sekizgen 45°, dikdörtgen 90°)
MIN_BARS_CORNERLESS = 6     # köşesiz (daire, sekizgen) kesitte en az çubuk: TS500 7.4.1 fretli kolon


CORNER_COVER_SPREAD = 50.0     # yüzler arası paspayı farkı payı [mm]


def bar_layout_warnings(model: ColumnModel) -> List[str]:
    """Boyuna çubuk düzeninin TS500 7.4.1 ile açıkça çeliştiği durumlar.

    Dış çevrenin keskin (≥ 50° dönen) her dış köşesinde bir çubuk aranır: çubuğun köşeye komşu her kenar
    doğrusuna uzaklığı en çok c + max(c, 25 mm) ve köşeye uzaklığı bunun açıortaydaki karşılığından küçük
    olmalıdır. c o kenarın paspayıdır (en yakın çubuğun kenara uzaklığı; yüzlere göre farklı paspayı yanlış
    uyarı vermesin), ancak en küçük dış paspayı c0'ı 50 mm'den çok aşarsa (`CORNER_COVER_SPREAD`) kenarda
    çubuk sırası yok sayılır, c = c0 alınır (çubuksuz kenar ya da ortaya toplanmış çubuklar arama yarıçapını
    büyütmesin). Boşluk çevresi c'ye girmez:
    köşe denetimi yalnız dış çevreyle ilgilidir. Keskin köşesi olmayan kesitte (daire, sekizgen) en az
    6 çubuk aranır (fretli kolon koşulu; enine donatı tipi programda tanımlanmaz). Mekanik sonuç değişmez;
    yalnız uyarı verilir."""
    bars = np.asarray(model.bars, float)
    n = len(bars)
    if model.section.area <= 0 or n == 0:
        return []
    outer, _ = split_ring(model.section.points)
    pts = np.asarray(outer, float)
    D = float(np.ptp(pts, axis=0).max())
    pts = _simplify_ring(pts, 1e-9 * D)
    if len(pts) < 3:
        return []
    if float(np.sum(pts[:, 0] * np.roll(pts[:, 1], -1) - np.roll(pts[:, 0], -1) * pts[:, 1])) < 0:
        pts = pts[::-1]
    edges = np.roll(pts, -1, axis=0) - pts
    per_edge = _edge_distances(bars, pts).min(axis=0)          # her dış kenarın en yakın çubuğu
    c0 = float(per_edge.min())
    cap = c0 + CORNER_COVER_SPREAD
    covers = np.where(per_edge <= cap, per_edge, c0)
    lims = covers + np.maximum(covers, 25.0)
    used = []
    missing = 0
    corners = 0
    for i in range(len(pts)):
        a, b = edges[i - 1], edges[i]                    # köşeye gelen ve köşeden çıkan kenar
        la, lb = math.hypot(*a), math.hypot(*b)
        cross = a[0] * b[1] - a[1] * b[0]
        turn = math.degrees(math.atan2(cross, a @ b))
        if turn < TS500_CORNER_TURN_DEG:                       # içbükey ya da yumuşak köşe
            continue
        corners += 1
        Q = pts[i]
        rel = bars - Q
        d_in = np.abs(rel[:, 0] * a[1] - rel[:, 1] * a[0]) / la          # gelen kenar doğrusuna uzaklık
        d_out = np.abs(rel[:, 0] * b[1] - rel[:, 1] * b[0]) / lb         # çıkan kenar doğrusuna uzaklık
        lim_in, lim_out = float(lims[i - 1]), float(lims[i])
        used += [lim_in, lim_out]
        half = math.radians(180.0 - turn) / 2.0
        reach = max(lim_in, lim_out) / max(math.sin(half), 1e-6) + 1e-9 * D     # iki şeridin kesişimini kapsar
        ok = (d_in <= lim_in + 1e-9 * D) & (d_out <= lim_out + 1e-9 * D) & (np.hypot(*rel.T) <= reach)
        missing += not bool(ok.any())
    if corners:
        if missing:
            lo, hi = min(used), max(used)
            lim = f"{lo:.0f}" if f"{lo:.0f}" == f"{hi:.0f}" else f"{lo:.0f}–{hi:.0f}"
            return [f"UYARI: {corners} dış köşeden {missing} tanesinde boyuna çubuk yok (TS500 7.4.1: etriyeli "
                    f"kolonda her köşede çubuk; köşe çubuğu, köşe kenarlarına en çok {lim} mm uzaklıkta "
                    f"aranır)."]
        return []
    if n < MIN_BARS_CORNERLESS:
        return [f"UYARI: Köşesiz kesitte {n} boyuna çubuk; TS500 7.4.1 fretli kolonda en az "
                f"{MIN_BARS_CORNERLESS} çubuk ister (enine donatı tipi programda tanımlanmaz)."]
    return []


def _edge_distances(points: np.ndarray, ring: np.ndarray) -> np.ndarray:
    """Noktaların bir çevrimin her kenar parçasına uzaklığı (nokta × kenar)."""
    a = np.asarray(ring, float)
    b = np.roll(a, -1, axis=0)
    seg = b - a
    L2 = np.maximum(np.einsum("ij,ij->i", seg, seg), 1e-300)
    rel = points[:, None, :] - a[None, :, :]
    t = np.clip(np.einsum("pij,ij->pi", rel, seg) / L2, 0.0, 1.0)
    return np.hypot(*(rel - t[..., None] * seg[None, :, :]).transpose(2, 0, 1))



STRAIN_NOTE = "Not: Teorik durumda en büyük çelik uzaması"
# Sonuç kartında yönetmelik açıkken görünen kapsam satırı.
SCOPE_NOTE = ("Denetlenmeyenler: en küçük net aralık ve paspayı, I/T/L/kutu kesitte gövde ve duvar kalınlığı, "
              "etriye ve fret, narinlik, kesme (kapsam raporda).")



# Eksenel kuvvet sınırları "≤" ile tanımlıdır (TS500 Denk. 7.7: Nd ≤ 0,90 fcd Ac): eşitlik aşım değildir.
# Yalnız kayan nokta yuvarlamasından büyük fark aşım sayılır. Göreli 1e-12, 4 MN'de ~4e-6 N; 1 N aşım yakalanır.
LIMIT_RTOL = 1e-12


def exceeds_limit(value: float, limit: float) -> bool:
    return value - limit > LIMIT_RTOL * abs(limit)


def input_number_text(v: float) -> str:
    """Girilen yükün gösterimi: 15 anlamlı basamak (girilen ondalıkları korur, kayan nokta artığını
    göstermez). `:g`'nin 6 basamağı 4164,929 ile 4164,931'i aynı yazıyordu."""
    return "0" if v == 0 else f"{v:.15g}"


def needs_attention(d: "DesignResult") -> bool:
    """Durum göstergesinin "Uyarı var" demesi gereken satır: çap yok, UYARI, teorik alan bulunamadı
 ya da teorik çelik uzaması %10'u aşıyor."""
    return (d.diameter is None or d.solution.status == "cozum_yok" or not math.isfinite(d.As_required)
            or any(m.startswith(("UYARI", STRAIN_NOTE)) for m in d.messages))


def strain_notes(sol: Solution) -> List[str]:
    """Teorik durumda çeliğin en büyük sonlu uzaması TS500 §7.1'deki 0,10'u aşıyorsa not.
    Model kopma uzamasını sınırlamaz; aşım seçilen çapın yetersizliğini tek başına göstermez."""
    eps = np.asarray(sol.eps, float)
    eps = eps[np.isfinite(eps)]
    if sol.status != "ok" or eps.size == 0:
        return []
    worst = -float(eps.min())
    if worst <= TS500_STEEL_STRAIN:
        return []
    return [f"{STRAIN_NOTE} %{_pct(worst, 1)} > %10 (TS500 7.1 varsayımı); "
            f"model kopma uzamasını sınırlamaz."]


@dataclass
class DesignOptions:
    code_checks: bool = True                 # False: yalnız teorik alan (yönetmelik sınırı yok)
    rho_min: float = 0.01
    rho_max: float = 0.04
    min_eccentricity: bool = True            # TS500: e_min = 15 mm + 0.03 h
    axial_limit_fck: float = 0.50            # DY2007: Nd <= 0.50 fck Ac
    axial_limit_fcd: float = 0.90            # TS500:  Nd <= 0.90 fcd Ac
    diameters: Sequence[int] = STANDARD_DIAMETERS
    min_diameter: int = 14
    max_diameter: Optional[int] = None


@dataclass
class DesignResult:
    solution: Solution
    Nd: float
    Mxd: float                 # kullanılan (gerekirse min momente büyütülmüş)
    Myd: float
    As_calc: float             # hesaplanan Ast
    As_required: float         # min donatı dahil
    n_bars: int
    diameter: Optional[int]    # None: uygun çap yok
    As_provided: float
    rho_provided: float
    messages: List[str] = field(default_factory=list)
    moment_cases: List[Tuple[float, float]] = field(default_factory=list)   # denenen (Mx, My) adayları
    inputs: Optional[Tuple[float, float, float]] = None    # girilen (Nd, Mxd, Myd)
    model_key: Optional[tuple] = None                      # hesaplandığı modelin durumu (state_key)
    options_key: Optional[tuple] = None                    # hesaplandığı tasarım ayarları (options_key)
    min_area: float = 0.0                                  # uygulanan en az donatı alanı (area_floor)
    min_area_source: str = ""                              # alt sınırın kaynağı (kart ve rapor için)
    # Tam çekme bandı (alan_alt, 7.12 alanı): alanı bu aralıkta olan donatı yükü yalnız çekmeyle de
    # dengeleyebilir ama 7.12'yi sağlamaz; ortak seçim de bu alanları kullanmaz.
    tension_band: Optional[Tuple[float, float]] = None

    @property
    def selection(self) -> str:
        return f"{self.n_bars}Φ{self.diameter}" if self.diameter else "?"

    def summary(self) -> str:
        s = (f"Hesaplanan Ast = {self.As_calc:.0f} mm²   Seçilen: {self.selection}"
             f" ({self.As_provided:.0f} mm²)   oran = {self.rho_provided:.4f}")
        for m in self.messages:
            s += f"\n  - {m}"
        return s


def options_key(opts: DesignOptions) -> tuple:
    """Tasarım ayarlarının karşılaştırılabilir anlık kopyası (çap listesi dahil)."""
    return (bool(opts.code_checks), float(opts.rho_min), float(opts.rho_max), bool(opts.min_eccentricity),
            float(opts.axial_limit_fck), float(opts.axial_limit_fcd), tuple(sorted(opts.diameters)),
            opts.min_diameter, opts.max_diameter)


def check_options(opts: DesignOptions) -> None:
    """Doğrudan verilen tasarım seçeneklerini denetler; NaN eşikler denetimleri sessizce kapatmasın."""
    def number(v) -> bool:
        return isinstance(v, numbers.Real) and not isinstance(v, bool) and math.isfinite(v)

    errs = []
    diameters = list(opts.diameters)
    if not diameters or not all(number(d) and d > 0 for d in diameters):
        errs.append("çap listesi boş olmamalı ve çaplar pozitif olmalı")
    if not (number(opts.min_diameter) and opts.min_diameter > 0):
        errs.append("en küçük çap pozitif olmalı")
    if opts.max_diameter is not None:
        if not (number(opts.max_diameter) and opts.max_diameter > 0):
            errs.append("en büyük çap pozitif olmalı")
        elif number(opts.min_diameter) and opts.max_diameter < opts.min_diameter:
            errs.append("en büyük çap en küçük çaptan küçük olamaz")
    if not (number(opts.rho_min) and number(opts.rho_max) and 0 <= opts.rho_min <= opts.rho_max):
        errs.append("donatı oranı sınırları 0 ≤ ρmin ≤ ρmax olmalı")
    if not all(number(v) and v > 0 for v in (opts.axial_limit_fck, opts.axial_limit_fcd)):
        errs.append("eksenel kuvvet sınırı katsayıları pozitif olmalı")
    if errs:
        raise ValueError("Geçersiz tasarım ayarı: " + "; ".join(errs))


def placement_warnings(model: ColumnModel, diameter: float, skip=()) -> List[str]:
    """Seçilen çapla çubuk gövdeleri birbirine ya da beton sınırına giriyorsa uyarı metinleri.
    Yönetmeliğin en küçük net aralık ve paspayı koşulları denetlenmez. skip: beton dışındakiler."""
    out = []
    pairs = coincident_bars(model.bars, diameter - 1e-6)
    if pairs:
        shown = ", ".join(f"{i + 1}–{j + 1}" for i, j in pairs[:4]) + (" …" if len(pairs) > 4 else "")
        out.append(f"UYARI: Φ{diameter} çubuklar sığmıyor, merkez aralığı çaptan küçük: "
                   f"{len(pairs)} çift (no: {shown})")
    cut = [i + 1 for i, (x, y) in enumerate(model.bars)
           if i not in skip and model.section.boundary_distance(x, y) < diameter / 2.0 - 1e-6]
    if cut:
        nos = ", ".join(map(str, cut[:8])) + (" …" if len(cut) > 8 else "")
        out.append(f"UYARI: {len(cut)} donatı Φ{diameter} çapıyla beton sınırını aşıyor "
                   f"(merkez sınıra Φ/2'den yakın; no: {nos})")
    return out


def disc_fits(model: ColumnModel, diameter: float) -> bool:
    """Beton düşümünün geometrik varsayımı: bütün çubuk merkezleri betonun içinde, Φ çaplı daireler
    birbirinden ayrık ve beton sınırını aşmıyor. Kesitli düşümde eksenel kuvvetin derinlikle artması
    (tek denge derinliği) buna dayanır; sağlanmayan çap düşüm açıkken aday sayılmaz."""
    if _outside_bars(model):
        return False
    return not placement_warnings(model, diameter)


def bars_fit(model: ColumnModel, diameter: float) -> bool:
    """Φ çaplı çubuklar yerleşime sığıyor mu: bütün merkezler
    betonun içinde, gövdeler birbirine girmiyor ve beton sınırını aşmıyor. Beton düşümü ayarı yerleşimin
    geçerliliğini değiştirmez (düşümün varsayımı `disc_fits` ile aynıdır)."""
    return disc_fits(model, diameter)


def check_bar_plan(model: ColumnModel) -> None:
    """Merkezi betonun dışında ya da boşlukta olan çubuk varsa ValueError (çubuk numaralarıyla).
    `design_column` ve `common_selection` kapasite hesabına geçmeden bunu çağırır;
    alt düzey mekanik inceleme için `ColumnSolver` düşüm kapalıyken böyle bir modelle de kurulabilir."""
    bad = sorted(_outside_bars(model))
    if bad:
        raise ValueError(f"Geçersiz donatı planı: {describe_outside(bad)}; çap seçilemez")


def _outside_bars(model: ColumnModel) -> set:
    return {i for i, (x, y) in enumerate(model.bars) if not model.section.contains(x, y)}


@dataclass
class ProjectSelection:
    """Bütün yük durumlarını birlikte karşılayan donatı (aynı çubuk planı, tek çap)."""
    diameter: Optional[int]
    n_bars: int
    As_provided: float
    rho: float
    messages: List[str] = field(default_factory=list)

    @property
    def selection(self) -> str:
        return f"{self.n_bars}Φ{self.diameter}" if self.diameter else "?"


def common_selection(model: ColumnModel, results: Sequence["DesignResult"], options: Optional[DesignOptions] = None,
                     solver: Optional[ColumnSolver] = None) -> ProjectSelection:
    """Her yük kendi en küçük çapını seçer; proje için ise bütün yükleri birlikte taşıyan en
    küçük çap gerekir. Simetrik olmayan donatıda taşıma gücü alanla azalabildiği için bu,
    satır çaplarının en büyüğü olmayabilir; hiç olmayabilir de."""
    opts = options or DesignOptions()
    check_options(opts)
    if solver is not None and solver.model is not model:
        raise ValueError("Verilen çözücü başka bir modele ait; çözücü aynı model nesnesiyle kurulmalı")
    key = model.state_key()
    if any(d.model_key is not None and d.model_key != key for d in results):
        raise ValueError("Sonuçlar bu modelle hesaplanmamış (kesit, donatı ya da malzeme farklı); yeniden hesaplayın")
    # Ayarlar değişince en az donatı, çap sınırları ve moment adayları da değişir: eski sonuç kullanılmaz.
    check_bar_plan(model)            # önceki sonuçlar yeniden kullanılmadan önce
    okey = options_key(opts)
    if any(d.options_key is not None and d.options_key != okey for d in results):
        raise ValueError("Sonuçlar bu tasarım ayarlarıyla hesaplanmamış (oran, çap ya da yönetmelik ayarı farklı); "
                         "yeniden hesaplayın")
    solver = solver or ColumnSolver(model)
    n, A = model.n_bars, model.section.area
    none = lambda msg: ProjectSelection(None, n, float("nan"), float("nan"), [msg])
    if not results:
        return none("Yük durumu yok.")
    # Teorik alanı bulunamasa da çapı taşıma denetimiyle doğrulanmış satır geçerlidir;
    # proje için yalnız çapı olmayan satır engeldir. Alan süzgeci uygulanmaz (doğrulanmamış
    # bir kök içerebilir); en az donatı koşulunu satır çapları zaten sağlar.
    if any(d.diameter is None for d in results):
        bad = any(d.solution.status == "cozum_yok" for d in results if d.diameter is None)
        return none("Çözülemeyen yük durumu var; proje donatısı belirlenemez." if bad else
                    "Bir yük durumu için uygun çap yok; proje donatısı belirlenemez.")
    start = max(d.diameter for d in results)      # her yük en az kendi seçtiği çapı ister

    def carries_all(dia) -> bool:
        area = n * bar_area(dia)
        own = lambda d: d.diameter == dia and d.model_key == key      # satır bu çapı bu modelde sınadı
        return all(own(d) or solver.carries(d.Nd, mx, my, area)
                   for d in results for mx, my in (d.moment_cases or [(d.Mxd, d.Myd)]))

    # Satırların kendi alt sınırları (TS500 1,3 kat koşulu dahil); satır çapları bunları zaten sağlar.
    floor = max(d.min_area if d.options_key is not None else area_floor(opts, A, d.As_calc)[0]
                for d in results)
    bands = [d.tension_band for d in results if d.tension_band is not None]

    def in_bands(dia) -> bool:          # yalnız çekmeyle dengelenebilir ama 7.12'yi sağlamaz
        area = n * bar_area(dia)
        return any(lo * (1 - 1e-9) <= area < hi - 1e-9 for lo, hi in bands)

    for dia in candidate_diameters(opts):
        if (dia >= start and n * bar_area(dia) >= floor - 1e-9 and not in_bands(dia) and bars_fit(model, dia)
                and carries_all(dia)):
            msgs = []
            rho = n * bar_area(dia) / A
            if opts.code_checks and rho > opts.rho_max + 1e-12:
                msgs.append("UYARI: Max oran aşıldı")
            if dia > start:
                # Satır çapının neden yetmediği ayrı yazılır: 7.12 bandı taşıma yetersizliği değildir.
                if in_bands(start):
                    why = ("bir yük durumunda yalnız çekmeyle dengelenebiliyor ama tam çekme alt sınırını "
                           "(TS500 7.12) sağlamıyor")
                elif not bars_fit(model, start):
                    why = "yerleşime sığmıyor"
                elif n * bar_area(start) < floor - 1e-9:
                    why = f"en az donatı sınırını ({floor:.0f} mm²) sağlamıyor"
                else:
                    why = "bütün yük durumlarını karşılamıyor"
                msgs.append(f"Not: Φ{start} {why}; proje için Φ{dia} gerekir.")
            msgs += code_deviations(opts, dia, rho)
            if opts.code_checks:
                msgs += bar_layout_warnings(model)     # proje donatısının yanında da görünür
            return ProjectSelection(dia, n, n * bar_area(dia), rho, msgs)
    return none("UYARI: Yerleşime sığan ve bütün yükleri birlikte taşıyan çap yok (bu yerleşimde bir yük için "
                "gereken çap öteki yükü karşılamıyor ya da sığmıyor); donatı planını değiştirin.")


def min_moment(Nd: float, h: float) -> float:
    """TS500 en küçük dışmerkezlik momenti [kNm]; Nd [kN], h [mm]."""
    return max(Nd, 0.0) * (15.0 + 0.03 * h) / 1000.0


def moment_candidates(M: float, M_min: float) -> List[float]:
    """Bir moment bileşeni için en küçük dışmerkezlik uygulanmış aday değerler [kNm].

    |M| >= M_min ise M; küçükse M'nin işaretiyle M_min. M = 0 ise yön tanımsızdır:
    iki yön de döndürülür ve elverişsiz olanı hesapta seçilir (asimetrik kesit ya da
    donatıda iki yönün gerektirdiği donatı farklıdır). Büyütülen bileşende girilen M de
    sonda aday kalır: asimetrik kesitte moment büyüdükçe öteki eksendeki taşıma gücü
    artabilir, yalnız büyütülmüş yükü taşıyan çap girilen yükü taşımayabilir.
    Eşitlikte önce denenen kazandığı için simetrik kesitte büyütülen değer belirleyici kalır.
    """
    if abs(M) >= M_min:
        return [M]
    if abs(M) > ZERO_MOMENT:
        return [math.copysign(M_min, M), M]
    return [M_min, -M_min, M]


def _least_favourable(trials):
    """(çözüm, Mx, My) denemelerinden çözülemeyen ilkini, yoksa en çok donatı isteyeni seçer.
    Eşitlikte (simetrik kesit) önce denenen, yani + yön kalır."""
    for t in trials:
        if t[0].status == "cozum_yok":
            return t
    best = trials[0]
    for t in trials[1:]:
        if t[0].Ast > best[0].Ast * (1.0 + 1e-6) + 1e-6:
            best = t
    return best


def _theory_disc_warning(model: ColumnModel, As_calc: float) -> List[str]:
    """Beton düşümünde teorik alanın eşdeğer çubuk daireleri sığmıyorsa uyarı (nihai alanla çağrılır)."""
    if not (model.deduct_displaced_concrete and math.isfinite(As_calc) and As_calc > 0):
        return []
    equal = 2.0 * math.sqrt(As_calc / (model.n_bars * math.pi))   # alanı Ast/n olan dairenin çapı
    if disc_fits(model, equal):
        return []
    return [f"UYARI: Teorik alanda çubuk daireleri (eşdeğer Φ{equal:.1f}) çakışıyor ya da betondan taşıyor; "
            f"beton düşümü modeli bu alanda geçerli değil."]


def candidate_diameters(opts: DesignOptions) -> list:
    """Çap listesinden en küçük / en büyük sınırların içinde kalanlar (küçükten büyüğe)."""
    return [d for d in sorted(opts.diameters)
            if d >= opts.min_diameter and (opts.max_diameter is None or d <= opts.max_diameter)]


def select_bars(n: int, As_req: float, opts: DesignOptions):
    for d in candidate_diameters(opts):
        if n * bar_area(d) >= As_req - 1e-9:
            return d
    return None


def design_column(model: ColumnModel, Nd: float, Mxd: float, Myd: float,
                  options: Optional[DesignOptions] = None, solver: Optional[ColumnSolver] = None) -> DesignResult:
    opts = options or DesignOptions()
    check_options(opts)
    check_bar_plan(model)            # kapasite hesabından önce
    if solver is not None and solver.model is not model:
        raise ValueError("Verilen çözücü başka bir modele ait; çözücü aynı model nesnesiyle kurulmalı")
    solver = solver or ColumnSolver(model)
    sec, con = model.section, model.concrete
    msgs: List[str] = []
    if not all(math.isfinite(v) for v in (Nd, Mxd, Myd)):
        raise ValueError("Nd, Mxd, Myd sonlu sayılar olmalı")
    load_in, key, okey = (float(Nd), float(Mxd), float(Myd)), model.state_key(), options_key(opts)

    xs, ys = [Mxd], [Myd]
    if opts.code_checks and opts.min_eccentricity and Nd > 0:
        xs = moment_candidates(Mxd, min_moment(Nd, sec.height))
        ys = moment_candidates(Myd, min_moment(Nd, sec.width))
    combos = [(mx, my) for mx in xs for my in ys]
    trials = [(solver.solve(Nd, mx, my), mx, my) for mx, my in combos]
    sol, Mx, My = _least_favourable(trials)

    def min_moment_notes(mx, my) -> List[str]:
        # Küçük momentler sıfıra yuvarlanmaz, işaret korunur.
        out = []
        for name, given, used, cands in (("Mxd", Mxd, mx, xs), ("Myd", Myd, my, ys)):
            if cands == [given]:
                continue
            if used == given:          # girilen değer büyütülenden elverişsiz (asimetrik kesit)
                out.append(f"Not: {name} = {given:g} kN.m girildiği gibi belirleyici (Min moment "
                           f"{moment_text(abs(cands[0]))} kN.m adayı da sınandı)")
            else:
                note = ", iki yönün elverişsizi" if len(cands) > 2 else ""
                out.append(f"Uyarı: {name} = {moment_text(used)} kN.m (Min moment{note})")
        return out

    msgs += min_moment_notes(Mx, My)          # başta durur; belirleyici aday değişirse yenilenir
    n_notes = len(msgs)

    if opts.code_checks:
        Ac = sec.area
        if exceeds_limit(Nd * 1e3, opts.axial_limit_fck * con.fck * Ac):
            msgs.append(f"UYARI: Nd > {opts.axial_limit_fck:.2f} fck Ac (DY2007 eksenel kuvvet sınırı)")
        if exceeds_limit(Nd * 1e3, opts.axial_limit_fcd * con.fcd * Ac):
            msgs.append(f"UYARI: Nd > {opts.axial_limit_fcd:.2f} fcd Ac (TS500 eksenel kuvvet sınırı)")
    if Nd < 0:
        msgs.append("Not: Eksenel kuvvet çekme (dokümandaki program bu durumu çözmez).")

    n = model.n_bars
    A = sec.area
    nan = float("nan")
    # %1'in altındaki ρmin yalnız gerekli alanın 1,3 katı sağlanırsa geçerli.
    # Bulunan kök en küçük olmayabilir; ondan hesaplanan alt sınır güvenli taraftadır.
    def floors(s: Solution, mx: float, my: float):
        """(alt sınır, not, kaynak, tam çekme bandı): §7.4.1 oranı (1,3 kat indirimi teorik alana bağlı) ve
        tam çekmede 7.12. Kesitin tamamının çekmede olabilmesi donatı alanına bağlıdır: alan
        `tension_only_area`'dan küçükse yük yalnız çekmeyle dengelenemez, beton basıncı gerekir ve 7.12
        uygulanmaz. Bu yüzden 7.12, teorik alan o sınırı geçiyorsa alt sınırdır; geçmiyorsa [sınır, 7.12)
        bandındaki çaplar elenir (yalnız çekmeyle dengelenebilir ama 7.12'yi sağlamaz)."""
        theory = s.Ast if s.status != "cozum_yok" else nan
        fl, note, src = area_floor(opts, A, theory)
        band = None
        if opts.code_checks:
            t_area, t_src = tension_floor(model, Nd, mx, my)
            if t_area > fl:
                lo = tension_only_area(model, Nd, mx, my)
                if math.isfinite(theory) and theory >= lo * (1 - 1e-9):
                    # 7.12 belirleyicidir: 7.4.1'in %1 / 1,3 × As notu çelişki yaratmasın.
                    fl, src, note = t_area, t_src, ""
                elif lo < t_area:
                    band = (lo, t_area, t_src)
        return fl, note, src, band

    floor, floor_note, floor_src, band = floors(sol, Mx, My)

    def in_band(c) -> bool:
        return band is not None and band[0] * (1 - 1e-9) <= n * bar_area(c) < band[1] - 1e-9
    if floor_note:
        msgs.append(floor_note)

    # Çap seçimi çözücünün köküne bağlı değildir: en az donatıyı sağlayan izinli çaplar küçükten
    # büyüğe, bütün moment adaylarında taşıma denetimiyle sınanır; taşıyan ilki seçilir. Taşıma
    # alanla monoton olmayabileceği için ikiye bölme kullanılmaz.
    def carries_all(diameter) -> bool:
        return all(solver.carries(Nd, mx, my, n * bar_area(diameter)) for mx, my in combos)

    allowed = [c for c in candidate_diameters(opts) if n * bar_area(c) >= floor - 1e-9]
    banned = [c for c in allowed if in_band(c)]
    allowed = [c for c in allowed if c not in banned]
    # Gövdesi komşu çubuğa giren ya da betondan taşan çap yerleştirilemez (düşüm açıkken düşüm modeli de
    # geçerli olmaz): bu çaplar sınanmaz.
    unfit = [c for c in allowed if not bars_fit(model, c)]
    allowed = [c for c in allowed if c not in unfit]
    carrying = next((c for c in allowed if carries_all(c)), None)
    if carrying is None and opts.max_diameter is not None:
        # Tanı: üst çap sınırı olmasaydı hangi çap yeterdi (ör. Φ20 sınırında Φ22 gerekiyorsa).
        beyond = [c for c in sorted(opts.diameters) if c > opts.max_diameter and c >= opts.min_diameter
                  and n * bar_area(c) >= floor - 1e-9
                  and bars_fit(model, c) and not in_band(c)]          # 7.12 bandı burada da elenir
        bigger = next((c for c in beyond if carries_all(c)), None)
        if bigger is not None:
            msgs.append(f"Not: Çap sınırı (en çok Φ{opts.max_diameter}) içinde yükü karşılayan çap yok; sınır "
                        f"olmasaydı {n}Φ{bigger} yeterdi.")
    if carrying is None and unfit:
        span = f"Φ{unfit[0]}{'–Φ' + str(unfit[-1]) if len(unfit) > 1 else ''}"
        msgs.append(f"Not: {span} çubukları yerleşime sığmadığı (gövdeler birbirine giriyor ya da betondan "
                    f"taşıyor) için sınanmadı.")

    def no_standard_diameter() -> bool:
        if candidate_diameters(opts):
            return False
        upper = "" if opts.max_diameter is None else f", en büyük Φ{opts.max_diameter}"
        msgs.append(f"UYARI: Çap sınırları içinde standart çap yok (en küçük Φ{opts.min_diameter}{upper}).")
        return True

    if sol.status == "cozum_yok":
        if carrying is None:
            if not no_standard_diameter():
                msgs.append("Çözüm bulunamadı: kesit, donatı planı veya kuvvetleri kontrol ediniz.")
            msgs += model_notes(model, opts)              # çözüm yok: uzama notu yok
            return DesignResult(sol, Nd, Mx, My, nan, nan, n, None, nan, nan, msgs, combos, load_in, key, okey, floor, floor_src,
                                band[:2] if band else None)
        # Sürekli alan çözümü yok ama bir standart çapın taşıdığı doğrulandı: ikisi ayrı bildirilir.
        msgs.append(f"Not: Teorik donatı alanı bulunamadı; Φ{carrying} yükü taşıma denetimiyle karşılıyor.")
        As_calc, As_req, d = nan, nan, carrying
    else:
        As_calc = max(sol.Ast, 0.0)
        As_req = As_calc
        if opts.code_checks and As_calc < floor:
            As_req = floor
            msgs.append(f"Min donatı: {floor_src}")
        d_area = select_bars(n, As_req, opts)           # yalnız alana göre seçilecek çap
        if carrying is None:
            if no_standard_diameter():
                pass
            elif d_area is None:
                why = (f"en az donatı sınırı {As_req:.0f} mm² ({floor_src})" if As_req > As_calc + 1e-9
                       else f"hesaplanan alan {As_req:.0f} mm²")
                msgs.append(f"Gerekli alan çok büyük: {why}; {n} çubuk için alanı yeten izinli çap yok "
                            f"(en büyük aday Φ{candidate_diameters(opts)[-1]}).")
            elif unfit:
                fit = f"sığan çaplar en çok Φ{allowed[-1]}" if allowed else "izinli çapların hiçbiri sığmıyor"
                msgs.append(f"UYARI: Yerleşime sığan ve yükü taşıyan çap yok ({fit}); donatı planını değiştirin "
                            f"(aralığı ya da paspayını açın, kesiti büyütün).")
            else:
                # Neden yalnız doğrulanabiliyorsa yazılır: gerekli alan yükü taşıyor, büyükleri taşımıyor.
                shrinking = all(solver.carries(Nd, mx, my, As_req) for mx, my in combos)
                why = (" (bu yerleşimde donatı arttıkça taşıma gücü azalıyor; çubukları karşı yüzlere de dağıtın)"
                       if shrinking else "")
                msgs.append(f"UYARI: Alanı yeterli çapların hiçbiri bu yükü karşılamıyor{why}; donatı planını "
                            f"değiştirin.")
            msgs += _theory_disc_warning(model, As_calc)
            msgs += strain_notes(sol) + model_notes(model, opts)     # çap yoksa da
            return DesignResult(sol, Nd, Mx, My, As_calc, As_req, n, None, nan, nan, msgs, combos, load_in, key, okey,
                                floor, floor_src, band[:2] if band else None)
        if n * bar_area(carrying) < As_req - 1e-6:
            # Seçilen çap hesaplanan alandan küçük ama taşıyor: çözücünün kökü en küçük değilmiş.
            # Alanı çapınkini aşan her moment adayı küçültülür, belirleyici aday yeniden seçilir:
            # yalnız belirleyicinin küçülen kökü öteki adayın gerektirdiğinin altına inebilir.
            # Eşik bloğa girişinkiyle aynıdır (mutlak 1e-6): belirleyici aday mutlaka küçültülür.
            upper = n * bar_area(carrying)
            shrunk, changed = [], False
            for t in trials:
                if t[0].status == "ok" and t[0].Ast > upper + 1e-6:
                    t, changed = (solver.smallest_solution(Nd, t[1], t[2], upper), t[1], t[2]), True
                shrunk.append(t)
            smaller = None
            if changed and all(t[0] is not None for t in shrunk):     # en az bir aday küçültüldü
                smaller, mx_new, my_new = _least_favourable(shrunk)
            if smaller is not None and smaller.status != "cozum_yok":
                Mx, My = mx_new, my_new
                msgs[:n_notes] = min_moment_notes(Mx, My)
                sol, As_calc = smaller, max(smaller.Ast, 0.0)
                # Alt sınır yeni kökten yeniden kurulur.
                old_note, old_floor = floor_note, floor
                floor, floor_note, floor_src, band = floors(sol, Mx, My)
                # Yeni bant elenen çaplar listesini de yeniler.
                banned = [c for c in candidate_diameters(opts) if n * bar_area(c) >= floor - 1e-9 and in_band(c)]
                msgs = [m for m in msgs if m != old_note and not m.startswith("Min donatı: ")]
                if floor_note:
                    msgs.append(floor_note)
                As_req = max(As_calc, floor)
                if opts.code_checks and As_calc < floor:
                    msgs.append(f"Min donatı: {floor_src}")
                msgs.append("Not: Çözücünün ilk bulduğu dengeden küçük bir alan da yükü karşılıyor; "
                            "en küçüğü kullanıldı.")
                # Küçülen alt sınırla daha küçük bir çap yetebilir; büyüyen sınır (tam çekme) daha büyüğünü
                # isteyebilir. Aday, alanı yeni gerekli alanı karşılayan, sığan ve taşıyan en küçük çaptır.
                # Eski sınırın altında kalıp sınanmamış çaplar yeni sınırla yeniden sınanır.
                def eligible(c):
                    return n * bar_area(c) >= As_req - 1e-9 and bars_fit(model, c) and not in_band(c)
                lower = [c for c in candidate_diameters(opts) if c < carrying and eligible(c)
                         and n * bar_area(c) < old_floor - 1e-9]
                better = next((c for c in lower if carries_all(c)), None)
                if better is None and (n * bar_area(carrying) < As_req - 1e-6 or in_band(carrying)):
                    better = next((c for c in candidate_diameters(opts) if c > carrying and eligible(c)
                                   and carries_all(c)), None)
                    if better is None:
                        msgs.append(f"UYARI: Φ{carrying} en az donatı sınırını ({As_req:.0f} mm²) sağlamıyor ve "
                                    f"sağlayan çaplardan hiçbiri yükü karşılamıyor.")
                carrying = better or carrying
            else:
                # En küçük alan bulunamadı: dengeli teorik alan bilinmiyor.
                # Seçilen çapın alanı yalnız doğrulanmış üst sınırdır; `sol` bulunan büyük köke aittir.
                As_calc = As_req = nan
                msgs.append(f"Not: Teorik alan bulunamadı: bulunan denge alanından ({sol.Ast:.0f} mm²) küçük "
                            f"bir alan da yükü karşılıyor, daha küçük denge kökü bulunamadı. Gerekli alan en çok "
                            f"{max(upper, floor):.0f} mm² (Φ{carrying}, taşıma denetimiyle doğrulandı).")
        elif d_area is not None and carrying > d_area and not in_band(d_area):
            msgs.append(f"Not: Φ{d_area} alanca yeterli olsa da yükü karşılamadığı için Φ{carrying} seçildi.")
        d = carrying
        if band is not None:
            skipped = [c for c in banned if c < d]
            if skipped:
                span = f"Φ{skipped[0]}{'–Φ' + str(skipped[-1]) if len(skipped) > 1 else ''}"
                msgs.append(f"Not: {span}: yük bu alanla yalnız çekmeyle de dengelenebiliyor (≥ {band[0]:.0f} mm²; "
                            f"kesitin tamamı çekmede olabilir) ama TS500 7.12 sınırını ({band[1]:.0f} mm²) "
                            f"sağlamıyor; elendi. Düzlem kesit uyumu aranmadı (ihtiyatlı).")
            if n * bar_area(d) >= band[0] * (1 - 1e-9) and not (As_req >= band[1] - 1e-9):
                # Seçilen donatıyla kesitin tamamı çekmede olabilir: 7.12 bu satırın alt sınırıdır.
                floor, floor_src = band[1], band[2]
                msgs = [m for m in msgs if not m.startswith("Min donatı: ") and m != floor_note]
                msgs.append(f"Min donatı: {floor_src}")
                As_req = floor
    if opts.code_checks and Nd < 0 and not floor_src.startswith("tam çekme"):
        lo = tension_only_area(model, Nd, Mx, My)
        if math.isfinite(lo) and n * bar_area(d) < lo * (1 - 1e-9):
            # Gerekçe yazılır: 7.12 sessizce düşmüş gibi görünmesin.
            msgs.append(f"Not: Kesitin tamamı çekmede değil: bu yük yalnız çubuk çekmeleriyle ancak ≥ {lo:.0f} mm² "
                        f"donatıyla dengelenebilir ({n}Φ{d}: {n * bar_area(d):.0f} mm²); beton basıncı gerekir, "
                        f"TS500 7.12 uygulanmadı.")
    msgs += _theory_disc_warning(model, As_calc)
    msgs += placement_warnings(model, d)
    msgs += strain_notes(sol) + model_notes(model, opts)
    As_prov = n * bar_area(d)
    rho = As_prov / A
    if opts.code_checks and rho > opts.rho_max + 1e-12:
        msgs.append("UYARI: Max oran aşıldı")
    msgs += code_deviations(opts, d, rho)
    return DesignResult(sol, Nd, Mx, My, As_calc, As_req, n, d, As_prov, rho, msgs, combos, load_in, key, okey, floor,
                        floor_src, band[:2] if band else None)
