"""Malzeme modelleri (TS500-2000).

Birimler: N, mm, MPa (N/mm^2).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Optional


def _positive(owner: str, optional: tuple = (), **values) -> None:
    """Sonlu ve pozitif olmayan malzeme parametresinde açık hata ver.
    Yalnız `optional` içindeki parametreler None olabilir."""
    for name, v in values.items():
        if v is None and name in optional:
            continue
        if not (isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0):
            raise ValueError(f"{owner}: {name} sonlu ve pozitif olmalı (verilen: {v!r})")


@dataclass(frozen=True)
class Concrete:
    """Beton: eşdeğer dikdörtgen gerilme bloğu (0.85 fcd, k1, eps_cu)."""

    fck: float
    name: str = ""
    gamma_mc: float = 1.5
    eps_cu: float = 0.003
    k3: float = 0.85
    fcd_override: Optional[float] = None
    k1_override: Optional[float] = None

    def __post_init__(self):
        _positive("Beton", ("fcd", "k1"), fck=self.fck, gamma_mc=self.gamma_mc, eps_cu=self.eps_cu, k3=self.k3,
                  fcd=self.fcd_override, k1=self.k1_override)
        if self.k1_override is not None and self.k1_override > 1:
            raise ValueError("Beton: k1 en fazla 1 olabilir")

    @property
    def fcd(self) -> float:
        if self.fcd_override is not None:
            return self.fcd_override
        return self.fck / self.gamma_mc

    @property
    def k1(self) -> float:
        """TS500: k1 = 0.85 - 0.006 (fck - 25), 0.70 <= k1 <= 0.85."""
        if self.k1_override is not None:
            return self.k1_override
        return min(0.85, max(0.70, 0.85 - 0.006 * (self.fck - 25.0)))

    @property
    def sigma_c(self) -> float:
        """Eşdeğer blok gerilmesi (0.85 fcd)."""
        return self.k3 * self.fcd

    @property
    def label(self) -> str:
        return self.name or f"B{self.fck:g}"


@dataclass(frozen=True)
class Steel:
    """Donatı çeliği: ideal elasto-plastik, kopma uzaması sınırsız."""

    fyk: float
    name: str = ""
    gamma_ms: float = 1.15
    Es: float = 200_000.0
    fyd_override: Optional[float] = None

    def __post_init__(self):
        _positive("Çelik", ("fyd",), fyk=self.fyk, gamma_ms=self.gamma_ms, Es=self.Es, fyd=self.fyd_override)

    @property
    def fyd(self) -> float:
        if self.fyd_override is not None:
            return self.fyd_override
        return self.fyk / self.gamma_ms

    @property
    def eps_yd(self) -> float:
        return self.fyd / self.Es

    @property
    def label(self) -> str:
        return self.name or f"Ç{self.fyk:g}"


# TS500/2000 ve TS EN 206-1 beton sınıfları (Betonarme2000 ayarlar penceresi)
CONCRETE_CLASSES = {
    "C16/20": 16, "C18/22": 18, "C20/25": 20, "C25/30": 25, "C30/37": 30,
    "C35/45": 35, "C40/50": 40, "C45/55": 45, "C50/60": 50, "C55/67": 55,
    "C60/75": 60, "C70/85": 70, "C80/95": 80, "C90/105": 90, "C100/115": 100,
}

STEEL_CLASSES = {"S220": 220, "S420": 420, "B420C": 420, "B500C": 500}


def concrete(name: str, **kw) -> Concrete:
    """'C30/37' gibi standart sınıf ya da 'B42' (fck=42) gibi standart dışı simge."""
    key = name.strip().upper().replace(" ", "")
    if key in CONCRETE_CLASSES:
        return Concrete(fck=CONCRETE_CLASSES[key], name=key, **kw)
    m = re.fullmatch(r"[BC](\d+(?:\.\d+)?)", key)
    if m:
        return Concrete(fck=float(m.group(1)), name=key, **kw)
    raise ValueError(f"Bilinmeyen beton sınıfı: {name}")


def steel(name: str, **kw) -> Steel:
    """'B420C' gibi standart sınıf ya da 'Ç483' (fyk=483) gibi standart dışı simge."""
    key = name.strip().upper().replace(" ", "")
    if key in STEEL_CLASSES:
        return Steel(fyk=STEEL_CLASSES[key], name=key, **kw)
    m = re.fullmatch(r"[ÇC](\d+(?:\.\d+)?)", key)
    if m:
        return Steel(fyk=float(m.group(1)), name=name.strip(), **kw)
    raise ValueError(f"Bilinmeyen çelik sınıfı: {name}")
