# KolonHesap 1.0

Eksenel kuvvet ve iki eksenli eğilme altındaki **çokgen kesitli betonarme kolonların** gerekli boyuna
donatısını tarayıcıda hesaplayan web uygulaması. Kesit (boşluklu ya da boşluksuz) fareyle çizilir,
şablondan ya da koordinatlardan girilir, donatı yerleştirilir, yükler girilir; program teorik donatı alanını bulur,
yönetmelik kontrollerini yapar ve çubuk çapını seçer.

> **Önemli:** Program öğretim amaçlıdır. Sonuçlar bir inşaat mühendisi tarafından kontrol edilmeden
> tasarımda kullanılmamalıdır.

## Çalıştır

**https://drtolgayilmaz.github.io/Kolon-Tasarimi/**

Kurulum gerekmez. Hesap motoru Pyodide ile tarayıcının içinde çalışır; veri hiçbir sunucuya
gönderilmez. İlk açılışta yaklaşık 15 MB indirilir, sonraki açılışlar önbellekten gelir. Proje
tarayıcıda otomatik saklanır.

1. Kesiti soldaki araçlarla çizin (**R** dikdörtgen, **C** daire, **P** çokgen, **H** boşluk); ya da **Kesit**
   kartında şablon seçip **Şablonu uygula**'ya basın; ya da **Koordinatlar** ile dış çevre, boşluk ve donatı
   noktalarını yazın ya da Excel'den yapıştırın.
2. Donatıyı **B** (tek donatı) ve **L** (donatı dizisi) araçlarıyla koyun ya da **Donatı** kartında paspayı ve
   aralıkla **Çevreye otomatik yerleştir**.
3. **Tasarım kuvvetleri** kartında **+ Ekle** ile Nd, Mxd, Myd girin (Excel'den üç sütun yapıştırılabilir).
4. Sonuç her değişiklikte kendiliğinden yenilenir. **Rapor** bütün girdileri içeren HTML hesap raporunu
   açar, **Kaydet** projeyi `.kolon` dosyası olarak indirir.

## Özellikler

- Her çokgen kesit: dikdörtgen, daire, halka, kutu, L, T, I, C, artı şablonları, fareyle ya da koordinatla
  serbest kesit; boşluklar.
- Çizim araçları: seç/taşı (köşe, donatı, boşluk; kenara çift tıklayıp köşe ekleme), çokgen, dikdörtgen,
  daire, boşluk, tek donatı, donatı dizisi; ızgaraya ve köşelere yapışma, Shift ile yatay/dikey kilit,
  imleç yanında koordinat girişi (`300 450`, `@0 200`, daire yarıçapı).
- Eşdeğer dikdörtgen basınç bloğu (TS500), elasto-plastik çelik, iki eksenli eğilmede tam denge çözümü
  (Newton-Raphson + yedek kök bulma).
- Yönetmelik kontrolleri: en küçük dışmerkezlik, donatı oranı sınırları, eksenel kuvvet sınırları,
  çap seçimi ve çubukların yerleşime sığma denetimi; seçilen çapın yükü taşıdığı ayrıca doğrulanır.
- Birden çok yük durumu; bütün yükleri birlikte taşıyan ortak çap.
- İsteğe bağlı olarak basınç bölgesindeki donatının yerini betondan düşme.
- Kesit çiziminde basınç alanı, tarafsız eksen ve akan çubuklar; geri al / yinele; açık ve koyu tema.
- `.kolon` proje dosyası (JSON), HTML hesap raporu (hesap rapordan yeniden kurulabilir).

**Birimler:** mm, N/mm² (MPa), kN, kNm.

**İşaret kuralı** (sağ el kuralı): Nd > 0 basınçtır. Mxd > 0 alt (−y) lifleri, Myd > 0 sağ (+x)
lifleri bastırır.

### Kısayollar

| Tuş | Araç / işlem |
|---|---|
| V | Seç / taşı · Del / ⌫: seçileni sil · seçiliyken koordinat yaz: taşı |
| P | Çokgen: köşelere tıkla; ilk noktaya tıkla, çift tıkla, sağ tıkla ya da Enter: kapat |
| R / C | Dikdörtgen / daire: sürükle ya da iki kez tıkla |
| H | Boşluk |
| B / L | Tek donatı / donatı dizisi |
| A / T | Çevreye otomatik donatı / şablon |
| F | Sığdır (tekerlek: yakınlaştır, orta tuş ya da Boşluk + sürükle: kaydır) |
| Ctrl/⌘+Z, Ctrl/⌘+Shift+Z | Geri al / yinele |

## Hesap modeli

- Beton: eşdeğer dikdörtgen blok, gerilme 0,85·fcd, derinlik k1·c; k1 = 0,85 − 0,006(fck − 25),
  [0,70; 0,85] aralığında. En çok kısalan lifte εcu.
- Çelik: σ = Es·ε, [−fyd, fyd] aralığına sınırlı. Bütün çubuklar eşit çaplıdır.
- Tarafsız eksen, eksen kesişimleri yerine basınç yönü θ ve derinlik c ile tanımlanır; böylece tek
  eksenli eğilmedeki tekillik oluşmaz. Eksen kesişimleri (a, c) raporda yine verilir.
- Aynı yük için birden çok dengeli donatı alanı olabilir (simetrik olmayan donatıda); program bulabildiği
  en küçüğünü verir. Çap seçimi bu alana bağlı değildir: izinli çaplar küçükten büyüğe, yükü gerçekten
  taşıyıp taşımadıkları denetlenerek sınanır.
- Eksenel çekme de çözülür.
- Daire ve halka 120 kenarlı çokgenle temsil edilir.

Yöntem: A. Topçu, *Betonarme2000: Çokgen Kesitli Kolon Boyuna Donatısının Hesabı*, Eskişehir Osmangazi
Üniversitesi.

## Depo yapısı

| Yol | İçerik |
|---|---|
| `web/` | Sayfa: `index.html`, `app.js` (arayüz), `worker.js` (Pyodide hesap motoru), `style.css` |
| `web_olustur.py` | Siteyi `site/` klasörüne kurar (sayfa + hesap motorunun `kolonhesap.zip`'i) |
| `kolonhesap/materials.py` | TS500 beton ve elasto-plastik çelik |
| `kolonhesap/geometry.py` | Boşluklu/boşluksuz çokgen kesit, alan, ağırlık merkezi, atalet, basınç alanı kırpma |
| `kolonhesap/rebar.py` | Donatı yerleşimi, ara çubuklar |
| `kolonhesap/solver.py` | Denge denklemleri, Newton-Raphson ve yedek kök bulma, taşıma denetimi |
| `kolonhesap/design.py` | Yönetmelik kontrolleri ve çap seçimi |
| `kolonhesap/templates.py` | Hazır kesit şablonları ve çevreye otomatik donatı |
| `kolonhesap/project.py` | Proje modeli, `.kolon` (JSON) okuma/yazma |
| `kolonhesap/report.py` | HTML hesap raporu |
| `kolonhesap/webapi.py` | Sayfa ile hesap motoru arasındaki JSON köprüsü |

## Yerelde çalıştırma

Python 3.12 gerekir (yalnız siteyi kurmak için; hesap tarayıcıda çalışır).

```bash
python web_olustur.py
python -m http.server -d site 8000      # http://localhost:8000
```

`main` dalına her gönderimde site GitHub Pages'te yeniden yayınlanır.

## Lisans

Telif hakkı saklıdır; kullanım koşulları için [LICENSE](LICENSE) dosyasına bakın.
