"""Eğik eğilme + eksenel kuvvet altında kolon boyuna donatı çözücüsü.

Dokümandaki (1.11)-(1.19) bağıntılarını çözer:

    0.85 fcd Acc            + (Ast/ns) Σ σsi            = Nd
    0.85 fcd Acc (yg - yc)  + (Ast/ns) Σ σsi (yg - yi)  = Mxd
    0.85 fcd Acc (xc - xg)  + (Ast/ns) Σ σsi (xi - xg)  = Myd

İşaret kuralı (programın "İşaret kuralı" çizimi, sağ el kuralı):
    Nd > 0 basınç; Mxd > 0 alt (-y) lifleri, Myd > 0 sağ (+x) lifleri bastırır.
    (Dokümandaki Şekil 3'te Myd ok yönü -y alınmıştır; Myd_şekil3 = -Myd.)

Tarafsız eksen dokümandaki gibi a, c eksen kesişimleriyle değil, basınç
yönü açısı θ ve tarafsız eksen derinliği c ile tanımlanır. Böylece tek
eksenli eğilmede a veya c'nin sonsuza gittiği tekillik oluşmaz. Bilinmeyenler
(θ, ln c, Ast) Newton-Raphson ile çözülür; başlangıç değeri kaba bir ızgara
taramasından alınır. Yakınsama olmazsa iç içe kök bulma (taşıma gücü yüzeyi
üzerinde Ast'ye göre) yedek yöntem olarak çalışır.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Optional, Tuple

import numpy as np

from .geometry import Section, area_centroid, clip_halfplane, coincident_bars
from .materials import Concrete, Steel

KN = 1e3      # N
KNM = 1e6     # Nmm

# Hesap modelinin kimliği: sonuçları değiştiren bir model değişikliğinde artırılır; proje dosyasına
# ve rapora yazılır (aynı dosyanın eski programda başka sonuç vermesi izlenebilsin).
#   2: basamaklı beton düşümü (çubuk merkezi bloğa girince tam alan), 2026-11-30'a kadar
#   3: kesitli beton düşümü (çubuk dairesinin blok içindeki parçası, kendi ağırlık merkeziyle)
CALC_MODEL = 3
CALC_MODEL_NAME = ("TS500 eşdeğer dikdörtgen blok, elasto-plastik çelik; beton düşümü kesitli (çubuk dairesinin "
                   "basınç bloğu içindeki parçası, kendi ağırlık merkezinde)")


@dataclass
class ColumnModel:
    section: Section
    bars: np.ndarray
    concrete: Concrete
    steel: Steel
    deduct_displaced_concrete: bool = False  # doküman: False

    def __post_init__(self):
        self.bars = np.asarray(self.bars, dtype=float)
        if self.bars.size == 0:
            raise ValueError("En az bir donatı çubuğu gerekir")
        if self.bars.ndim != 2 or self.bars.shape[1] != 2:
            raise ValueError("Donatılar (x, y) çiftlerinden oluşan bir liste olmalı")
        if not np.isfinite(self.bars).all():
            raise ValueError("Donatı koordinatları sonlu sayılar olmalı")

    @property
    def n_bars(self) -> int:
        return len(self.bars)

    def state_key(self) -> tuple:
        """Çözüme giren bütün verinin karşılaştırılabilir anlık kopyası."""
        sec, bars = self.section, np.asarray(self.bars, dtype=float)
        return (sec.points.tobytes(), sec.area, sec.xg, sec.yg, bars.shape, bars.tobytes(),
                self.concrete, self.steel, bool(self.deduct_displaced_concrete))


@dataclass
class Solution:
    status: str                 # "ok" | "beton_yeterli" | "cozum_yok"
    Ast: float                  # gerekli toplam donatı alanı [mm²]
    rho: float                  # Ast / Ac
    Nd: float                   # kullanılan tasarım kuvvetleri [kN, kNm]
    Mxd: float
    Myd: float
    method: str = ""
    converged: bool = False
    iterations: int = 0
    residual: float = float("nan")
    theta: float = float("nan")         # basınç yönü (rad), u = (cos θ, sin θ)
    c: float = float("nan")             # tarafsız eksen (TE) derinliği [mm]
    t: float = float("nan")             # iTE - T uzaklığı = k1 c [mm]
    Acc: float = float("nan")           # beton basınç alanı [mm²]
    xc: float = float("nan")            # basınç alanı ağırlık merkezi [mm]
    yc: float = float("nan")
    T: Tuple[float, float] = (float("nan"), float("nan"))   # en çok kısalan lif
    compression_polygon: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))
    eps: np.ndarray = field(default_factory=lambda: np.zeros(0))     # çubuk birim şekil değ. (+ basınç)
    sigma: np.ndarray = field(default_factory=lambda: np.zeros(0))   # çubuk gerilmesi [MPa]
    yielded: np.ndarray = field(default_factory=lambda: np.zeros(0, bool))
    ite_a: float = float("nan")         # iTE'nin doküman çerçevesindeki eksen kesişimleri [mm]
    ite_c: float = float("nan")
    ite_origin: Tuple[float, float] = (float("nan"), float("nan"))   # doküman çerçevesinin kökeni (köşe)
    ite_line: Tuple[float, float, float] = (float("nan"),) * 3       # global iTE: ux·x + uy·y = k [mm]
    message: str = ""

    def uniform_state(self) -> str:
        """c = ∞ (eşit birim şekil değiştirme) durumunun adı."""
        if self.Nd < 0:
            return "kesitin tamamı eşit uzamada (eksenel çekme)"
        if self.status == "beton_yeterli":
            return "tam basınç kapasitesi (kesitin tamamı basınçta)"
        return "kesitin tamamı eşit kısalmada (eksenel basınç)"

    def method_text(self) -> str:
        """Yöntem satırı; kapasite durumunda talep dengesi artığı gösterilmez."""
        if self.status == "beton_yeterli":
            return f"{self.method} · kapasite durumu (talep dengesi değil)"
        return f"{self.method} · {self.iterations} iter. · artık {self.residual:.0e}"

    def summary(self) -> str:
        s = (f"Ast = {self.Ast:.1f} mm²  (ρ = {self.rho:.4f})  [{self.status}, {self.method}, "
             f"iter={self.iterations}, artık={self.residual:.1e}]")
        if self.message:
            s += f"\n  {self.message}"
        return s


def find_root(f: Callable[[float], float], a: float, b: float, fa: Optional[float] = None,
              fb: Optional[float] = None, xtol: float = 1e-12, ftol: float = 0.0,
              maxiter: int = 200) -> float:
    """Köşeli aralıkta kök: Illinois (regula falsi) + gerekirse ikiye bölme."""
    fa = f(a) if fa is None else fa
    fb = f(b) if fb is None else fb
    if fa == 0:
        return a
    if fb == 0:
        return b
    if fa * fb > 0:
        raise ValueError("Kök aralıkta değil")
    side = 0
    width = abs(b - a)
    x = a
    for _ in range(maxiter):
        x = (a * fb - b * fa) / (fb - fa)
        if not (min(a, b) < x < max(a, b)):
            x = 0.5 * (a + b)
        fx = f(x)
        if fx == 0 or abs(fx) <= ftol:
            return x
        if fx * fb > 0:
            b, fb = x, fx
            if side == -1:
                fa *= 0.5
            side = -1
        else:
            a, fa = x, fx
            if side == +1:
                fb *= 0.5
            side = +1
        if abs(b - a) < xtol:
            break
        if abs(b - a) > 0.5 * width:   # yavaş daralma -> ikiye böl
            m = 0.5 * (a + b)
            fm = f(m)
            if fm == 0:
                return m
            if fm * fb > 0:
                b, fb = m, fm
            else:
                a, fa = m, fm
            side = 0
        width = abs(b - a)
    return x


class ColumnSolver:
    """Bir kolon modeli için gerekli Ast'yi hesaplar."""

    N_THETA = 48
    N_DEPTH = 36
    NESTED_TOL = 1e-4      # yedek yöntemde kabul edilen boyutsuz denge artığı (Newton ile inceltilemezse)
    EXACT_TOL = 1e-6       # doğrulamanın aradığı artık; yedek sonuç bunu aşarsa iletide hassasiyeti yazılır
    CARRY_TOL = 1e-7       # taşıma denetiminde moment toleransı (0.85fcd·Ac·D ile orantılı)
    AXIAL_TOL = 1e-9       # eksenel uç durum toleransı (0.85fcd·Ac ile orantılı)
    UNIFORM_MATCH_TOL = 1e-10   # analitik uç durum için boyutsuz üç kuvvet artığı
    ROOT_STEP = 1e-5       # bulunan kökten bu oranda küçük alan da taşıyorsa daha küçük kök aranır; bundan
                           # daha yakın iki kök ayırt edilemez (teorik Ast toleransı: göreli 1e-5)
    ROOT_GRID = 33         # en küçük taşıyan alan için tarama noktası

    def __init__(self, model: ColumnModel, tol: float = 1e-10, max_iter: int = 100):
        self.model = model
        self._state = model.state_key()      # önbelleğe alınan değerlerin ait olduğu model hali
        sec, con, st = model.section, model.concrete, model.steel
        self.G = np.array([sec.xg, sec.yg])
        self.V = sec.points - self.G
        self.B = model.bars - self.G
        self.A = sec.area
        self.sc = con.sigma_c
        self.k1 = con.k1
        self.ecu = con.eps_cu
        self.Es = st.Es
        self.fyd = st.fyd
        self.deduct = model.deduct_displaced_concrete
        if self.deduct:
            # Kesitli düşüm, çubuk dairesinin betondan düşülmesidir: merkezi betonda olmayan çubukla
            # hesap başlamaz.
            out = [i + 1 for i, (x, y) in enumerate(model.bars) if not sec.contains(x, y)]
            if out:
                raise ValueError(f"Beton düşümü açık: {len(out)} donatının merkezi betonun dışında ya da "
                                 f"boşlukta (no: {', '.join(map(str, out[:8]))}); düşüm hesaplanamaz")
        self.D = max(sec.width, sec.height)
        self.scale = np.array([self.sc * self.A, self.sc * self.A * self.D, self.sc * self.A * self.D])
        self._kinks = self._hull_normals()
        self.tol = tol
        self.max_iter = max_iter
        self.n_eval = 0

    def discs_fit(self, Ast: float) -> bool:
        """Beton düşümünün geometrik varsayımı Ast için sağlanıyor mu: alanı Ast/n olan daireler
        birbirinden ayrık ve beton sınırını aşmıyor (merkezlerin betonda olduğu kurulurken denetlenir).

        Sözleşme: `solve`, `carries` ve `internal_forces` düşüm açıkken bu varsayımı denetlemez;
        verilen Ast'nin daireleri çakışsa da formülleri uygular (eksenel kuvvetin derinlikle artması
        ve sonucun fiziksel anlamı o zaman güvence altında değildir). Çap seçimi (`design_column`,
        `common_selection`) sağlamayan çapları aday saymaz, teorik alan sağlamıyorsa uyarır."""
        self._check_current()
        r = math.sqrt(max(Ast, 0.0) / (len(self.B) * math.pi))
        sec = self.model.section
        if coincident_bars(self.model.bars, 2.0 * r - 1e-6):
            return False
        return all(sec.boundary_distance(x, y) >= r - 1e-6 for x, y in self.model.bars)

    KINK_EDGE = 0.05       # örtü kenarı en az bu kadar (× D) uzunsa normal yönü sınır eğrisinde örneklenir
    KINK_MAX = 32          # en çok bu kadar normal yönü (en uzun kenarlarınki)

    def _hull_normals(self) -> np.ndarray:
        """Kesitin dışbükey örtüsünün uzun kenarlarının dış normal açıları ([0, 2π)).

        En çok kısalan lif T, basınç yönü bir örtü kenarına dik olunca bir köşeden ötekine geçer;
        sınır eğrisi M(θ) orada sivri döner ve komşu kiriş hızlarından yapılan kestirim yanılabilir
. Bu yönler örneklenir. Eğriyi yaklaşıklayan
        kısa kenarlar (120 kenarlı daire) alınmaz: oradaki dönüş küçüktür."""
        pts = sorted(set(map(tuple, np.round(self.V, 9))))
        if len(pts) < 3:
            return np.zeros(0)

        def chain(seq):
            out = []
            for p in seq:
                while len(out) >= 2 and ((out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                                         - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) <= 0:
                    out.pop()
                out.append(p)
            return out

        hull = chain(pts)[:-1] + chain(pts[::-1])[:-1]          # saat yönünün tersine
        edges = []
        for (x1, y1), (x2, y2) in zip(hull, hull[1:] + hull[:1]):
            length = math.hypot(x2 - x1, y2 - y1)
            if length >= self.KINK_EDGE * self.D:
                edges.append((length, math.atan2(-(x2 - x1), y2 - y1) % (2 * math.pi)))   # dış normal
        edges.sort(reverse=True)
        return np.array(sorted(t for _, t in edges[:self.KINK_MAX]))

    def _check_current(self) -> None:
        if self.model.state_key() != self._state:
            raise ValueError("Model, çözücü kurulduktan sonra değişti; yeni bir ColumnSolver oluşturun")

    # ------------------------------------------------------------------ durum
    def _geometry(self, theta: float, c: float):
        u = np.array([math.cos(theta), math.sin(theta)])
        dv = self.V @ u
        dmax = float(dv.max())
        d0 = dmax - self.k1 * c        # iTE'nin konumu (u yönündeki izdüşüm)
        if d0 <= dv.min():
            poly = self.V
            Acc, cx, cy = self.A, 0.0, 0.0
        else:
            poly = clip_halfplane(self.V, u, d0)
            Acc, cx, cy = area_centroid(poly) if len(poly) >= 3 else (0.0, 0.0, 0.0)
        db = self.B @ u
        eps = self.ecu * (1.0 - (dmax - db) / c)          # (1.15)
        sig = np.clip(self.Es * eps, -self.fyd, self.fyd)  # (1.16)
        return u, dv, dmax, d0, poly, Acc, cx, cy, eps, sig

    def _inside_parts(self, s: np.ndarray, Ast: float) -> Tuple[np.ndarray, np.ndarray]:
        """Beton düşümünde her çubuk kesitinin basınç bloğu içinde kalan parçası: (alan oranı f,
        parçanın çubuk merkezine göre basınç yönündeki birinci alan momenti q [mm³]).

        Çubuk, alanı Ast/n olan r yarıçaplı bir dairedir; s = çubuk merkezinin blok sınırına
        işaretli uzaklığı (blok tarafı +). Blokta kalan parça w = (p − merkez)·u ∈ [−s, r]
        bölgesidir: f = 1/2 + (asin t + t√(1 − t²))/π, t = s/r; q = ∫ w dA = (2/3)(r² − s²)^(3/2)
        (|s| < r; tamamen içeride ya da dışarıda 0). Oran s ile sürekli değişir: N(c) sıçramaz.
        """
        r = math.sqrt(max(Ast, 0.0) / (len(s) * math.pi))
        if r <= 1e-9:
            return (s >= 0).astype(float), np.zeros(len(s))    # nokta çubuk (Ast → 0 sınırı)
        t = np.clip(s / r, -1.0, 1.0)
        root = np.sqrt(1.0 - t * t)
        return 0.5 + (np.arcsin(t) + t * root) / math.pi, (2.0 / 3.0) * r ** 3 * root ** 3

    def forces(self, theta: float, c: float, Ast: float = 0.0) -> Tuple[np.ndarray, np.ndarray]:
        """(beton kuvvetleri, birim Ast başına çelik kuvvetleri): [N, Mx, My]. Beton düşümünde
        düşülen betonun çubuk merkezindeki kuvveti çelik terimine, parçanın merkezden kaçıklığının
        momenti beton terimine katılır; ikisi de çubuk kesitine (Ast'ye) bağlıdır."""
        self._check_current()
        return self._forces(theta, c, Ast)

    def internal_forces(self, theta: float, c: float, Ast: float) -> np.ndarray:
        self._check_current()
        return self._internal(theta, c, Ast)

    def _forces(self, theta: float, c: float, Ast: float = 0.0) -> Tuple[np.ndarray, np.ndarray]:
        """forces'ın denetimsiz hali: çözücünün iterasyonları içinde kullanılır."""
        self.n_eval += 1
        u, _, _, d0, _, Acc, cx, cy, _, sig = self._geometry(theta, c)
        Cc = self.sc * Acc
        conc = np.array([Cc, -Cc * cy, Cc * cx])
        if self.deduct:
            # Yeri donatıca doldurulan beton: çubuk kesitinin blok içindeki parçası. Alanı çubuk
            # merkezindeki net gerilmeye katılır (−sc·f); parçanın ağırlık merkezi merkezden
            # q/alan kadar basınç yönünde olduğundan kalan moment (−sc·Σq·u) betona eklenir.
            f, q = self._inside_parts(self.B @ u - d0, Ast)
            sig = sig - self.sc * f
            Q = self.sc * float(q.sum())
            conc = conc + np.array([0.0, Q * u[1], -Q * u[0]])
        steel = np.array([sig.mean(), -(sig * self.B[:, 1]).mean(), (sig * self.B[:, 0]).mean()])
        return conc, steel

    def _internal(self, theta: float, c: float, Ast: float) -> np.ndarray:
        conc, steel = self._forces(theta, c, Ast)
        return conc + Ast * steel

    # ------------------------------------------------------------------ çözüm
    def solve(self, Nd: float, Mxd: float, Myd: float) -> Solution:
        """Nd [kN], Mxd, Myd [kNm] için gerekli Ast."""
        self._check_current()
        self.n_eval = 0
        target = np.array([Nd * KN, Mxd * KNM, Myd * KNM], dtype=float)
        if not np.isfinite(target).all():
            raise ValueError("Nd, Mxd, Myd sonlu sayılar olmalı")
        Mmag = math.hypot(target[1], target[2])
        no_moment = Mmag <= 1e-9 * self.scale[1]
        concrete_limit = self.sc * self.A
        if no_moment:
            # Düzgün birim kısalma (c -> ∞) moment dengesini yalnızca donatı ağırlık
            # merkezi G ile çakışıyorsa sağlar; ya da beton tek başına yetiyorsa (Ast = 0,
            # beton bileşkesi G'de). Aksi halde eşit gerilmeli çubuklar G'ye göre moment
            # üretir ve genel çözüm gerekir.
            bar_offset = float(np.hypot(*self.B.mean(axis=0)))
            if bar_offset <= 1e-9 * self.D or 0.0 <= target[0] <= concrete_limit:
                return self._uniform_solution(Nd, Mxd, Myd)

        # Eksenel kuvvetin belirlediği alt sınırda kesit tamamen basınçta ya da çelik tam çekmededir.
        # Donatı ağırlık merkezi G'den farklıysa bu durum moment de üretir. Üç bileşen birden
        # dengedeyse daha küçük Ast, Nd'yi bile taşıyamaz. Özellikle düzgün kısalmada çelik
        # elastik kalıyorsa bu kökün derinliği sonsuzdur ve sonlu derinlikte arama alanı büyütebilir.
        if target[0] < 0.0 or target[0] > concrete_limit:
            limit = self._uniform_solution(Nd, Mxd, Myd, eccentric=not no_moment)
            if (limit.status == "ok" and limit.residual <= self.UNIFORM_MATCH_TOL
                    and (not self.deduct or self.discs_fit(limit.Ast))):
                return limit

        # Gerekli donatı en küçük alandır: beton tek başına yetiyorsa, pozitif Ast ile de
        # denge kurulabilse bile (simetrik olmayan donatı) donatı gerekmez.
        enough = None if no_moment else self._concrete_only(target, Mmag)
        if enough is not None:
            return self._build(target, *enough, 0.0, "beton_yeterli", "taşıma gücü", True, 0, None,
                               "Beton kesit tek başına yeterli; teorik olarak donatı gerekmez. Gösterilen "
                               "durum talep doğrultusundaki taşıma gücü durumudur, talep dengesi değildir.")
        # Negatif Ast'li "ayna" çözümler (negatif çelik basınç tarafında çalışır)
        # fiziksel değildir; yalnız Ast >= 0 olan yakınsamış çözüm kabul edilir.
        # Farklı başlangıçlardan bulunan fiziksel kökler toplanır, en küçük Ast'li olan alınır:
        # aynı yük için birden çok dengeli alan olabilir (simetrik olmayan donatı).
        roots = []
        for x0 in self._initial_guesses(target):
            x, good, it = self._newton(x0, target)
            if good and x[2] >= -1e-12 and math.isfinite(x[1]):
                roots.append((float(x[2]), x, it))
        ok = bool(roots)
        if ok:
            _, x, it = min(roots, key=lambda r: r[0])
        method = "newton-raphson"
        if not ok:
            # Newton başlangıçları kökü kaçırmış olabilir: yükü taşıyan bir alan bulunursa en küçük
            # taşıyan alan ve onun sınır durumundan dengeli çözüm aranır (bilinen çözümden başlayan yol).
            # Taşıma denetimi talebin doğrultusuna dayanmadığından M = 0'da da geçerlidir.
            found = self._from_carrying_area(target)
            if found is not None:
                theta, c, Ast, it = found
                return self._build(target, theta, c, Ast, "ok", "taşıma sınırından denge", True, it, None, "")
        if not ok and no_moment:
            # İç içe kök yedeği talep momentinin doğrultusuna dayanır; M = 0'da tanımsız.
            return Solution("cozum_yok", float("nan"), float("nan"), Nd, Mxd, Myd, method="newton-raphson",
                            message="Çözüm bulunamadı (M = 0, simetrik olmayan donatı).")
        if not ok:
            res = self._solve_nested(target, Mmag)
            if res is None:
                return Solution("cozum_yok", float("nan"), float("nan"), Nd, Mxd, Myd,
                                method="iç içe kök", message="Çözüm bulunamadı.")
            theta, c, Ast, status = res
            method = "iç içe kök (yedek)"
            it = 0
            if status == "ok" and 0.0 < c < math.inf:
                # Yedek kök Newton ile inceltilir: doğrulamanın aradığı 1e-6 artığa iner.
                x, good, n_it = self._newton(np.array([theta, math.log(c / self.D), Ast / self.A]), target)
                if good and x[2] >= -1e-12 and math.isfinite(x[1]):
                    theta, c, Ast, it = x[0], self.D * math.exp(x[1]), max(x[2], 0.0) * self.A, n_it
                    method = "iç içe kök (yedek) + newton"
            msg = "Beton kesit tek başına yeterli; teorik olarak donatı gerekmez." if status == "beton_yeterli" else ""
            sol = self._build(target, theta, c, Ast, status, method, True, it, None, msg)
            if status == "ok" and not sol.residual <= self.NESTED_TOL:
                # Yedek yöntemin dengeyi sağlamayan sonucu çözüm sayılmaz.
                return Solution("cozum_yok", float("nan"), float("nan"), Nd, Mxd, Myd, method=method,
                                residual=sol.residual, message="Çözüm bulunamadı: yedek yöntem dengeyi sağlayamadı.")
            if status == "ok" and sol.residual > self.EXACT_TOL:
                sol.message = (f"Yedek yöntem hassasiyeti: boyutsuz denge artığı {sol.residual:.1e} "
                               f"(kabul sınırı {self.NESTED_TOL:g}; Newton kökleri {self.EXACT_TOL:g} altındadır).")
            return sol
        theta, c, Ast = x[0], self.D * math.exp(x[1]), max(x[2], 0.0) * self.A   # [-1e-12, 0) -> 0
        smaller = self._smallest_carrying(target, Ast)
        if smaller is not None:
            theta, c, Ast, it = smaller
            method = "newton-raphson (en küçük kök)"
        return self._build(target, theta, c, Ast, "ok", method, True, it, None, "")

    def _smallest_carrying(self, target: np.ndarray, Ast: float):
        """Newton'un bulduğu kökten küçük bir alan da yükü taşıyorsa (θ, c, Ast, iter) en küçük
        dengeli çözüm; yoksa None.

        Simetrik olmayan donatıda aynı yük için birden çok dengeli Ast olabilir (alan arttıkça
        taşıma momenti azalabilir). Gerekli donatı bunların en küçüğüdür: [0, Ast] taranır,
        taşımaya başlanan alan ikiye bölmeyle bulunur ve o sınır durumundan Newton ile
        tam denge kurulur.
        """
        load = (target[0] / KN, target[1] / KNM, target[2] / KNM)
        if Ast <= 1e-9 * self.A or not self.carries(*load, Ast * (1.0 - self.ROOT_STEP)):
            return None
        return self._search_smallest(target, Ast * (1.0 - self.ROOT_STEP), Ast)

    def _from_carrying_area(self, target: np.ndarray):
        """Taşıyan bir alan (ρ %0.5'ten ikiye katlanarak, en çok %100) bulunursa en küçük taşıyan
        alanın dengeli çözümü; yoksa None."""
        load = (target[0] / KN, target[1] / KNM, target[2] / KNM)
        area = 0.005 * self.A
        while area <= self.A:
            if self.carries(*load, area):
                return self._search_smallest(target, area, math.inf)
            area *= 2.0
        return None

    def smallest_solution(self, Nd: float, Mxd: float, Myd: float, upper: float) -> Optional[Solution]:
        """[0, upper] aralığında yükü taşıyan en küçük alan için dengeli çözüm (bulunamazsa None).
        Çap seçimi, çözücünün kökünden küçük bir alanın da taşıdığını gördüğünde kullanır."""
        self._check_current()
        target = np.array([Nd * KN, Mxd * KNM, Myd * KNM], dtype=float)
        found = self._search_smallest(target, upper, math.inf)
        if found is None or found[2] > upper * (1.0 + 1e-6):
            return None                       # bulunan kök, taşıdığı bilinen alandan büyük olamaz
        theta, c, Ast, it = found
        return self._build(target, theta, c, Ast, "ok", "newton-raphson (en küçük kök)", True, it, None, "")

    def _search_smallest(self, target: np.ndarray, upper: float, previous: float):
        load = (target[0] / KN, target[1] / KNM, target[2] / KNM)
        grid = np.linspace(0.0, upper, self.ROOT_GRID)
        Ast = previous
        lo = hi = None
        for a, b in zip(grid[:-1], grid[1:]):
            if self.carries(*load, b):
                lo, hi = a, b
                break
        if hi is None:
            return None
        while hi - lo > 1e-9 * self.A:
            mid = 0.5 * (lo + hi)
            if self.carries(*load, mid):
                hi = mid
            else:
                lo = mid
        samples = self._moment_ring(hi, target[0], 24)
        if samples is None or len(samples) < 3:
            return None
        centre = np.array([m for _, m, _ in samples[:-1]]).mean(axis=0)
        span = target[1:] - centre
        if not math.hypot(*span) > 0:
            return None
        # Newton başlangıcı: ışının sınırı kestiği yer ve talebe ulaşan sınır noktası (ince ya da
        # doğru parçasına inmiş bölgede ışın kesişimi belirsizdir; ulaşan nokta talebin yanındadır).
        d = span / math.hypot(*span)
        tol = self.CARRY_TOL * self.scale[1]
        starts = []
        hit = self._ray_boundary(hi, target[0], samples, centre, d)
        if hit is not None:
            starts.append((hit[1], hit[2]))
        near = self._reaches(hi, target[0], samples, target[1:] - tol * d, d, tol)
        if near is not None:
            starts.append((near[0], near[2]))
        best = None
        for theta, c in starts:
            x, ok, it = self._newton(np.array([theta, math.log(c / self.D), hi / self.A]), target)
            if ok and 0 <= x[2] * self.A < Ast * (1.0 - 1e-6) and (best is None or x[2] * self.A < best[2]):
                best = (float(x[0]), self.D * math.exp(x[1]), float(x[2] * self.A), it)
        return best

    # ---------------------------------------------------- Newton-Raphson (θ, ln c, ρ)
    def _residual(self, x: np.ndarray, target: np.ndarray):
        conc, steel = self._forces(x[0], self.D * math.exp(x[1]), x[2] * self.A)
        f = (conc + x[2] * self.A * steel - target) / self.scale
        return f, steel

    def _initial_guesses(self, target: np.ndarray, k: int = 6):
        thetas = np.linspace(0, 2 * math.pi, self.N_THETA, endpoint=False)
        zs = np.linspace(math.log(0.01), math.log(100.0), self.N_DEPTH)
        cand = []
        for th in thetas:
            for z in zs:
                conc, steel = self._forces(th, self.D * math.exp(z))
                r0 = (conc - target) / self.scale
                s = self.A * steel / self.scale
                ss = float(s @ s)
                rho = -float(r0 @ s) / ss if ss > 1e-30 else 0.0
                rho = max(rho, 0.0)
                err = float(np.linalg.norm(r0 + rho * s))
                cand.append((err, th, z, rho))
        cand.sort(key=lambda t: t[0])
        return [np.array([th, z, rho]) for _, th, z, rho in cand[:k]]

    def _newton(self, x: np.ndarray, target: np.ndarray):
        f, steel = self._residual(x, target)
        nf = float(np.linalg.norm(f))
        h = 1e-7
        for it in range(1, self.max_iter + 1):
            if nf < self.tol:
                return x, True, it - 1
            J = np.empty((3, 3))
            for k in (0, 1):
                xp, xm = x.copy(), x.copy()
                xp[k] += h
                xm[k] -= h
                J[:, k] = (self._residual(xp, target)[0] - self._residual(xm, target)[0]) / (2 * h)
            if self.deduct:                                   # düşülen kesit Ast'ye bağlı: sayısal türev
                hr = max(1e-7, 1e-6 * abs(x[2]))
                xp, xm = x.copy(), x.copy()
                xp[2] += hr
                xm[2] -= hr
                J[:, 2] = (self._residual(xp, target)[0] - self._residual(xm, target)[0]) / (2 * hr)
            else:
                J[:, 2] = self.A * steel / self.scale
            try:
                dx = np.linalg.solve(J, -f)
            except np.linalg.LinAlgError:
                dx = np.linalg.lstsq(J, -f, rcond=None)[0]
            lim = max(abs(dx[0]) / 0.5, abs(dx[1]) / 2.0, 1.0)   # adım sınırı
            dx /= lim
            alpha = 1.0
            while alpha > 1e-6:
                xn = x + alpha * dx
                fn, sn = self._residual(xn, target)
                nfn = float(np.linalg.norm(fn))
                if nfn < (1.0 - 1e-4 * alpha) * nf:
                    break
                alpha *= 0.5
            else:
                return x, nf < 1e3 * self.tol, it
            x, f, steel, nf = xn, fn, sn, nfn
            x[0] = math.remainder(x[0], 2 * math.pi)
        return x, nf < self.tol, self.max_iter

    # ---------------------------------------------------- yedek: iç içe kök bulma
    def _depth_for_axial(self, theta: float, Ast: float, Nd: float, guess: Optional[float] = None) -> Optional[float]:
        """Verilen θ ve Ast için N(c) = Nd olan c.

        N, c ile monoton artar. Beton düşümünde de öyledir: çubuğun bloktaki kesiti sürekli
        değişir (`_inside_parts`), düşülen alanın artış hızı blok sınırındaki beton
        genişliğini aşmaz (çubuklar beton içinde ve birbirinden ayrıkken).
        """
        def g(z):
            return self._internal(theta, self.D * math.exp(z), Ast)[0] - Nd
        if guess is not None and guess > 0:
            # Komşu yöndeki derinlik iyi bir başlangıç: dar aralık kökü kapsıyorsa orada aranır.
            zg = math.log(guess / self.D)
            a, b = zg - 0.7, zg + 0.7
            ga, gb = g(a), g(b)
            if ga <= 0 <= gb:
                return self.D * math.exp(find_root(g, a, b, ga, gb, xtol=1e-12, ftol=1e-10 * self.scale[0]))
        # Geniş aralık: c → 0 tam çekmeye (beton yok), c → ∞ düzgün kısalmaya yaklaşır.
        lo, hi = math.log(1e-12), math.log(1e12)
        glo, ghi = g(lo), g(hi)
        if glo > 0 or ghi < 0:
            return None
        z = find_root(g, lo, hi, glo, ghi, xtol=1e-12, ftol=1e-10 * self.scale[0])
        return self.D * math.exp(z)

    def _capacity(self, Ast: float, target: np.ndarray, n_theta: int = 72, origin=(0.0, 0.0)):
        """Nd sabitken `origin` momentinden talep momentine giden doğrultuda, moment
        bölgesinin sınırına uzaklık: (uzaklık, θ, c). Sınır bulunamazsa (-∞, None, None)."""
        Nd = target[0]
        o = np.asarray(origin, dtype=float)
        d = (target[1:] - o) / math.hypot(*(target[1:] - o))

        def moment(theta):
            c = self._depth_for_axial(theta, Ast, Nd)
            if c is None:
                return None, None
            return self._internal(theta, c, Ast)[1:] - o, c

        thetas = np.linspace(0, 2 * math.pi, n_theta + 1)
        vals = [moment(t) for t in thetas[:-1]]
        vals.append(vals[0])                         # 2π: aynı nokta
        best = (-math.inf, None, None)
        for i in range(n_theta):
            (m1, _), (m2, _) = vals[i], vals[i + 1]
            if m1 is None or m2 is None:
                continue
            x1 = m1[0] * d[1] - m1[1] * d[0]
            x2 = m2[0] * d[1] - m2[1] * d[0]
            # Işın (+d) aralıkta kesilebilir: uçlardan yalnız biri ışın tarafında olsa da.
            if x1 * x2 > 0 or ((m1 @ d) <= 0 and (m2 @ d) <= 0):
                continue

            def cross(th):
                m, _ = moment(th)
                if m is None:                        # aralık içinde derinlik bulunamadı: aralık atlanır
                    raise LookupError
                return m[0] * d[1] - m[1] * d[0]

            try:
                th = find_root(cross, thetas[i], thetas[i + 1], x1, x2, xtol=1e-13)
            except LookupError:
                continue
            m, c = moment(th)
            if m is not None and m @ d > 0 and m @ d > best[0]:
                best = (float(m @ d), th, c)
        return best

    def carries(self, Nd: float, Mxd: float, Myd: float, Ast: float) -> bool:
        """Ast toplam donatı alanlı kesit (Nd [kN], Mxd, Myd [kNm]) yükünü taşıyor mu?

        Nd sabitken çözümdeki şekil değiştirme durumlarının çizdiği moment bölgesi talebi
        içeriyorsa True. Bölge M = 0'ı içermeyebilir, dışbükey ya da yıldızsı olmayabilir; içerme
        sınır eğrisinin talep çevresindeki sarım sayısıyla bulunur (`_winds`). Beton düşümü açıkken
        çubuk dairelerinin geçerliliği denetlenmez; bkz. `discs_fit`.
        """
        self._check_current()
        if not all(math.isfinite(v) for v in (Nd, Mxd, Myd, Ast)) or Ast < 0:
            raise ValueError("Nd, Mxd, Myd sonlu, donatı alanı sonlu ve negatif olmayan sayılar olmalı")
        target = np.array([Nd * KN, Mxd * KNM, Myd * KNM], dtype=float)
        if not np.isfinite(target).all():           # birim dönüşümünde taşma (ör. 1e308 kNm)
            raise ValueError("Nd, Mxd, Myd birim dönüşümünden sonra sonlu kalmalı")
        tol = self.CARRY_TOL * self.scale[1]
        # Eksenel sınırlarda moment bölgesi tek noktaya iner (düzgün kısalma ya da tam çekme).
        band = self.AXIAL_TOL * self.scale[0]
        limits = self._axial_limits(Ast)
        for limit, moment in limits:
            if abs(target[0] - limit) <= band:
                return bool(math.hypot(*(target[1:] - moment)) <= tol)
        (lo_N, _), (hi_N, _) = sorted(limits, key=lambda t: t[0])
        if target[0] < lo_N - band or target[0] > hi_N + band:
            return False
        if Ast == 0 and math.hypot(target[1], target[2]) <= tol and 0.0 <= target[0] <= self.sc * self.A:
            return True                       # donatısız kesit: G'de düzgün basınç (N = 0 dahil)
        samples = self._moment_ring(Ast, target[0], 24)
        if samples is None:
            return False                                       # eksenel kuvvet taşınamıyor
        # Bölge dışbükey ya da bir iç noktaya göre yıldızsı olmayabilir: kaba çokgen ya da ışın kesişimi yerine eğrinin talep çevresindeki sarım sayısı kullanılır.
        return self._winds(Ast, target[0], samples, target[1:], tol)

    def _axial_limits(self, Ast: float):
        """[(N, (Mx, My))] tam çekme ve düzgün kısalma uç durumları (G'ye göre momentle)."""
        offset = np.array([-self.B[:, 1].mean(), self.B[:, 0].mean()])   # donatı ağırlık merkezinin momenti
        sig_c = min(self.fyd, self.Es * self.ecu) - (self.sc if self.deduct else 0.0)
        return [(-Ast * self.fyd, -Ast * self.fyd * offset),
                (self.sc * self.A + Ast * sig_c, Ast * sig_c * offset)]

    def uniform_forces(self, Ast: float, *, tension: bool) -> np.ndarray:
        """Tam çekme veya düzgün kısalmada [N, Mx, My] (N, Nmm, Nmm)."""
        self._check_current()
        if not math.isfinite(Ast) or Ast < 0.0:
            raise ValueError("Donatı alanı sonlu ve negatif olmayan bir sayı olmalı")
        N, M = self._axial_limits(Ast)[0 if tension else 1]
        return np.array([N, *M])

    def _moment_point(self, theta: float, Ast: float, N: float, guess: Optional[float] = None):
        """(θ, (Mx, My), c): basınç yönü θ ve eksenel kuvvet N için sınır noktası; yoksa None.
        guess: komşu yöndeki derinlik (kök aramasını kısaltır)."""
        c = self._depth_for_axial(theta, Ast, N, guess)
        return None if c is None else (theta, self._internal(theta, c, Ast)[1:], c)

    def _moment_ring(self, Ast: float, N: float, n_theta: int = 24) -> Optional[list]:
        """Kapalı sınır eğrisinin örnekleri: n_theta eşit aralıklı basınç yönü ve dışbükey örtünün
        uzun kenarlarının normalleri (`_hull_normals`), artan θ ile. Son örnek ilkinin aynısıdır (θ = 2π):
        aynı fiziksel nokta iki kez hesaplanınca yuvarlama farkı eğride bir aralık açar ve oradan
        geçen ışın sınırı kaçırır."""
        grid = np.linspace(0, 2 * math.pi, n_theta + 1)[:-1]
        step = 2 * math.pi / n_theta
        extra = [k for k in self._kinks
                 if min(k % step, step - k % step) > 1e-9 and 1e-9 < k < 2 * math.pi - 1e-9]
        thetas = np.sort(np.concatenate([grid, extra]))
        out, last = [], None
        for t in thetas:
            p = self._moment_point(float(t), Ast, N, last)
            if p is None:
                return None
            out.append(p)
            last = p[2]
        out.append((2 * math.pi, out[0][1], out[0][2]))
        return out

    def _ray_boundary(self, Ast: float, N: float, samples: list, origin: np.ndarray, d: np.ndarray):
        """`origin`den d yönündeki ışının sınırı kestiği yer: (uzaklık, θ, c) ya da None.

        Uzun ve ince kesitlerde moment noktası θ ile çok hızlı döner; bu yüzden aralıklar,
        ışına göre açı değişimi küçülene ve kesişen aralığın kirişi kısalana kadar bölünür.
        Kirişi kısalmayan (sıçrayan) aralık sınırın düz parçasıdır.
        """
        def angle(m):
            v = m - origin
            return math.atan2(d[0] * v[1] - d[1] * v[0], float(d @ v))

        short = 1e-6 * float(np.ptp(np.array([m for _, m, _ in samples]), axis=0).max())
        best = None
        stack = list(zip(samples[:-1], samples[1:]))
        while stack:
            a, b = stack.pop()
            fa = angle(a[1])
            turn = math.remainder(angle(b[1]) - fa, 2 * math.pi)
            crosses = abs(fa) < 0.75 * math.pi and fa * (fa + turn) <= 0
            divisible = b[0] - a[0] > 1e-9
            chord = math.hypot(*(b[1] - a[1]))
            if divisible and (abs(turn) > math.pi / 4 or (crosses and chord > short)):
                mid = self._moment_point(0.5 * (a[0] + b[0]), Ast, N, a[2])
                if mid is not None:
                    stack += [(a, mid), (mid, b)]
                    continue
            if not crosses:
                continue
            va, edge = a[1] - origin, b[1] - a[1]
            denom = d[0] * edge[1] - d[1] * edge[0]
            if abs(denom) > 1e-9 * chord and chord > 0:      # ışın ile kirişin kesişimi
                reach = (va[0] * edge[1] - va[1] * edge[0]) / denom
            else:                                           # kiriş ışın boyunca uzanıyor
                reach = max(float(d @ va), float(d @ (b[1] - origin)))
            if reach > 0 and (best is None or reach > best[0]):
                best = (float(reach), a[0], a[2])
        return best

    def _reaches(self, Ast: float, N: float, samples: list, start: np.ndarray, d: np.ndarray, eps: float):
        """Moment bölgesinin sınırı `start` + t·d (t ≥ 0) yarı doğrusuna ulaşıyorsa ulaşan sınır
        noktası (θ, M, c), yoksa None (ret öncesi doğrulama; en küçük alanda Newton başlangıcı).

        Sınır eğrisi M(θ) örnekler arasında kirişten çok uzaklaşabilir: uçları ışının aynı yanında
        kalırken ışını iki kez kesebilir, en çok basınç gören köşe değişirken
        ya da bir çubuk akarken keskin dönüp kendi üzerine katlanabilir. Bu yüzden kirişe değil eğrinin hızına bakılır:
        aralıkta |dM/dθ| ≤ L ise eğrinin her noktası uçlardan birine L·Δθ/2'den yakındır. L, aralığın
        ve iki komşusunun kiriş hızlarının en büyüğünün iki katıdır; bölünen aralığın çocuklarında
        üst aralığın ve iki yarının kiriş hızlarının en büyüğünün iki katı (üst aralığın L'si taşınmaz:
        M(θ) sıçrayan bir aralığın hızı her bölmede ikiye katlanır, komşulara yayılmamalı). Ucu yarı doğruya L·Δθ/2'den yakın
        aralık bölünür; kirişi yarı doğruyu kesen, kısalmış ya da bölünemeyen aralık ulaşma sayılır.
        Talep sınırın δ dışındaysa bölme L·Δθ/2 < δ olana kadar sürer (logaritmik derinlik).
        Yarı doğruya eps'ten (moment toleransı) yakın bir sınır noktası da ulaşmadır: tek sıra donatıda
        bölge bir doğru parçasına inebilir, noktaları ışın üzerinde kalır ve yan işaretleri gürültüdür.
        """
        def side(m):
            v = m - start
            return d[0] * v[1] - d[1] * v[0]

        def to_ray(m):                                      # noktanın yarı doğruya uzaklığı
            v = m - start
            return abs(side(m)) if float(d @ v) >= 0 else math.hypot(*v)

        def speed(a, b):
            return math.hypot(*(b[1] - a[1])) / max(b[0] - a[0], 1e-300)

        short = 1e-6 * float(np.ptp(np.array([m for _, m, _ in samples]), axis=0).max())
        pairs = list(zip(samples[:-1], samples[1:]))
        v = [speed(a, b) for a, b in pairs]
        n = len(v)
        stack = [(a, b, 2.0 * max(v[i - 1], v[i], v[(i + 1) % n])) for i, (a, b) in enumerate(pairs)]
        while stack:
            a, b, L = stack.pop()
            ga, gb = side(a[1]), side(b[1])
            edge = b[1] - a[1]
            chord = math.hypot(*edge)
            for p in (a, b):
                if to_ray(p[1]) <= eps:
                    return p
            hits = ga * gb < 0 and float(d @ (a[1] + ga / (ga - gb) * edge - start)) >= 0
            span = 0.5 * L * (b[0] - a[0])                   # eğrinin uçlardan en çok uzaklaşması
            near = span > short and min(to_ray(a[1]), to_ray(b[1])) <= span
            if (near or (hits and chord > short)) and b[0] - a[0] > 1e-9:
                mid = self._moment_point(0.5 * (a[0] + b[0]), Ast, N, a[2])
                if mid is not None:
                    L = 2.0 * max(speed(a, mid), speed(mid, b), speed(a, b))
                    stack += [(a, mid, L), (mid, b, L)]
                    continue
            if hits:
                return min((a, b), key=lambda p: to_ray(p[1]))
        return None

    def _winds(self, Ast: float, N: float, samples: list, P: np.ndarray, eps: float) -> bool:
        """Kapalı sınır eğrisi M(θ), θ ∈ [0, 2π], P'yi çevreliyor (sarım sayısı ≠ 0) ya da P'ye
        eps'ten (moment toleransı) yakın geçiyorsa True.

        Sabit N'de kabul edilebilir şekil değiştirme durumları (en çok kısalan lif ≤ εcu) eğrilik
        düzleminde yıldızsı bir disktir; sınırı εcu durumlarıdır ve M(θ)'ye gider. Diskin görüntüsü
        sürekli olduğundan sarım sayısı sıfır olmayan her nokta bir durumun momentidir (derece
        kuramı): ölçüt güvenli taraftadır ve bölgenin dışbükey ya da yıldızsı olmasını gerektirmez.

        Aralıkta |dM/dθ| ≤ L ise eğri odakları uçlar, büyük ekseni L·Δθ olan elipsin içindedir
        (|M − Ma| + |M − Mb| ≤ L·Δθ). Elips dışbükeydir: P onun dışındaysa aralığın P'den görünen açı
        değişimi kirişinkine eşittir. Eğri P'ye eps'ten yakın geçebiliyorsa (P, büyük ekseni L·Δθ + 2·eps
        olan elipsteyse) aralık L·Δθ ≤ eps/4 olana dek bölünür; uç noktası P'ye eps'ten yakınsa kabul (eğri
        P'ye 7/8·eps'ten yakın geçiyorsa böyledir), değilse P asıl elipsin dışındadır ve açı katkısı kesindir. L, `_reaches`'teki gibi komşu kiriş hızlarından kestirilir.
        Bölünemeyen (sıçrayan) aralıkta kiriş sınırın düz parçası sayılır.
        """
        def speed(a, b):
            return math.hypot(*(b[1] - a[1])) / max(b[0] - a[0], 1e-300)

        for p in samples:
            if math.hypot(*(p[1] - P)) <= eps:
                return True
        pairs = list(zip(samples[:-1], samples[1:]))
        v = [speed(a, b) for a, b in pairs]
        n = len(v)
        stack = [(a, b, 2.0 * max(v[i - 1], v[i], v[(i + 1) % n])) for i, (a, b) in enumerate(pairs)]
        total = 0.0
        while stack:
            a, b, L = stack.pop()
            va, vb = a[1] - P, b[1] - P
            ra, rb = math.hypot(*va), math.hypot(*vb)
            if min(ra, rb) <= eps:
                return True
            width = L * (b[0] - a[0])
            # Eğri P'ye eps'ten yakın geçiyorsa ra + rb ≤ L·Δθ + 2·eps.
            # width ≤ eps/4 olunca bölme durur: eğri P'ye δ ≤ 7/8·eps yakın geçiyorsa bir uç P'ye
            # width/2 + δ ≤ eps yakındır (kabul); değilse ra, rb > eps > width, P elipsin dışındadır ve
            # açı katkısı kesindir.
            if ra + rb <= width + 2.0 * eps and width > 0.25 * eps:
                if b[0] - a[0] > 1e-9:
                    mid = self._moment_point(0.5 * (a[0] + b[0]), Ast, N, a[2])
                    if mid is not None:
                        L = 2.0 * max(speed(a, mid), speed(mid, b), speed(a, b))
                        stack += [(a, mid, L), (mid, b, L)]
                        continue
                edge = b[1] - a[1]                     # bölünemiyor: sınırın düz parçası
                t = min(max(-float(va @ edge) / max(float(edge @ edge), 1e-300), 0.0), 1.0)
                if math.hypot(*(va + t * edge)) <= eps:
                    return True
            total += math.atan2(va[0] * vb[1] - va[1] * vb[0], float(va @ vb))
        return abs(total) > math.pi

    def _concrete_only(self, target: np.ndarray, Mmag: float):
        """Beton tek başına yetiyorsa talep doğrultusundaki kapasite durumu (θ, c), yoksa None."""
        N = target[0]
        reach = float(np.hypot(*self.V.T).max())              # bileşke kesitin dışına çıkamaz
        if not 0.0 <= N <= self.sc * self.A or Mmag > N * reach:
            return None
        # Kesin üst sınır (tek hesap): u = (My, -Mx) yönünde basınç bloğu, talep doğrultusundaki
        # en büyük beton momentini verir (0 <= σ <= 0.85fcd olan bütün dağılımlar içinde).
        point = self._moment_point(math.atan2(-target[1], target[2]), 0.0, N)
        if point is not None and float(point[1] @ target[1:]) / Mmag < Mmag - self.CARRY_TOL * self.scale[1]:
            return None
        if not self.carries(N / KN, target[1] / KNM, target[2] / KNM, 0.0):
            return None
        # Karar taşıma denetimindir; aşağıdaki yalnız gösterilecek durumu bulur. Işın kesişimi
        # bulunamasa bile (sayısal) beton yeterlidir: talep doğrultusunda en çok momenti veren
        # yarı düzlem bloğu gösterilir.
        origin = np.zeros(2)                                  # donatısız bölge M = 0'ı içerir
        ring = self._moment_ring(0.0, N)
        hit = None if ring is None else self._ray_boundary(0.0, N, ring, origin, target[1:] / Mmag)
        if hit is not None:
            return hit[1], hit[2]
        return None if point is None else (point[0], point[2])

    def _solve_nested(self, target: np.ndarray, Mmag: float):
        def f(Ast):
            return self._capacity(Ast, target)[0] - Mmag

        f0 = f(0.0)
        if f0 >= 0:
            _, th, c = self._capacity(0.0, target)
            return th, c, 0.0, "beton_yeterli"
        lo, hi = 0.0, 0.005 * self.A
        fhi = f(hi)
        while fhi < 0 and hi < 100 * self.A:
            lo, f0 = hi, fhi
            hi *= 2.0
            fhi = f(hi)
        if fhi < 0:
            return None
        f0 = -1.0 if not math.isfinite(f0) else f0
        Ast = find_root(f, lo, hi, f0, fhi, xtol=1e-7 * self.A)
        _, th, c = self._capacity(Ast, target)
        if th is None:
            return None
        return th, c, Ast, "ok"

    # ---------------------------------------------------- eksenel sınırda düzgün şekil değiştirme
    def _uniform_solution(self, Nd: float, Mxd: float, Myd: float, *, eccentric: bool = False) -> Solution:
        """Nd için mekanik alt sınırdaki düzgün şekil değiştirme ve talebe göre denge artığı."""
        N = Nd * KN
        target = np.array([N, Mxd * KNM, Myd * KNM])
        n = len(self.B)
        if N >= 0:
            sig_s = min(self.fyd, self.Es * self.ecu)
            excess = N - self.sc * self.A               # betonun taşıyamadığı kuvvet
            net = sig_s - (self.sc if self.deduct else 0.0)
            if excess <= 0:
                Ast = 0.0
            elif net > 0:
                Ast = excess / net
            else:
                return Solution("cozum_yok", float("nan"), float("nan"), Nd, Mxd, Myd, method="eksenel",
                                message="Çözüm bulunamadı: beton yetersiz ve basınçtaki donatının net gerilmesi "
                                        "pozitif değil.")
            eps = np.full(n, self.ecu)
            sig = np.full(n, sig_s)
            Cc = self.sc * self.A
        else:
            Ast = -N / self.fyd
            eps = np.full(n, -np.inf)
            sig = np.full(n, -self.fyd)
        f = self.uniform_forces(Ast, tension=N < 0.0)
        residual = float(np.linalg.norm((f - target) / self.scale))
        if Ast > 0:
            status = "ok"
            msg = ("Düzgün şekil değiştirmede donatı bileşkesinin ağırlık merkezine göre momenti de dengede. "
                   "Bulunan alan eksenel denge alt sınırıdır." if eccentric else
                   "Yalnız eksenel kuvvet: kesitin tamamı eşit birim şekil değiştirmede.")
        else:
            status = "beton_yeterli"
            msg = (f"Beton kesit tek başına yeterli; teorik olarak donatı gerekmez. Gösterilen durum tam basınç "
                   f"kapasitesidir (0.85fcd·Ac = {Cc / KN:.0f} kN ≥ Nd), talep dengesi değildir.")
        method = "düzgün şekil değiştirme" if eccentric else "eksenel"
        return Solution(status, Ast, Ast / self.A, Nd, Mxd, Myd, method=method, converged=True,
                        residual=residual, c=math.inf, t=math.inf,
                        Acc=self.A if N >= 0 else 0.0, xc=self.G[0], yc=self.G[1],
                        compression_polygon=self.model.section.points.copy() if N >= 0 else np.zeros((0, 2)),
                        eps=eps, sigma=sig, yielded=np.abs(eps) >= self.fyd / self.Es, message=msg)

    # ---------------------------------------------------- sonuç
    def _build(self, target, theta, c, Ast, status, method, converged, it, residual, msg) -> Solution:
        u, dv, dmax, d0, poly, Acc, cx, cy, eps, sig = self._geometry(theta, c)
        sig = np.clip(self.Es * eps, -self.fyd, self.fyd)      # raporlanan: çeliğin kendi gerilmesi
        if residual is None:
            r = (self._internal(theta, c, Ast) - target) / self.scale
            residual = float(np.linalg.norm(r))
        T = self.V[int(np.argmax(dv))] + self.G
        xmin, ymin, xmax, ymax = self.model.section.bbox
        ite_a = ite_c = math.inf
        # iTE: u·(p - G) = d0. Doküman çerçevesi: kesit, momentlerin işaretine göre aynalanıp basınç
        # köşesi orijine gelecek biçimde birinci bölgeye taşınır. Mxd > 0 alt (−y),
        # Myd > 0 sağ (+x) lifleri bastırır; sıfır moment bileşeninde yön bulunan basınç normalinden alınır.
        # Asimetrik donatıda normal moment yönünden ayrılabilir; o zaman a ya da c negatif çıkabilir
        # (kaynağın a, c > 0 varsayımı dışında) ve global doğru (ite_line) esas alınır.
        zero = 1e-9 * self.scale[1]
        right = target[2] > 0 if abs(target[2]) > zero else u[0] >= 0
        down = target[1] > 0 if abs(target[1]) > zero else u[1] < 0
        x_edge = xmax if right else xmin
        y_edge = ymin if down else ymax
        if abs(u[0]) > 1e-12:
            x = self.G[0] + (d0 - u[1] * (y_edge - self.G[1])) / u[0]
            ite_a = (x - x_edge) * (-1.0 if right else 1.0)
        if abs(u[1]) > 1e-12:
            y = self.G[1] + (d0 - u[0] * (x_edge - self.G[0])) / u[1]
            ite_c = (y - y_edge) * (1.0 if down else -1.0)
        line = (float(u[0]), float(u[1]), float(d0 + u @ self.G))
        return Solution(
            status=status, Ast=float(Ast), rho=float(Ast / self.A),
            Nd=target[0] / KN, Mxd=target[1] / KNM, Myd=target[2] / KNM,
            method=method, converged=converged, iterations=it, residual=residual,
            theta=float(theta), c=float(c), t=float(self.k1 * c), Acc=float(Acc),
            xc=float(cx + self.G[0]), yc=float(cy + self.G[1]), T=(float(T[0]), float(T[1])),
            compression_polygon=(poly + self.G) if len(poly) else np.zeros((0, 2)),
            eps=eps, sigma=sig, yielded=np.abs(eps) >= self.fyd / self.Es - 1e-15,
            ite_a=float(ite_a), ite_c=float(ite_c), ite_origin=(float(x_edge), float(y_edge)), ite_line=line,
            message=msg)


def solve_column(model: ColumnModel, Nd: float, Mxd: float, Myd: float, **kw) -> Solution:
    """Kısayol: Nd [kN], Mxd, Myd [kNm] için gerekli Ast."""
    return ColumnSolver(model, **kw).solve(Nd, Mxd, Myd)
