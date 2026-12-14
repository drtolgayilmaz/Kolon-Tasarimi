"""Web sürümünü (tarayıcıda çalışan KolonHesap) site/ klasörüne kurar.

    python web_olustur.py [hedef]          # varsayılan: site/

Sayfa web/ klasöründeki HTML/CSS/JS dosyalarıdır. Hesap, tarayıcıda Pyodide ile çalışan
kolonhesap paketinin Qt'siz modülleridir (kolonhesap.zip). Sonuç statik bir sitedir: GitHub
Pages ya da herhangi bir statik sunucu yeter. Yerelde denemek için:

    python web_olustur.py && python -m http.server -d site 8000
"""
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
# Web köprüsünün kullandığı Qt'siz modüller (gui/ girmez).
MODULES = ["__init__", "materials", "geometry", "rebar", "solver", "design", "templates", "project", "report",
           "webapi"]
WEB_SUFFIXES = {".html", ".css", ".js", ".svg", ".png", ".ico"}
# Yerel çalışma kopyasındaki örnek blokları (açılış projesi gibi) siteye girmez: site, yayımlanan kodla
# aynı modülleri çalıştırır; eksik alanlı bir dosya hiçbir ortamda örnek kesit/yük üretmez.
OPEN, CLOSE = "# " + ">" * 3 + " yerel", "# " + "<" * 3 + " yerel"


def strip_local(text: str, name: str) -> str:
    """İşaretli yerel blokları (işaretler dahil) çıkarır; eşleşmeyen işarette hata verir."""
    out, depth = [], 0
    for line in text.splitlines(keepends=True):
        s = line.strip()
        if s == OPEN:
            depth += 1
            continue
        if s == CLOSE:
            if depth == 0:
                raise SystemExit(f"{name}: eşi olmayan yerel kapanış işareti")
            depth -= 1
            continue
        if depth == 0:
            out.append(line)
    if depth:
        raise SystemExit(f"{name}: kapanmamış yerel blok")
    return "".join(out)


def _site_names() -> set:
    return {f.name for f in WEB.iterdir() if f.is_file() and f.suffix in WEB_SUFFIXES} | {"kolonhesap.zip", ".nojekyll"}


def check_dest(dest: Path) -> None:
    """Hedef yalnız bu betiğin ürettiği bir site klasörü olabilir: kök dizinler, proje klasörü ve üst
    dizinleri, kaynak klasörü ve içinde tanınmayan dosya bulunan dolu klasör reddedilir."""
    d = dest.resolve()
    if d == Path(d.anchor) or d == Path.home().resolve() or d in (ROOT, WEB) or d in ROOT.parents \
            or WEB in d.parents or (ROOT / "kolonhesap") in [d, *d.parents]:
        raise SystemExit(f"Hedef olamaz: {d}")
    if d.is_file():
        raise SystemExit(f"Hedef bir dosya: {d}")
    if d.exists():
        foreign = sorted(str(f.relative_to(d)) for f in d.rglob("*")
                         if f.relative_to(d).parts[0] not in _site_names())
        if foreign:
            raise SystemExit(f"Hedefte site dışı dosya var, silinmedi: {d}\n  " + "\n  ".join(foreign[:10]))


def build(dest: Path) -> Path:
    check_dest(dest)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for f in sorted(WEB.iterdir()):
        if f.is_file() and f.suffix in WEB_SUFFIXES:
            shutil.copy2(f, dest / f.name)
    with zipfile.ZipFile(dest / "kolonhesap.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for m in MODULES:
            src = (ROOT / "kolonhesap" / f"{m}.py").read_text(encoding="utf-8")
            z.writestr(f"kolonhesap/{m}.py", strip_local(src, f"{m}.py"))
    (dest / ".nojekyll").write_text("")
    return dest


if __name__ == "__main__":
    out = build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "site")
    print(f"Web sürümü kuruldu: {out}")
