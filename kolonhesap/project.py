"""Proje veri modeli (Qt'den bağımsız).

Kesit doğrudan geometriyle tutulur: dış çevre + boşluklar + donatı
koordinatları. Arayüzde çizilen, şablondan üretilen ya da dokümandaki
koordinatlarla girilen kesitlerin hepsi bu biçimdedir.
"""
from __future__ import annotations

import contextlib
import copy
import json
import math
import os
import stat
import tempfile
from dataclasses import asdict, dataclass, field
from typing import List, Optional, Tuple

from . import geometry as g
from . import rebar as r
from . import templates as tpl
from .design import DesignOptions, DesignResult, ProjectSelection, common_selection, design_column
from .materials import CONCRETE_CLASSES, STEEL_CLASSES, Concrete, Steel
from .solver import CALC_MODEL, ColumnModel, ColumnSolver

FILE_VERSION = 3          # 3: hesap modeli kimliği (calc_model) eklendi
APP_VERSION = "1.0"   # rapora ve sayfanın altına yazılır: sonucu üreten program sürümü; 1.0: 2026-12-14

# Sürüm 2 ve sonrası dosyalarda bulunması gereken alanlar: eksikse örnek ya da boş değerle
# tamamlanmaz, dosya açılmaz. Boş liste geçerlidir, eksik anahtar değildir.
REQUIRED_KEYS = ("outer", "holes", "bars", "loads")
# Hesabı etkileyen ayarlar: eksikse varsayılan alınır ve açılışta adıyla bildirilir.
SETTING_KEYS = ("eps_cu", "fcd_override", "fyd_override", "code_checks", "min_eccentricity", "rho_min",
                "rho_max", "min_diameter", "max_diameter", "deduct_displaced_concrete")

# Dosyadan okunabilen sayısal alanların kabul aralığı. Arayüzdeki giriş kutuları aynı
# sınırları kullanır; aralık dışındaki değer sessizce kırpılmak yerine reddedilir.
FIELD_RANGES = {
    "cover": (0.0, 1000.0), "spacing": (1.0, 5000.0), "fck": (1.0, 200.0), "fyk": (1.0, 2000.0),
    "eps_cu": (0.001, 0.01), "fcd_override": (0.1, 200.0), "fyd_override": (1.0, 2000.0),
    "rho_min": (0.0, 0.10), "rho_max": (0.0, 0.20),
}


def _default_geometry():
    """Açılış projesinin kesiti (dış çevre, boşluklar, donatılar)."""
    return [], [], []


def _default_loads():
    """Açılış projesinin yük satırları [Nd, Mxd, Myd] (kN, kNm)."""
    return []


@dataclass
class Project:
    name: str = "Yeni kolon"
    outer: List[List[float]] = field(default_factory=lambda: _default_geometry()[0])
    holes: List[List[List[float]]] = field(default_factory=list)
    bars: List[List[float]] = field(default_factory=lambda: _default_geometry()[2])
    cover: float = 40.0                       # otomatik donatı paspayı
    spacing: float = 150.0                    # otomatik donatı / donatı dizisi aralığı
    hole_bars: bool = False                   # boşluk çevresine de donatı
    concrete_name: str = "C25/30"
    fck: float = 25.0
    eps_cu: float = 0.003
    fcd_override: Optional[float] = None
    steel_name: str = "B420C"
    fyk: float = 420.0
    fyd_override: Optional[float] = None
    loads: List[List[float]] = field(default_factory=_default_loads)
    code_checks: bool = True
    min_eccentricity: bool = True
    rho_min: float = 0.01
    rho_max: float = 0.04
    min_diameter: int = 14
    max_diameter: Optional[int] = None     # en büyük çap sınırı (None: sınırsız)
    deduct_displaced_concrete: bool = False
    notes: str = ""
    calc_model: Optional[int] = CALC_MODEL   # dosyanın kaydedildiği hesap modeli; None: bilinmiyor (eski dosya).
                                             # Hesap her zaman güncel modelle; başarılı kayıtta güncellenir.

    # ------------------------------------------------------------ geometri
    def geometry(self):
        return copy.deepcopy((self.outer, self.holes, self.bars))

    def set_geometry(self, outer, holes, bars):
        self.outer = [list(map(float, p)) for p in outer]
        self.holes = [[list(map(float, p)) for p in h] for h in holes]
        self.bars = [list(map(float, b)) for b in bars]

    def section_points(self) -> List[Tuple[float, float]]:
        outer = [tuple(p) for p in self.outer]
        holes = [[tuple(p) for p in h] for h in self.holes if len(h)]
        return g.polygon_with_holes(outer, holes) if holes else outer

    def auto_bars(self):
        return tpl.auto_perimeter_bars([tuple(p) for p in self.outer], [[tuple(p) for p in h] for h in self.holes],
                                  self.cover, self.spacing, self.hole_bars)

    def concrete(self) -> Concrete:
        return Concrete(fck=self.fck, name=_consistent_name(self.concrete_name, self.fck, CONCRETE_CLASSES, "B"),
                        eps_cu=self.eps_cu, fcd_override=self.fcd_override)

    def steel(self) -> Steel:
        return Steel(fyk=self.fyk, name=_consistent_name(self.steel_name, self.fyk, STEEL_CLASSES, "Ç"),
                     fyd_override=self.fyd_override)

    def validate_inputs(self) -> None:
        """Sayısal girdilerin (yük, paspayı, oran, çap) sonlu ve tutarlı olduğunu denetler."""
        errs = []
        for i, lc in enumerate(self.loads):
            if len(lc) != 3 or not all(_finite(v) for v in lc):
                errs.append(f"Yük {i + 1}: Nd, Mxd, Myd sonlu sayılar olmalı")
        if not (_finite(self.cover) and self.cover >= 0):    # yalnız otomatik yerleşim pozitif paspayı ister
            errs.append("paspayı sonlu ve negatif olmayan bir değer olmalı")
        if not (_finite(self.spacing) and self.spacing > 0):
            errs.append("donatı aralığı sonlu ve pozitif olmalı")
        if not (_finite(self.rho_min) and _finite(self.rho_max) and 0 <= self.rho_min <= self.rho_max):
            errs.append("donatı oranı sınırları 0 ≤ ρmin ≤ ρmax olmalı")
        if not (isinstance(self.min_diameter, int) and self.min_diameter > 0):
            errs.append("en küçük çap pozitif tam sayı olmalı")
        elif self.max_diameter is not None and not (isinstance(self.max_diameter, int)
                                                    and self.max_diameter >= self.min_diameter):
            errs.append("en büyük çap, en küçük çaptan küçük olmayan bir tam sayı olmalı")
        for i, b in enumerate(self.bars):
            if len(b) != 2 or not all(_finite(v) for v in b):
                errs.append(f"Donatı {i + 1}: koordinat sonlu sayı olmalı")
                break
        if errs:
            raise ValueError("Geçersiz giriş: " + "; ".join(errs))

    def build_model(self) -> ColumnModel:
        self.validate_inputs()
        if len(self.outer) < 3:
            raise ValueError("Kesit çizilmedi: en az 3 köşe gerekir")
        holes = [h for h in self.holes if len(h)]       # eksik köşeli boşluk atlanmaz, bildirilir
        problems = g.validate_geometry(self.outer, holes)
        if problems:
            raise ValueError("Geçersiz kesit: " + "; ".join(problems))
        if not self.bars:
            raise ValueError("Donatı yok: çubuk yerleştirin ya da otomatik donatı kullanın")
        bad = g.bars_outside(self.outer, holes, self.bars)
        if bad:
            raise ValueError(g.describe_outside(bad))
        dups = g.coincident_bars(self.bars)
        if dups:
            raise ValueError(g.describe_coincident(dups))
        return ColumnModel(g.Section(self.section_points(), self.name), self.bars,
                           self.concrete(), self.steel(), self.deduct_displaced_concrete)

    def design_options(self) -> DesignOptions:
        return DesignOptions(code_checks=self.code_checks, min_eccentricity=self.min_eccentricity,
                             rho_min=self.rho_min, rho_max=self.rho_max, min_diameter=self.min_diameter,
                             max_diameter=self.max_diameter)

    def compute(self, model: Optional[ColumnModel] = None) -> List[DesignResult]:
        """Bütün yükleri çözer. model verilirse projenin kendi modeliyle aynı olmalıdır."""
        self.validate_inputs()
        own = self.build_model()
        if model is not None and model.state_key() != own.state_key():
            raise ValueError("Verilen model bu projeye ait değil (geometri, donatı ya da malzeme farklı)")
        model = own if model is None else model
        solver = ColumnSolver(model)
        opts = self.design_options()
        return [design_column(model, *map(float, lc), opts, solver) for lc in self.loads]

    def common_selection(self, model: ColumnModel, results: List[DesignResult]) -> ProjectSelection:
        """Bütün yükleri birlikte karşılayan proje donatısı (bkz. design.common_selection).
        Sonuçlar bu projenin güncel yükleri ve modeliyle hesaplanmış olmalıdır."""
        if model.state_key() != self.build_model().state_key():
            raise ValueError("Model bu projeye ait değil (geometri, donatı ya da malzeme farklı)")
        loads = [tuple(map(float, lc)) for lc in self.loads]
        if [d.inputs for d in results] != loads:
            raise ValueError("Sonuçlar projenin güncel yükleriyle hesaplanmamış; önce compute() çağırın")
        return common_selection(model, results, self.design_options())

    # ------------------------------------------------------------ dosya
    def to_dict(self) -> dict:
        d = asdict(self)
        d["version"] = FILE_VERSION
        d["calc_model"] = CALC_MODEL            # kaydedilen sonuçlar güncel modelle hesaplanır
        return d

    def model_notice(self) -> str:
        """Dosya beton düşümü açıkken başka bir hesap modeliyle kaydedildiyse uyarı metni ("" yoksa).
        Düşüm kapalıyken model 2 ile 3 aynı sonucu verir."""
        if self.calc_model == CALC_MODEL:
            return ""
        if self.calc_model is not None and self.calc_model > CALC_MODEL:
            return (f"Bu proje bu programın tanımadığı bir hesap modeliyle (model {self.calc_model}) kaydedilmiş; "
                    f"sonuçlar model {CALC_MODEL} ile hesaplanıyor ve dosyayı kaydeden programınkinden farklı "
                    f"olabilir.")
        if not self.deduct_displaced_concrete:
            return ""
        source = ("hesap modeli kimliği olmadan (eski bir sürümle)" if self.calc_model is None else
                  f"başka bir hesap modeliyle (model {self.calc_model})")
        return (f"Bu proje {source} kaydedilmiş; beton düşümü artık kesitli hesaplanıyor (model {CALC_MODEL}): "
                f"her çubuğun yalnız basınç bloğu içindeki kesiti düşülür. Çubukları blok sınırına yakın "
                f"durumlarda sonuçlar dosyanın kaydedildiği sürümdekinden farklı olabilir.")

    def load_notice(self) -> str:
        """Açılışta gösterilecek bildirim: hesap modeli ve dosyada eksik olup tamamlanan alanlar."""
        return "\n\n".join(m for m in [self.model_notice(), *getattr(self, "load_notes", [])] if m)

    @classmethod
    def from_dict(cls, d: dict) -> "Project":
        """Dosya sözlüğü -> proje. Biçim belirsizse (sürüm yok, eski ve yeni geometri birlikte) ya da
        geometri/yük alanı eksikse açılmaz; örnek kesit ya da yük üretilmez. Bilinen sınıf
        adıyla gelen eksik dayanım o sınıfın değeriyle tamamlanır ve bildirilir."""
        if not isinstance(d, dict):
            raise ValueError("Proje dosyası bir JSON nesnesi olmalı")
        d = dict(d)
        notes: List[str] = []
        legacy = "section_type" in d or "params" in d
        version = d.pop("version", None)
        if version is None:
            if not legacy:
                raise ValueError("Dosya sürümü ('version') yok; biçim belirlenemedi, dosya açılmadı")
            version = 1                            # sürüm alanı olmayan eski parametrik dosya
        if not _is_int(version) or version < 1:
            raise ValueError(f"Geçersiz dosya sürümü: {version!r}")
        if version > FILE_VERSION:
            raise ValueError(f"Dosya daha yeni bir sürümle (v{version}) kaydedilmiş; bu program en çok "
                             f"v{FILE_VERSION} dosyalarını açar")
        if version >= 2 and legacy:
            raise ValueError(f"Dosya hem sürüm {version} geometrisi hem eski parametrik kesit ('section_type'/"
                             f"'params') içeriyor; hangisinin geçerli olduğu belirlenemedi, dosya açılmadı")
        if version == 1 and ("outer" in d or "holes" in d):
            raise ValueError("Sürüm 1 dosyasında 'outer'/'holes' olamaz; dosya açılmadı")
        if version == 1 and "section_type" not in d:
            raise ValueError("Sürüm 1 dosyasında kesit tipi ('section_type') yok; dosya açılmadı")
        if version >= 2:
            missing = [k for k in REQUIRED_KEYS if k not in d]
            if missing:
                raise ValueError(f"Dosyada şu alanlar yok: {', '.join(missing)}; dosya açılmadı")
        if version < 3:
            d.setdefault("calc_model", None)       # kimlik yokken kaydedilmiş: hangi model olduğu bilinmiyor
        elif "calc_model" not in d:
            d["calc_model"] = None
            notes.append("Dosyada hesap modeli kimliği ('calc_model') yok; kaydedildiği model bilinmiyor.")
        for name_key, value_key, classes, unit in (("concrete_name", "fck", CONCRETE_CLASSES, "fck"),
                                                   ("steel_name", "fyk", STEEL_CLASSES, "fyk")):
            if value_key in d:
                continue
            name = d.get(name_key)
            if isinstance(name, str) and name in classes:
                d[value_key] = float(classes[name])
                notes.append(f"Dosyada {unit} yok; {name} sınıfının değeri ({classes[name]:g} MPa) alındı.")
            elif name_key in d or version >= 2:
                raise ValueError(f"Dosyada {unit} yok ve sınıf adı ({name!r}) tanınmıyor; dayanım belirlenemedi, "
                                 f"dosya açılmadı")
            else:
                notes.append(f"Dosyada malzeme yok; {cls.__dataclass_fields__[name_key].default} alındı.")
        if version >= 2:
            absent = [k for k in SETTING_KEYS if k not in d]
            if absent:
                notes.append(f"Dosyada olmayan ayarlar varsayılanla dolduruldu: {', '.join(absent)}.")
        if version < 2:
            try:
                d = _migrate_v1(d)
            except (TypeError, KeyError, AttributeError, IndexError) as e:
                raise ValueError(f"Eski biçimli dosya okunamadı: {e}") from e
            if "loads" not in d:
                d["loads"] = []
                notes.append("Eski dosyada yük yok; yük tablosu boş açıldı.")
        known = set(cls.__dataclass_fields__)
        unknown = sorted(k for k in d if k not in known)
        if unknown:                                # sessizce atılmasın
            notes.append(f"Tanınmayan alanlar atıldı (kaydedince dosyada olmayacak): {', '.join(unknown)}.")
        p = cls(**{k: v for k, v in d.items() if k in known})
        p.check_types()
        p.load_notes = notes
        return p

    def check_types(self) -> None:
        """Dosyadan gelen alanların türünü, biçimini ve aralığını denetler (ValueError).
        Kesiti henüz çizilmemiş taslak projeler geçerlidir."""
        errs = []
        for name in ("name", "notes", "concrete_name", "steel_name"):
            if not isinstance(getattr(self, name), str):
                errs.append(f"'{name}' metin olmalı")
        for name in ("hole_bars", "code_checks", "min_eccentricity", "deduct_displaced_concrete"):
            if not isinstance(getattr(self, name), bool):
                errs.append(f"'{name}' true/false olmalı")
        for name, (lo, hi) in FIELD_RANGES.items():
            v = getattr(self, name)
            if v is None and name.endswith("_override"):
                continue
            if not (_finite(v) and lo <= v <= hi):
                errs.append(f"'{name}' {lo:g} ile {hi:g} arasında bir sayı olmalı (verilen: {v!r})")
        if not (self.calc_model is None or (_is_int(self.calc_model) and self.calc_model >= 1)):
            errs.append("'calc_model' pozitif tam sayı ya da null olmalı")
        if not (_is_int(self.min_diameter) and self.min_diameter > 0):
            errs.append("'min_diameter' pozitif tam sayı olmalı")
        if not (self.max_diameter is None or (_is_int(self.max_diameter) and self.max_diameter > 0)):
            errs.append("'max_diameter' pozitif tam sayı ya da null olmalı")
        # Geometri gerektirmeyen ilişki denetimleri: açma, kaydetme ve hesap aynı kuralı kullanır
        #. Kesiti çizilmemiş taslak bunlardan etkilenmez.
        if (_is_int(self.min_diameter) and _is_int(self.max_diameter)
                and self.max_diameter < self.min_diameter):
            errs.append(f"en büyük çap (Φ{self.max_diameter}) en küçük çaptan (Φ{self.min_diameter}) küçük olamaz")
        if _finite(self.rho_min) and _finite(self.rho_max) and self.rho_min > self.rho_max:
            errs.append(f"en az donatı oranı ({self.rho_min:g}) en çok orandan ({self.rho_max:g}) büyük olamaz")
        if not _is_rows(self.outer, 2):
            errs.append("'outer' [x, y] listesi olmalı")
        if not (isinstance(self.holes, list) and all(_is_rows(h, 2) for h in self.holes)):
            errs.append("'holes' boşluk listesi ([[x, y], …]) olmalı")
        if not _is_rows(self.bars, 2):
            errs.append("'bars' [x, y] listesi olmalı")
        if not _is_rows(self.loads, 3):
            errs.append("'loads' [Nd, Mxd, Myd] listesi olmalı")
        if errs:
            raise ValueError("Geçersiz proje dosyası: " + "; ".join(errs[:6]))

    def save(self, path: str) -> None:
        # Önce tamamı metne çevrilir ve geri okunabildiği denetlenir; hata olursa mevcut
        # dosyaya dokunulmaz. Böylece program açamayacağı bir dosya yazmaz.
        text = json.dumps(self.to_dict(), ensure_ascii=False, indent=2, allow_nan=False)
        try:
            type(self).from_dict(json.loads(text))
        except ValueError as e:
            raise ValueError(f"Proje kaydedilmedi, dosya yeniden açılamazdı. {e}") from e
        write_text_atomic(path, text)
        self.calc_model = CALC_MODEL          # dosya artık güncel modelin kaydıdır (yalnız başarılı yazımdan sonra)

    @classmethod
    def load(cls, path: str) -> "Project":
        with open(path, encoding="utf-8") as f:
            return cls.from_dict(parse_project_json(f.read()))


def _migrate_v1(d: dict) -> dict:
    """Parametrik kesit tipli (sürüm 1) dosyaları geometriye dönüştürür."""
    t = d.pop("section_type", "rect")
    p = dict(b=350.0, h=700.0, cover_x=35.0, cover_y=70.0, s_x=50.0, s_y=100.0, n_x=0, n_y=0,
             D=500.0, t=120.0, B=840.0, H=1000.0, tx=120.0, ty=200.0, cover=40.0, s=100.0)
    p.update(d.pop("params", {}) or {})
    points, bar_mode = d.pop("points", []), d.pop("bar_mode", "auto")
    bars, pairs = d.pop("bars", []), d.pop("pairs", [])
    if t == "rect":
        doc_ring = g.rectangle(p["b"], p["h"])
        bars = r.rect_bars(p["b"], p["h"], p["cover_x"], p["cover_y"], p["s_x"], p["s_y"],
                           int(p["n_x"]) or None, int(p["n_y"]) or None)
    elif t in ("circle", "ring", "octagon"):
        doc_ring = {"circle": lambda: g.circle(p["D"]), "ring": lambda: g.ring(p["D"], p["t"]),
                "octagon": lambda: g.octagon(p["D"])}[t]()
        bars = r.circle_bars(p["D"], p["cover"], p["s"])
    elif t == "box":
        doc_ring = g.box(p["B"], p["H"], p["tx"], p["ty"])
        bars = r.rect_bars(p["B"], p["H"], p["cover"], p["cover"], p["s"], p["s"])
    elif t == "polygon":
        doc_ring = [tuple(q) for q in points]
        if bar_mode == "auto":
            bars = r.polygon_bars(doc_ring, p["cover"], p["s"])
        elif pairs:
            bars = r.interpolate_bars([tuple(b) for b in bars], [tuple(q) for q in pairs], p["s"])
    else:
        raise ValueError(f"Bilinmeyen kesit tipi: {t}")
    outer, holes = g.split_ring(doc_ring)
    d.update(outer=[list(q) for q in outer], holes=[[list(q) for q in h] for h in holes],
             bars=[list(map(float, b)) for b in bars], cover=p.get("cover", 40.0), spacing=p.get("s", 150.0))
    return d


def has_theory(d: DesignResult) -> bool:
    """Teorik (sürekli) donatı alanı bulundu mu?"""
    return d.solution.status != "cozum_yok" and math.isfinite(d.As_required)


def is_solved(d: DesignResult) -> bool:
    """Yük için geçerli bir tasarım var mı: teorik alan bulundu ya da bir standart çapın yükü
    taşıdığı doğrudan doğrulandı."""
    return has_theory(d) or d.diameter is not None


def all_solved(results: List[DesignResult]) -> bool:
    return bool(results) and all(is_solved(d) for d in results)


def governing(results: List[DesignResult]) -> int:
    """Belirleyici yük durumunun sırası (-1: sonuç yok).

    Çözülemeyen bir yük varsa proje için geçerli bir tasarım yoktur; bu durumda
    ilk çözülemeyen yük döndürülür ki gizlenmeden gösterilsin. Aksi halde en çok
    donatı gerektiren (min donatı dahil) yük döndürülür.
    """
    for i, d in enumerate(results):
        if not is_solved(d):
            return i
    best, idx = -1.0, -1
    for i, d in enumerate(results):
        need = d.As_required if math.isfinite(d.As_required) else d.As_provided   # teorik alan yoksa yerleşen
        if need > best:
            best, idx = need, i
    return idx


def _finite(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_rows(v, n: int) -> bool:
    return isinstance(v, (list, tuple)) and all(
        isinstance(row, (list, tuple)) and len(row) == n and all(_finite(x) for x in row) for row in v)


def write_text_atomic(path: str, text: str) -> None:
    """Metni önce aynı dizinde geçici bir dosyaya yazar, başarılıysa hedefle değiştirir.
    Yazma yarıda kalırsa hedefteki önceki içerik korunur."""
    target = os.path.realpath(path)
    if os.path.isdir(target):
        raise IsADirectoryError(f"Hedef bir klasör: {path}")
    try:
        mode = stat.S_IMODE(os.stat(target).st_mode)
        if not os.access(target, os.W_OK):
            raise PermissionError(f"Dosya yazmaya kapalı: {path}")
    except FileNotFoundError:
        mask = os.umask(0)
        os.umask(mask)
        mode = 0o666 & ~mask
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(target), prefix=".kolon-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def _reject_constant(name: str):
    raise ValueError(f"Dosyada geçersiz sayı: {name}")


def _reject_duplicates(pairs):
    """JSON nesnesinde aynı alan iki kez varsa hangisinin geçerli olduğu belirsizdir: json modülü
    sessizce sonuncuyu alırdı."""
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"Dosyada '{k}' alanı birden çok kez var; hangisinin geçerli olduğu belirlenemedi, "
                             f"dosya açılmadı")
        out[k] = v
    return out


def parse_project_json(text: str):
    """Proje metni -> JSON değeri: NaN/sonsuz ve yinelenen alan reddedilir."""
    return json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_reject_duplicates)


def _consistent_name(name: str, value: float, classes: dict, prefix: str) -> str:
    """Standart sınıf adı, dayanım o sınıfınkinden farklıysa kullanılmaz (ör. C25/30 + fck=10)."""
    if name in classes and abs(classes[name] - value) > 1e-9:
        return f"{prefix}{value:g}"
    return name


