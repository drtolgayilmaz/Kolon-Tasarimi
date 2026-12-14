"""HTML hesap raporu (Qt'siz; bütün girdilerle, hesap rapordan yeniden kurulabilir)."""
from __future__ import annotations

import html
import math
from typing import List

from .design import input_number_text
from .project import APP_VERSION, FILE_VERSION
from .rebar import layout_stats
from .solver import CALC_MODEL, CALC_MODEL_NAME


def report_html(project, model, results, idx: int, gov: int, common=None) -> str:
    def row(k, v):
        return f"<tr><td style='padding:2px 14px 2px 0;color:#667'>{k}</td><td><b>{v}</b></td></tr>"

    sec, con, st = model.section, model.concrete, model.steel
    out = [f"<h2 style='margin:0'>{html.escape(project.name)}</h2>",
           "<p style='color:#667;margin:2px 0 4px'>Çokgen kesitli kolon boyuna donatı hesabı "
           "(TS500 eşdeğer dikdörtgen gerilme bloğu, elasto-plastik çelik)</p>",
           "<p style='color:#667;margin:0 0 10px;font-size:11px'>Kapsam: kesit hesabı ve dokümandaki kısmi "
           "kontroller (TS500-2000 en küçük dışmerkezlik ve eksenel kuvvet, DY-2007 eksenel kuvvet, TS500 7.4.1 donatı oranı (%1; gerekli alanın 1,3 katıyla %0,5) ve en küçük Φ14 çubuk, "
           "tam çekmede TS500 7.12 en az donatı (yük yalnız çubuk çekmeleriyle dengelenebiliyorsa), dikdörtgen ve daire kesitte 7.4.1 en küçük boyut, 7.4.1 köşe çubukları ve köşesiz kesitte en az 6 çubuk, "
           "çubuk gövdelerinin sığması). Narinlik ve ikinci mertebe etkileri, kesme ve enine donatı (etriye/fret tipi), yönetmelikteki "
           "en küçük net aralık ve paspayı, I/T/L ve kutu kesitlerin en küçük boyutları denetlenmez; çelik uzaması "
           "sınırlanmaz (0,10'u aşınca yalnız not yazılır); C50 üstünde k1 = 0,70, C16 altında 0,85 sürdürülür; "
           "TBDY-2018 profili yoktur.</p>",
           "" if project.code_checks else
           "<p style='color:#a60;margin:0 0 10px'><b>Yönetmelik kontrolleri kapalı:</b> en az ve en çok donatı, en "
           "küçük dışmerkezlik, eksenel kuvvet sınırları ve TS500 7.4.1/7.12 denetimleri uygulanmadı.</p>",
           "<h3>Yük durumları</h3><table cellspacing=0 cellpadding=4 style='border-collapse:collapse'>"
           "<tr style='background:#eef2f7'><th>#</th><th>Nd [kN]</th><th>Mxd [kNm]</th><th>Myd [kNm]</th>"
           "<th>Hesaplanan Ast [mm²]</th><th>Gerekli Ast [mm²]</th><th>Seçilen</th><th>ρ</th>"
           "<th>Not</th></tr>"]
    n_bad = 0
    for i, d in enumerate(results):
        enough = ["Beton kesit tek başına yeterli"] if d.solution.status == "beton_yeterli" else []
        note = "; ".join(enough + d.messages)
        ok = d.solution.status != "cozum_yok" and math.isfinite(d.As_required)
        n_bad += not ok and not d.diameter                 # çapı doğrulanmış satır geçerli tasarımdır
        ast = f"{d.As_calc:.0f}" if ok else ("bulunamadı" if d.diameter else "<b style='color:#c00'>çözüm yok</b>")
        req = f"{d.As_required:.0f}" if ok else "—"
        rho = f"{d.rho_provided:.4f}" if d.diameter else "—"
        out.append(f"<tr><td>{i + 1}{' ◀' if i == gov else ''}</td><td align=right>{input_number_text(d.Nd)}</td>"
                   f"<td align=right>{input_number_text(d.Mxd)}</td><td align=right>{input_number_text(d.Myd)}</td>"
                   f"<td align=right>{ast}</td><td align=right>{req}</td><td>{d.selection}</td>"
                   f"<td align=right>{rho}</td><td>{html.escape(note)}</td></tr>")
    out.append("</table>")
    if common is not None:
        if common.diameter:
            out.append(f"<p><b>Proje donatısı (bütün yükler birlikte): {common.selection}, "
                       f"{common.As_provided:.0f} mm², ρ = {common.rho:.4f}</b></p>")
            for m in common.messages:
                out.append(f"<p style='color:#a60'>{html.escape(m)}</p>")
        elif not n_bad:
            out.append("<p style='color:#c00'><b>Bütün yükleri birlikte taşıyan çap yok; bu donatı planı için "
                       "geçerli bir tasarım yoktur.</b> " + html.escape(" ".join(common.messages)) + "</p>")
    if n_bad:
        out.append(f"<p style='color:#c00'><b>Uyarı: {n_bad} yük durumu çözülemedi; bu proje için geçerli bir "
                   f"tasarım yoktur.</b></p>")
    if 0 <= idx < len(results):
        d, s = results[idx], results[idx].solution
        out.append(f"<h3>Yük durumu {idx + 1} ayrıntıları</h3><table>")
        found = math.isfinite(d.As_calc)
        out.append(row("Hesaplanan Ast", f"{d.As_calc:.1f} mm²" if found else
                       ("bulunamadı (çap taşıma denetimiyle seçildi)" if d.diameter else "çözüm yok")))
        out.append(row("Gerekli Ast (en az donatı dahil)", f"{d.As_required:.1f} mm²" if found else "—"))
        if d.min_area_source:
            out.append(row("En az donatı sınırı", html.escape(f"{d.min_area:.1f} mm²: {d.min_area_source}")))
        out.append(row("Seçilen", f"{d.selection} ({d.As_provided:.0f} mm²), ρ = {d.rho_provided:.4f}"
                       if d.diameter else "?"))
        out.append(row("Yöntem", html.escape(s.method_text())))
        if s.message:
            out.append(row("Açıklama", html.escape(s.message)))
        if s.c == math.inf:
            out.append(row("Şekil değiştirme", s.uniform_state()))
            if s.Acc > 0:                       # düzgün kısalma: bütün kesit basınçta
                out.append(row("Beton basınç alanı", f"Acc = {s.Acc:.0f} mm² (bütün kesit)"))
        if s.status == "ok" and not (found and abs(d.As_calc - s.Ast) <= 1e-6 * max(1.0, s.Ast)):
            out.append(row("Denge durumu", f"aşağıdaki tarafsız eksen bulunan Ast = {s.Ast:.1f} mm² köküne aittir"))
        if math.isfinite(s.c):
            out.append(row("Tarafsız eksen", f"c = {s.c:.1f} mm, t = k1·c = {s.t:.1f} mm, "
                                             f"θ = {math.degrees(s.theta):.2f}°"))
            fa = "∞" if not math.isfinite(s.ite_a) else f"{s.ite_a:.1f}"
            fc = "∞" if not math.isfinite(s.ite_c) else f"{s.ite_c:.1f}"
            ox, oy = s.ite_origin
            outside = (math.isfinite(s.ite_a) and s.ite_a < 0) or (math.isfinite(s.ite_c) and s.ite_c < 0)
            note = (" · negatif kesişim: dokümanın a, c > 0 varsayımı dışında, global doğruyu kullanın"
                    if outside else "")
            out.append(row("iTE eksen kesişimleri (doküman çerçevesi)",
                           f"a = {fa} mm, c = {fc} mm; köken ({ox:.17g}, {oy:.17g}) köşesi, eksenler kesite doğru, "
                           f"aynalama moment işaretlerinden{note}"))
            ux, uy, _ = s.ite_line
            x0, y0 = s.T[0] - s.t * ux, s.T[1] - s.t * uy
            out.append(row("iTE doğrusu (global)", f"u = ({ux!r}, {uy!r}), P₀ = ({x0!r}, {y0!r}) mm. "
                           "uₓ·(x − x₀) + uᵧ·(y − y₀) = 0 (normal basınç yönünde)"))
            out.append(row("Beton basınç alanı", f"Acc = {s.Acc:.0f} mm², C({s.xc:.1f}, {s.yc:.1f})"))
        # Kartla aynı kural: akma teorik durumundur; Ast = 0 ya da çözüm yokken çubuk yoktur.
        steel = s.status != "cozum_yok" and math.isfinite(s.Ast) and s.Ast > 0
        out.append(row("Akmış donatı", f"{int(s.yielded.sum())} / {model.n_bars} (teorik durumda)"
                       if steel and len(s.yielded) else "—"))
        out.append("</table>")
    out.append("<h3>Kesit ve malzeme</h3><table>")
    out.append(row("Kesit alanı", f"{sec.area:.0f} mm², G({sec.xg:.1f}, {sec.yg:.1f})"))
    out.append(row("Atalet (G)", f"Ixg = {sec.Ixg:.4g}, Iyg = {sec.Iyg:.4g}, Ixyg = {sec.Ixyg:.4g} mm⁴"))
    out.append(row("Beton", f"{html.escape(con.label)}: fck = {con.fck:g}, fcd = {con.fcd:.2f} MPa, "
                            f"k1 = {con.k1:.3f}, εcu = {con.eps_cu:g}"))
    out.append(row("Çelik", f"{html.escape(st.label)}: fyk = {st.fyk:g}, fyd = {st.fyd:.2f} MPa, "
                            f"εyd = {st.eps_yd:.5f}"))
    out.append(row("Donatı", f"{model.n_bars} çubuk"))
    stats = layout_stats(project.outer, project.holes, project.bars)
    if stats is not None:
        cover, lo, hi, nearest, inner, slack, outside = stats
        span = None if lo is None else (f"{lo:.0f}" if f"{lo:.0f}" == f"{hi:.0f}" else f"{lo:.0f}–{hi:.0f}")
        gap = "" if span is None else f"; çevre boyunca ardışık merkez aralığı {span} mm"
        gap += "" if nearest is None else f"; en yakın iki merkez {nearest:.0f} mm"
        gap += f"; {inner} iç çubuk (çevre aralığına katılmadı)" if inner else ""
        gap += f"; {outside} çubuk beton dışında (uzaklık negatif)" if outside else ""
        if not outside and slack > 0.05 and 0.05 < project.cover - cover <= 0.5 + slack:
            gap += f"; daire çokgenle temsil edilir, uzaklık kirişe göredir (kiriş payı {slack:.2f} mm)"
        out.append(row("Donatı yerleşimi (ölçülen)", f"en küçük merkez–kenar uzaklığı {cover:.1f} mm{gap} "
                       f"(hedef paspayı {project.cover:g} mm, aralık {project.spacing:g} mm)"))
    out.append("</table>")
    out.extend(_report_inputs(project, results))
    if project.notes:
        out.append(f"<p style='color:#667;white-space:pre-line'><i>{html.escape(project.notes)}</i></p>")
    out.append("<p style='color:#99a;font-size:11px'>Yöntem: A. Topçu, Betonarme2000 — Teori ve Örnekler "
               "(ESOGÜ). Sonuçlar bir mühendis tarafından kontrol edilmelidir.</p>")
    return "\n".join(out)


def _report_inputs(project, results) -> List[str]:
    """Raporun kendisinden aynı hesabın kurulabilmesi için bütün girdiler: ayarlar, girilen ve
    kullanılan yükler, köşe ve donatı koordinatları (tam hassasiyetle)."""
    def row(k, v):
        return f"<tr><td style='padding:2px 14px 2px 0;color:#667'>{k}</td><td>{v}</td></tr>"

    def yes(v):
        return "açık" if v else "kapalı"

    def num(v):                                          # tam değer (geri okunabilir), gereksiz ".0" olmadan
        text = repr(float(v))
        return text[:-2] if text.endswith(".0") else text

    out = ["<h3>Hesap ayarları</h3><table>",
           row("Yönetmelik kontrolleri", yes(project.code_checks)),
           row("En küçük dışmerkezlik", yes(project.min_eccentricity) if project.code_checks or not
               project.min_eccentricity else "açık, uygulanmadı (yönetmelik kontrolleri kapalı)"),
           row("Donatı oranı sınırları", f"ρmin = {num(project.rho_min)}, ρmax = {num(project.rho_max)}"),
           row("En küçük çap", f"Φ{project.min_diameter}"),
           row("En büyük çap", "sınırsız" if project.max_diameter is None else f"Φ{project.max_diameter}"),
           row("Basınçtaki donatı yerini betondan düş", yes(project.deduct_displaced_concrete)),
           row("Hesap modeli", f"{CALC_MODEL}: {CALC_MODEL_NAME} (bu hesap)"),
           # Dosyanın kimliği ayrı satırdır: bilinmiyorsa ya da tanınmıyorsa öyle yazılır.
           row("Dosyanın hesap modeli", "model bilinmiyor (dosyada kimlik yok)" if project.calc_model is None else
               f"{project.calc_model}" + ("" if project.calc_model == CALC_MODEL else
                                          " (bu programda yok)" if project.calc_model > CALC_MODEL else
                                          " (eski model)")),
           row("Program sürümü", f"KolonHesap {APP_VERSION}, dosya biçimi v{FILE_VERSION}"),
           row("Malzeme girdileri", f"fck = {num(project.fck)}, εcu = {num(project.eps_cu)}, fcd elle = "
                                    f"{'—' if project.fcd_override is None else num(project.fcd_override)}; "
                                    f"fyk = {num(project.fyk)}, fyd elle = "
                                    f"{'—' if project.fyd_override is None else num(project.fyd_override)} MPa"),
           row("Otomatik donatı (hedef)", f"paspayı {num(project.cover)} mm, aralık {num(project.spacing)} mm; "
               "var olan çubuklar bu değerlerle yeniden yerleştirilmez"),
           "</table>",
           "<h3>Yükler (girilen ve hesapta kullanılan)</h3><table cellspacing=0 cellpadding=3>"
           "<tr style='background:#eef2f7'><th>#</th><th>Nd [kN]</th><th>Mxd girilen</th><th>Myd girilen</th>"
           "<th>Mxd kullanılan</th><th>Myd kullanılan</th><th>Denenen moment adayları [kNm]</th></tr>"]
    for i, d in enumerate(results):
        given = d.inputs or (d.Nd, d.Mxd, d.Myd)
        cases = "; ".join(f"({num(mx)}, {num(my)})" for mx, my in d.moment_cases)
        out.append(f"<tr><td>{i + 1}</td><td align=right>{num(given[0])}</td><td align=right>{num(given[1])}</td>"
                   f"<td align=right>{num(given[2])}</td><td align=right>{num(d.Mxd)}</td>"
                   f"<td align=right>{num(d.Myd)}</td><td>{cases}</td></tr>")
    out.append("</table>")

    def coords(title, pts):
        body = "<br>".join(f"{k + 1}: {num(x)}, {num(y)}" for k, (x, y) in enumerate(pts))
        return f"<p><b>{title}</b> ({len(pts)} nokta, mm)<br><span style='font-family:monospace'>{body}</span></p>"

    out.append("<h3>Geometri ve donatı koordinatları</h3>")
    out.append(coords("Dış çevre", project.outer))
    for k, h in enumerate(project.holes):
        out.append(coords(f"Boşluk {k + 1}", h))
    out.append(coords("Donatı merkezleri", project.bars))
    return out
