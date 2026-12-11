# -*- coding: utf-8 -*-
"""
mrhksc.com otomatik oyun haberi hattı

Akış:
  1. Oyun sitelerinin RSS akışlarından yeni haberleri çeker
  2. Ucuz anahtar kelime filtresiyle gereksizleri eler
  3. Aynı haberin farklı kaynaklardaki tekrarlarını ayıklar
  4. Kalanları Claude'a gönderir: oyun haberi mi, önemli mi, tekrar mı?
  5. Geçenler için kendi cümleleriyle kısa bir Türkçe haber yazdırır
  6. WordPress'e (taslak ya da yayında) gönderir

Kullanım:
  python haber_hatti.py               normal çalışma
  python haber_hatti.py --deneme      WordPress'e göndermeden sonuçları ekrana yazar
  python haber_hatti.py --kaynak-testi  sadece RSS kaynaklarının çalışıp çalışmadığını kontrol eder

Gerekli ortam değişkenleri (GitHub Secrets):
  ANTHROPIC_API_KEY, WP_URL, WP_USER, WP_APP_PASSWORD
"""

import argparse
import calendar
import hashlib
import html
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path
from urllib.parse import urljoin

import feedparser
import requests
from bs4 import BeautifulSoup

import ayarlar

KLASOR = Path(__file__).resolve().parent
DURUM_DOSYASI = KLASOR / "data" / "gorulen.json"
TARAYICI = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36 mrhksc-haber-hatti/1.0"
)
ZAMAN_ASIMI = 20

GUNLUK = []  # çalışma özeti (GitHub'da özet sayfasına yazılır)


def log(mesaj):
    print(mesaj, flush=True)
    GUNLUK.append(mesaj)


_TR_HARF = str.maketrans({"ı": "i", "İ": "i", "ş": "s", "Ş": "s", "ğ": "g", "Ğ": "g",
                          "ç": "c", "Ç": "c", "ö": "o", "Ö": "o", "ü": "u", "Ü": "u"})


def aksansiz(metin):
    """Türkçe harfleri ve şapka/aksanları sadeleştirir: "Yapay Zekâ" -> "Yapay Zeka"."""
    metin = unicodedata.normalize("NFKD", metin.translate(_TR_HARF))
    return "".join(h for h in metin if not unicodedata.combining(h))


def etiket_anahtari(ad):
    """Etiket adlarını karşılaştırmak için ortak biçim: küçük harf, aksansız, tek boşluk."""
    return " ".join(aksansiz(ad).casefold().split())


def etiket_slug(ad):
    """WordPress'in üreteceği kısa adın aynısı: "Yapay Zekâ" -> "yapay-zeka"."""
    return re.sub(r"[^a-z0-9]+", "-", etiket_anahtari(ad)).strip("-")

def metin_listesi(deger, paragraf=False):
    """Yapay zekânın verdiği listeyi temizler.

    Yapay zekâ bazen listeyi gerçek liste yerine '["...", "..."]' biçiminde tek
    bir metin olarak döndürüyor. Bu metin olduğu gibi kullanılırsa program onu
    harf harf dolaşıp her harfi ayrı paragraf yapıyor. Burada metin önce
    listeye çevrilir.
    """
    if isinstance(deger, str):
        metin = deger.strip()
        if metin.startswith("["):
            try:
                deger = json.loads(metin)
            except ValueError:
                deger = [metin.strip("[]")]
        elif paragraf:
            deger = re.split(r"\n+", metin)
        else:
            deger = metin.split(",")
    if not isinstance(deger, (list, tuple)):
        return []
    temiz = []
    for oge in deger:
        if isinstance(oge, (list, tuple)):
            oge = " ".join(str(x) for x in oge)
        oge = re.sub(r"\s+", " ", str(oge)).strip().strip('"').strip()
        if oge:
            temiz.append(oge)
    return temiz



# ------------------------------------------------------------------
# Durum (daha önce görülen haberler)
# ------------------------------------------------------------------

def durum_yukle():
    if DURUM_DOSYASI.exists():
        try:
            return json.loads(DURUM_DOSYASI.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            log("Uyarı: durum dosyası okunamadı, sıfırdan başlanıyor.")
    return {"linkler": {}, "yayinlanan_basliklar": []}


def durum_kaydet(durum):
    simdi = time.time()
    # 14 günden eski linkleri ve 3 günden eski başlıkları temizle
    durum["linkler"] = {k: v for k, v in durum["linkler"].items() if simdi - v < 14 * 86400}
    durum["yayinlanan_basliklar"] = [
        b for b in durum["yayinlanan_basliklar"] if simdi - b["zaman"] < 3 * 86400
    ][-300:]
    hatalar = [(k, v) for k, v in durum.get("hatalar", {}).items() if k not in durum["linkler"]]
    durum["hatalar"] = dict(hatalar[-200:])
    DURUM_DOSYASI.parent.mkdir(parents=True, exist_ok=True)
    DURUM_DOSYASI.write_text(
        json.dumps(durum, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8"
    )


def link_anahtari(link):
    temiz = re.sub(r"[?#].*$", "", link.strip().lower()).rstrip("/")
    return hashlib.sha1(temiz.encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------------
# Metin yardımcıları
# ------------------------------------------------------------------

def html_temizle(metin):
    if not metin:
        return ""
    metin = BeautifulSoup(metin, "html.parser").get_text(" ")
    return re.sub(r"\s+", " ", html.unescape(metin)).strip()


DURAK_KELIMELER = set(
    "the a an and or of to in on for with at by from is are was were be has have "
    "its it this that as new now after over into out up about will can could how why "
    "what when who you your his her their our more first just gets get".split()
)


def kelimeler(metin):
    parcalar = re.findall(r"[a-z0-9çğıöşü]+", metin.lower())
    return {p for p in parcalar if len(p) > 2 and p not in DURAK_KELIMELER}


def benzerlik(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


_ROMA = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ix": "9", "x": "10"}


def ad_parcalari(metin):
    """Oyun adı karşılaştırması için kelimeler: aksansız, küçük harf, VI -> 6."""
    parcalar = re.findall(r"[a-z0-9]+", etiket_anahtari(metin))
    return [_ROMA.get(p, p) for p in parcalar if p not in ("the", "a", "an")]


def ayni_oyun(oyun, baslik):
    """Oyun adının bütün kelimeleri başlıkta geçiyor mu? ("The Elder Scrolls VI" ~ "Elder Scrolls 6'nın")"""
    oyun_k = ad_parcalari(oyun)
    return bool(oyun_k) and set(oyun_k) <= set(ad_parcalari(baslik))


def benzer_kayitlar(haber, kayitlar, oyun=""):
    """Yeni haberle aynı olayı anlatıyor olabilecek son yayınlanmış haberleri bulur.
    Bu sadece bir ön eleme; kesin kararı yapay zekâ verir."""
    yeni = kelimeler(haber["baslik"] + " " + haber.get("ozet", "")[:300])
    adaylar = []
    for k in kayitlar:
        eski = set(k.get("kelimeler") or kelimeler(k.get("kaynak_baslik", "")))
        ortak = len(yeni & eski)
        oran = ortak / min(len(yeni), len(eski)) if yeni and eski else 0.0
        oyun_tutar = bool(oyun) and (k.get("oyun") == etiket_anahtari(oyun) or ayni_oyun(oyun, k["baslik"]))
        if (ortak >= 3 and oran >= 0.3) or oyun_tutar:
            adaylar.append((oran + (1 if oyun_tutar else 0), k))
    adaylar.sort(key=lambda x: -x[0])
    return [k for _, k in adaylar[:8]]


# ------------------------------------------------------------------
# 1. RSS toplama
# ------------------------------------------------------------------

def kaynak_cek(kaynak):
    yanit = requests.get(kaynak["rss"], headers={"User-Agent": TARAYICI}, timeout=ZAMAN_ASIMI)
    yanit.raise_for_status()
    akis = feedparser.parse(yanit.content)
    haberler = []
    for g in akis.entries:
        link = g.get("link") or ""
        baslik = html_temizle(g.get("title", ""))
        if not link or not baslik:
            continue
        zaman_yapi = g.get("published_parsed") or g.get("updated_parsed")
        zaman = calendar.timegm(zaman_yapi) if zaman_yapi else time.time()
        haberler.append({
            "kaynak": kaynak["ad"],
            "baslik": baslik,
            "link": link,
            "ozet": html_temizle(g.get("summary", ""))[:1200],
            "zaman": zaman,
            "rss_gorsel": rss_gorseli(g),
        })
    return haberler


def rss_gorseli(g):
    """RSS kaydındaki görsel adresi (media:content, media:thumbnail, enclosure ya da özetteki ilk <img>)."""
    adaylar = []
    for m in g.get("media_content") or []:
        if m.get("url") and (m.get("medium") in (None, "image") or "image" in (m.get("type") or "")):
            adaylar.append((int(m.get("width") or 0), m["url"]))
    for e in g.get("enclosures") or []:
        if e.get("href") and "image" in (e.get("type") or ""):
            adaylar.append((0, e["href"]))
    for m in g.get("media_thumbnail") or []:
        if m.get("url"):
            adaylar.append((int(m.get("width") or 0) - 1, m["url"]))
    if adaylar:
        return max(adaylar, key=lambda a: a[0])[1]
    ozet = g.get("summary") or ""
    if "<img" in ozet:
        img = BeautifulSoup(ozet, "html.parser").find("img")
        if img and img.get("src", "").startswith("http"):
            return img["src"]
    return ""


def tum_kaynaklar():
    tumu, durum_raporu = [], []
    for k in ayarlar.KAYNAKLAR:
        try:
            h = kaynak_cek(k)
            tumu.extend(h)
            durum_raporu.append((k["ad"], "çalışıyor", len(h)))
        except Exception as e:  # tek kaynak bozuksa diğerleri devam eder
            durum_raporu.append((k["ad"], f"HATA: {type(e).__name__}", 0))
    return tumu, durum_raporu


# ------------------------------------------------------------------
# 2-3. Ön filtre ve tekrar eleme
# ------------------------------------------------------------------

def on_filtre(haberler, durum):
    simdi = time.time()
    sinir = simdi - ayarlar.EN_ESKI_SAAT * 3600
    yasakli = [k.lower() for k in ayarlar.YASAKLI_KELIMELER]
    if not ayarlar.KAPSAM.get("rehber"):
        yasakli += [k.lower() for k in ayarlar.REHBER_KALIPLARI]

    gecenler, elenen = [], 0
    for h in sorted(haberler, key=lambda x: -x["zaman"]):
        anahtar = link_anahtari(h["link"])
        metin = (h["baslik"] + " " + h["ozet"][:300]).lower()
        if h["zaman"] < sinir or anahtar in durum["linkler"]:
            continue
        if any(k in metin for k in yasakli):
            durum["linkler"][anahtar] = simdi
            elenen += 1
            continue
        h["anahtar"] = anahtar
        h["kelimeler"] = kelimeler(h["baslik"])
        # Aynı çalışmada çok benzer İngilizce başlık zaten varsa atla
        if any(benzerlik(h["kelimeler"], g["kelimeler"]) >= 0.6 for g in gecenler):
            durum["linkler"][anahtar] = simdi
            elenen += 1
            continue
        gecenler.append(h)
    log(f"Ön filtre: {elenen} haber anahtar kelime/tekrar nedeniyle elendi, {len(gecenler)} aday kaldı.")
    return kaynaklari_karistir(gecenler)


def kaynaklari_karistir(haberler):
    """Tek bir kaynağın her çalışmayı doldurmaması için sırayla her kaynaktan birer haber al."""
    gruplar = {}
    for h in haberler:
        gruplar.setdefault(h["kaynak"], []).append(h)
    sirali = []
    while any(gruplar.values()):
        for ad in list(gruplar):
            if gruplar[ad]:
                sirali.append(gruplar[ad].pop(0))
    return sirali


# ------------------------------------------------------------------
# 4-5. Makale metni + Claude
# ------------------------------------------------------------------

def sayfa_gorseli(soup, link):
    """Haber sayfasının paylaşım görseli (og:image / twitter:image). Siteler bunu haberin ana görseli olarak verir."""
    for nitelik, ad in (("property", "og:image"), ("name", "og:image"), ("property", "og:image:url"),
                        ("name", "twitter:image"), ("property", "twitter:image"), ("name", "twitter:image:src")):
        etiket = soup.find("meta", attrs={nitelik: ad})
        adres = (etiket.get("content") or "").strip() if etiket else ""
        if adres:
            return urljoin(link, adres)
    return ""


def makale_oku(link):
    """Haber sayfasından paragraf metnini ve ana görselin adresini alır. Alamazsa boş döner."""
    try:
        y = requests.get(link, headers={"User-Agent": TARAYICI}, timeout=ZAMAN_ASIMI)
        y.raise_for_status()
        soup = BeautifulSoup(y.text, "html.parser")
        gorsel = sayfa_gorseli(soup, link)
        for etiket in soup(["script", "style", "nav", "header", "footer", "aside", "form", "figure"]):
            etiket.decompose()
        govde = soup.find("article") or soup.find("main") or soup.body or soup
        paragraflar = [p.get_text(" ", strip=True) for p in govde.find_all("p")]
        paragraflar = [p for p in paragraflar if len(p) > 60]
        return re.sub(r"\s+", " ", "\n".join(paragraflar))[:6000], gorsel
    except Exception:
        return "", ""


GORSEL_TURLERI = {"image/jpeg": "jpg", "image/jpg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif"}
EN_KUCUK_GORSEL = 15 * 1024        # bundan küçükse logo/simge sayılır
EN_BUYUK_GORSEL = 12 * 1024 * 1024


def gorsel_indir(adres, haber_linki):
    """Görseli indirir; (bayt, içerik türü, uzantı) döner. Uygun değilse ValueError verir."""
    y = requests.get(adres, headers={"User-Agent": TARAYICI, "Referer": haber_linki},
                     timeout=ZAMAN_ASIMI, stream=True)
    y.raise_for_status()
    tur = (y.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    veri = b""
    for parca in y.iter_content(65536):
        veri += parca
        if len(veri) > EN_BUYUK_GORSEL:
            raise ValueError("görsel çok büyük")
    if tur not in GORSEL_TURLERI:
        # Bazı sunucular türü yanlış bildirir; dosyanın ilk baytlarından anla
        imzalar = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG": "image/png", b"GIF8": "image/gif"}
        tur = next((t for imza, t in imzalar.items() if veri.startswith(imza)), "")
        if not tur and veri[:4] == b"RIFF" and veri[8:12] == b"WEBP":
            tur = "image/webp"
    if tur not in GORSEL_TURLERI:
        raise ValueError(f"desteklenmeyen görsel türü ({tur or 'bilinmiyor'})")
    if len(veri) < EN_KUCUK_GORSEL:
        raise ValueError("görsel çok küçük")
    return veri, tur, GORSEL_TURLERI[tur]


def dosya_adi(baslik, uzanti):
    tablo = str.maketrans("çğıöşüÇĞİÖŞÜâîû", "cgiosuCGIOSUaiu")
    ad = re.sub(r"[^a-z0-9]+", "-", baslik.translate(tablo).lower()).strip("-")[:60].rstrip("-")
    return f"{ad or 'haber'}.{uzanti}"


def sistem_metni(son_basliklar):
    k = ayarlar.KAPSAM
    kapsam_satirlari = [
        "- Donanım haberleri (ekran kartı, konsol donanımı, oyun ekipmanı): "
        + ("KABUL" if k.get("donanim") else "RED"),
        "- Oyun uyarlaması dizi/film haberleri: " + ("KABUL" if k.get("dizi_film") else "RED"),
        "- İndirim/fırsat yazıları: " + ("KABUL" if k.get("indirim_firsat") else "RED"),
        "- Rehber, ipucu, bölüm çözümü yazıları: " + ("KABUL" if k.get("rehber") else "RED"),
        "- Oyun incelemeleri: " + ("KABUL" if k.get("inceleme") else "RED"),
    ]
    basliklar = "\n".join(f"- {b}" for b in son_basliklar) or "- (henüz yok)"
    etkinlik_satirlari = "\n".join(f"  - {ad}: {aciklama}" for ad, aciklama in etkinlikler().items())
    return f"""Sen mrhksc.com adlı Türkçe oyun haberleri sitesinin editörüsün.
Sana yabancı bir oyun sitesinden bir haber verilecek. İki iş yapacaksın: karar ver ve haberi Türkçe yaz.

KARAR KURALLARI
- Sadece video oyunu dünyasıyla ilgili haberleri kabul et: oyun duyuruları, çıkış tarihleri, güncellemeler,
  fragmanlar, stüdyo ve yayıncı haberleri, platformlar (PC, PlayStation, Xbox, Nintendo, mobil), esports, sektör.
- Genel teknoloji, siyaset, ekonomi, magazin ve oyunla doğrudan ilgisi olmayan her şeyi reddet.
{chr(10).join(kapsam_satirlari)}
- "onem" puanı: 1 = önemsiz/küçük, 2 = az ilgi çeker, 3 = normal haber, 4 = büyük gelişme, 5 = çok büyük olay.
  Söylenti ve doğrulanmamış iddialar en fazla 3 alır.
- Aşağıdaki listede AYNI OLAYI anlatan bir başlık varsa "tekrar": true yap.

KATEGORİ KURALLARI (tek bir kategori seç)
- PlayStation / Xbox / Nintendo: haber o platforma özelse ya da platformun kendisiyle ilgiliyse
  (o platforma özel oyun, konsol donanımı, PS Plus / Game Pass / Switch Online, platformun mağazası,
  sistem güncellemesi, State of Play / Xbox Showcase / Nintendo Direct gibi platform etkinlikleri).
- PC: sadece PC ile ilgiliyse (Steam, PC sürümü, mod, PC sistem gereksinimleri, PC'ye özel oyun).
- Çoklu Platform: birden çok platformda çıkan bir oyunun haberi ve haber tek bir platforma özel değilse.
- Mobil: iOS / Android oyunları. Esports: turnuvalar, takımlar, rekabetçi sahne.
- Indie: bağımsız stüdyoların oyunları (platformdan bağımsız olarak).
- Donanım: platforma özel olmayan donanım ve ekipman (ekran kartı, işlemci, kulaklık, monitör).
- Sektör: şirketler, satın almalar, işten çıkarmalar, satış ve finans rakamları, yönetim değişiklikleri.

HABER TÜRÜ (tek bir tür seç)
- Duyuru: yeni oyun, ürün ya da özellik ilk kez açıklandı.
- Çıkış Tarihi: çıkış tarihi açıklandı ya da değişti.
- Güncelleme: yama, sezon, yeni içerik, mevcut oyuna eklenen şeyler.
- Fragman: haberin merkezinde yeni bir fragman ya da oynanış videosu var.
- İnceleme: oyun incelemesi. Etkinlik: canlı yayın, sunum ya da fuar haberi.
- Söylenti: sızıntı, iddia, doğrulanmamış bilgi.
- Haber: yukarıdakilerin hiçbirine uymuyorsa.

ETKİNLİK
- "etkinlik": haber aşağıdaki etkinliklerden birinde duyurulduysa, gösterildiyse ya da doğrudan o etkinlikle
  ilgiliyse (ödüller, yayın saati, beklentiler) etkinliğin adını yaz. Değilse boş bırak.
- Sadece metinde etkinlik açıkça geçiyorsa seç; tahmin etme.
{etkinlik_satirlari}

OYUN ADI
- "oyun_adi": haberin konusu olan oyunun kısa ve resmi adı (ör. "Final Fantasy XIV", "Grand Theft Auto VI").
  Alt başlık çok uzunsa kısalt (ör. "Power Rangers: Battle for the Grid" kalabilir, ama 40 karakteri geçmesin).
- Haber tek bir oyunla ilgili değilse konunun kısa adını yaz (ör. "Xbox Game Pass", "PlayStation 5", "Steam",
  "Activision"). Bu ad haberin kapak görselinde büyük harflerle görünecek.

SON YAYINLANAN BAŞLIKLAR
{basliklar}

YAZIM KURALLARI
- Haberi tamamen KENDİ CÜMLELERİNLE yaz. Kaynaktaki cümleleri çevirip sırayla dizme; bilgiyi özümse ve yeniden anlat.
- Kaynaktan doğrudan alıntı yapma. Çok gerekliyse en fazla bir kısa alıntı (10 kelimeyi geçmesin).
- Sadece verilen metindeki bilgileri kullan. Tahmin, yorum veya metinde olmayan bilgi ekleme.
- Oyun, şirket, karakter ve ürün adlarını orijinal haliyle bırak (ör. "Grand Theft Auto VI", "Nintendo Switch 2").
- Akıcı, sade, doğal bir Türkçe kullan. Tık tuzağı, abartı, ünlem ve emoji kullanma.
- Başlık en fazla 90 karakter olsun ve haberin özünü söylesin.
- "ozet": 1-2 cümle, en fazla 220 karakter. Haber kartında görünecek.
- "paragraflar": 2 ila 4 kısa paragraf. Toplam 120-250 kelime.
- Tarihleri Türkçe yaz (ör. "15 Mart").

ÇIKTI
Sonucu her zaman haber_karari aracıyla döndür.
Haber reddedilecekse (oyun_haberi false veya tekrar true) baslik, ozet ve paragraflar boş bırakılabilir."""


def haber_turleri():
    return getattr(ayarlar, "HABER_TURLERI", None) or {"Haber": "#B5B1A7"}


# Etkinlik rozetleri. ayarlar.py'de ETKINLIKLER tanımlanırsa o kullanılır.
# Adlar temadaki renk listesiyle aynı olmalı (mrhksc_etkinlik_renkleri).
VARSAYILAN_ETKINLIKLER = {
    "The Game Awards": "Aralık ayındaki ödül töreni ve orada gösterilen duyurular/fragmanlar",
    "Summer Game Fest": "Haziran'daki Summer Game Fest canlı yayını",
    "Gamescom": "Gamescom fuarı ve Opening Night Live",
    "Tokyo Game Show": "Tokyo Game Show fuarı",
    "State of Play": "Sony'nin State of Play yayını",
    "PlayStation Showcase": "Sony'nin PlayStation Showcase yayını",
    "Xbox Games Showcase": "Microsoft'un Haziran'daki Xbox Games Showcase yayını",
    "Xbox Developer Direct": "Microsoft'un Developer Direct yayını",
    "Nintendo Direct": "Nintendo Direct ve Nintendo'nun tüm Direct yayınları (Partner Showcase, Indie World dahil)",
    "PC Gaming Show": "PC Gaming Show yayını",
}


def etkinlikler():
    return getattr(ayarlar, "ETKINLIKLER", None) or VARSAYILAN_ETKINLIKLER


def kategori_rengi(kategori):
    return (getattr(ayarlar, "KATEGORI_RENKLERI", {}) or {}).get(kategori, "#B5B1A7")


def gorsel_modu():
    """'kapak', 'kaynak' ya da 'yok'. Eski ayar dosyalarıyla da çalışır."""
    mod = getattr(ayarlar, "GORSEL", None)
    if mod in ("kapak", "kaynak", "yok"):
        return mod
    return "kaynak" if getattr(ayarlar, "GORSEL_KULLAN", False) else "kapak"


def karar_araci():
    """Claude'un cevabı serbest metin yerine bu forma doldurması, bozuk JSON sorununu ortadan kaldırır."""
    return {
        "name": "haber_karari",
        "description": "Haber hakkındaki kararı ve Türkçe haber metnini kaydeder.",
        "input_schema": {
            "type": "object",
            "properties": {
                "oyun_haberi": {"type": "boolean", "description": "Video oyunu dünyasıyla ilgili mi"},
                "tekrar": {"type": "boolean", "description": "Son yayınlanan başlıklardan biriyle aynı olay mı"},
                "onem": {"type": "integer", "minimum": 1, "maximum": 5},
                "neden": {"type": "string", "description": "Kararın tek cümlelik gerekçesi"},
                "kategori": {"type": "string", "enum": list(ayarlar.KATEGORILER)},
                "tur": {"type": "string", "enum": list(haber_turleri())},
                "oyun_adi": {"type": "string", "description": "Haberin konusu olan oyunun ya da konunun kısa adı, en fazla 40 karakter"},
                "etiketler": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
                "baslik": {"type": "string", "description": "Türkçe başlık, en fazla 90 karakter"},
                "ozet": {"type": "string", "description": "1-2 cümlelik Türkçe özet, en fazla 220 karakter"},
                "paragraflar": {"type": "array", "items": {"type": "string"}, "description": "2-4 kısa Türkçe paragraf"},
                "etkinlik": {"type": "string", "enum": [""] + list(etkinlikler()),
                             "description": "Haber bu etkinliklerden birinde duyurulduysa onun adı, değilse boş"},
            },
            "required": ["oyun_haberi", "tekrar", "onem", "neden", "kategori", "tur", "oyun_adi",
                         "etiketler", "baslik", "ozet", "paragraflar"],
        },
    }


def ayni_olay_mi(istemci, haber, adaylar):
    """Yeni haberi, benzer olabilecek birkaç eski haberle tek tek karşılaştırır.
    80 başlıklık uzun liste yerine kısa ve odaklı bir soru sorulduğu için
    farklı kaynakların aynı haberi çok daha güvenilir yakalanır."""
    if not adaylar:
        return None
    satirlar = []
    simdi = time.time()
    for i, k in enumerate(adaylar, 1):
        saat = max(0, int((simdi - k.get("zaman", simdi)) / 3600))
        satir = f"{i}. {k['baslik']}  ({saat} saat önce yayınlandı)"
        if k.get("kaynak_baslik"):
            satir += f"\n   Kaynak başlığı: {k['kaynak_baslik']}"
        if k.get("ozet"):
            satir += f"\n   Özet: {k['ozet']}"
        satirlar.append(satir)
    soru = (
        f"YENİ HABER\nBaşlık: {haber['baslik']}\nÖzet: {haber.get('ozet', '')[:600]}\n\n"
        "SİTEDE DAHA ÖNCE YAYINLANAN HABERLER\n" + "\n".join(satirlar)
    )
    sistem = (
        "Bir oyun haberleri sitesinde aynı haberin iki kez yayınlanmasını engelliyorsun. "
        "Okuyucu, yeni haberi okuduğunda 'bunu zaten okudum' der mi? Diyorsa AYNI haberdir.\n"
        "AYNI sayılanlar:\n"
        "- Aynı duyuru, aynı yama/güncelleme, aynı etkinlik, aynı sızıntı, aynı açıklama; "
        "farklı site, farklı başlık, farklı ayrıntı ya da farklı açı olsa bile.\n"
        "- Aynı gün ya da birkaç gün içinde aynı oyunun aynı gelişmesi için çıkan ikinci haber "
        "(ör. bir oyunun duyurusu ile aynı gece çıkan 'çıkış penceresi 2027' haberi; bir yamanın "
        "PS5 iyileştirmesini anlatan haber ile aynı yamanın Steam demosunu anlatan haber).\n"
        "- Bir etkinliğin yayın saati, izleme yerleri ve beklentileri hakkındaki ikinci ön haber.\n"
        "FARKLI sayılanlar:\n"
        "- Gerçekten YENİ bir gelişme: önce söylenti sonra resmi duyuru; önce duyuru, haftalar sonra "
        "çıkış tarihi; aynı röportajdan tamamen farklı bir konu.\n"
        "Emin değilsen AYNI say: aynı haberi iki kez yayınlamak, bir haberi kaçırmaktan daha kötü."
    )
    arac = {
        "name": "karsilastirma",
        "description": "Karşılaştırma sonucunu kaydeder.",
        "input_schema": {
            "type": "object",
            "properties": {
                "ayni_olay": {"type": "boolean"},
                "numara": {"type": "integer", "description": "Aynı olaysa listedeki numarası, değilse 0"},
            },
            "required": ["ayni_olay", "numara"],
        },
    }
    yanit = istemci.messages.create(
        model=ayarlar.MODEL, max_tokens=200, system=sistem,
        tools=[arac], tool_choice={"type": "tool", "name": "karsilastirma"},
        messages=[{"role": "user", "content": soru}],
    )
    sonuc = next((b.input for b in yanit.content if getattr(b, "type", "") == "tool_use"), None)
    if not isinstance(sonuc, dict) or not sonuc.get("ayni_olay"):
        return None
    try:
        return adaylar[int(sonuc.get("numara", 1)) - 1]
    except (TypeError, ValueError, IndexError):
        return adaylar[0]


def claude_degerlendir(istemci, haber, govde, son_basliklar):
    kullanici = (
        f"KAYNAK: {haber['kaynak']}\n"
        f"BAŞLIK: {haber['baslik']}\n"
        f"RSS ÖZETİ: {haber['ozet']}\n\n"
        f"HABER METNİ:\n{govde or '(alınamadı, sadece RSS özetini kullan)'}"
    )
    yanit = istemci.messages.create(
        model=ayarlar.MODEL,
        max_tokens=3000,
        system=sistem_metni(son_basliklar),
        tools=[karar_araci()],
        tool_choice={"type": "tool", "name": "haber_karari"},
        messages=[{"role": "user", "content": kullanici}],
    )
    sonuc = next((b.input for b in yanit.content if getattr(b, "type", "") == "tool_use"), None)
    if not isinstance(sonuc, dict):
        raise ValueError(f"Yapay zeka formu doldurmadı (durma nedeni: {yanit.stop_reason})")
    if yanit.stop_reason == "max_tokens":
        raise ValueError("Yanıt uzunluk sınırında kesildi")
    sonuc = dict(sonuc)
    if sonuc.get("kategori") not in ayarlar.KATEGORILER:
        sonuc["kategori"] = "Çoklu Platform" if "Çoklu Platform" in ayarlar.KATEGORILER else ayarlar.KATEGORILER[-1]
    if sonuc.get("tur") not in haber_turleri():
        sonuc["tur"] = "Haber"
    sonuc["oyun_adi"] = re.sub(r"\s+", " ", str(sonuc.get("oyun_adi") or "")).strip()[:60]
    if not sonuc["oyun_adi"]:
        etiketler = sonuc.get("etiketler") or []
        sonuc["oyun_adi"] = str(etiketler[0]) if etiketler else ""
    sonuc["etiketler"] = metin_listesi(sonuc.get("etiketler"))[:4]
    if sonuc.get("etkinlik") not in etkinlikler():
        sonuc["etkinlik"] = ""
    sonuc["paragraflar"] = metin_listesi(sonuc.get("paragraflar"), paragraf=True)
    try:
        sonuc["onem"] = int(sonuc.get("onem", 0))
    except (TypeError, ValueError):
        sonuc["onem"] = 0
    return sonuc


# ------------------------------------------------------------------
# 6. WordPress
# ------------------------------------------------------------------

class WordPress:
    def __init__(self, url, kullanici, sifre):
        self.api = url.rstrip("/") + "/wp-json/wp/v2"
        self.oturum = requests.Session()
        # Site anlık yanıt vermezse bağlantıyı 4 kez, giderek artan aralıklarla (10, 20, 40 sn) yeniden dene.
        # Sadece bağlantı kurulamadığında denenir: istek siteye ulaştıysa tekrar gönderilmez (çift haber olmaz).
        from requests.adapters import HTTPAdapter
        from urllib3.util.retry import Retry
        tekrar = Retry(total=4, connect=4, read=0, status=0, other=0, backoff_factor=5,
                       allowed_methods=None, raise_on_status=False)
        self.oturum.mount("https://", HTTPAdapter(max_retries=tekrar))
        self.oturum.mount("http://", HTTPAdapter(max_retries=tekrar))
        self.oturum.auth = (kullanici, sifre.replace(" ", ""))
        self.oturum.headers["User-Agent"] = TARAYICI
        self.kategori_onbellek = {}
        self.etiket_onbellek = {}

    def _istek(self, yontem, yol, **kw):
        y = self.oturum.request(yontem, self.api + yol, timeout=30, **kw)
        if y.status_code >= 400:
            raise RuntimeError(f"WordPress {y.status_code}: {y.text[:300]}")
        return y.json()

    def baglanti_testi(self):
        ben = self._istek("GET", "/users/me", params={"context": "edit"})
        return ben.get("name", "?")

    def kategorileri_hazirla(self):
        mevcut = self._istek("GET", "/categories", params={"per_page": 100, "hide_empty": "false"})
        for k in mevcut:
            self.kategori_onbellek[html.unescape(k["name"]).lower()] = k["id"]
        for ad in ayarlar.KATEGORILER:
            if ad.lower() not in self.kategori_onbellek:
                yeni = self._istek("POST", "/categories", json={"name": ad})
                self.kategori_onbellek[ad.lower()] = yeni["id"]
                log(f"Kategori oluşturuldu: {ad}")

    def etiket_id(self, ad):
        """Etiketi bulur, yoksa oluşturur.

        "Pokémon" / "Pokemon" veya "Yapay Zekâ" / "Yapay Zeka" gibi yalnızca
        şapka/aksan farkı olan adları aynı etiket sayar; böylece WordPress'te
        "pokemon-2" gibi kopya etiketler açılmaz.
        """
        anahtar = etiket_anahtari(ad)
        if not anahtar:
            return None
        if anahtar in self.etiket_onbellek:
            return self.etiket_onbellek[anahtar]

        def kaydet(etiket_no):
            self.etiket_onbellek[anahtar] = etiket_no
            return etiket_no

        # 1) Kısa adla (slug) doğrudan ara: "pokemon", "yapay-zeka"
        for e in self._istek("GET", "/tags", params={"slug": etiket_slug(ad)}):
            return kaydet(e["id"])
        # 2) Adla ara; hem aksanlı hem aksansız biçimi dene
        aramalar = [ad]
        sade = aksansiz(ad)
        if sade.lower() != ad.lower():
            aramalar.append(sade)
        for arama in aramalar:
            for e in self._istek("GET", "/tags", params={"search": arama, "per_page": 50}):
                if (etiket_anahtari(html.unescape(e["name"])) == anahtar
                        or etiket_anahtari(e.get("slug", "").replace("-", " ")) == anahtar):
                    return kaydet(e["id"])
        # 3) Yoksa oluştur; WordPress "zaten var" derse onun numarasını kullan
        try:
            yeni = self._istek("POST", "/tags", json={"name": ad})
        except RuntimeError as hata:
            eslesme = re.search(r'"term_id"\s*:\s*(\d+)', str(hata))
            if "term_exists" in str(hata) and eslesme:
                return kaydet(int(eslesme.group(1)))
            raise
        return kaydet(yeni["id"])

    def gorsel_yukle(self, veri, tur, ad, baslik, kaynak_adi):
        """Görseli medya kütüphanesine yükler, alt metni ve kaynak notunu ekler; medya numarasını döner."""
        y = self.oturum.post(
            self.api + "/media", data=veri, timeout=90,
            headers={"Content-Type": tur, "Content-Disposition": f'attachment; filename="{ad}"'},
        )
        if y.status_code >= 400:
            raise RuntimeError(f"WordPress medya {y.status_code}: {y.text[:200]}")
        medya_id = y.json()["id"]
        try:
            self._istek("POST", f"/media/{medya_id}", json={
                "title": baslik,
                "alt_text": baslik,
                "caption": f"Görsel: {kaynak_adi}",
            })
        except RuntimeError:
            pass  # görsel yüklendi; açıklama eklenemese de kullanılabilir
        return medya_id

    def medya_sil(self, medya_id):
        try:
            self._istek("DELETE", f"/media/{medya_id}", params={"force": "true"})
        except RuntimeError:
            pass

    def haber_gorseli(self, haber, baslik, *adresler):
        """Haberin görselini indirip yükler; ilk adres olmazsa sıradakini dener.
        Hiçbiri olmazsa None döner ve haber görselsiz gider."""
        if gorsel_modu() != "kaynak":
            return None
        adresler =[a for i, a in enumerate(adresler) if a and a not in adresler[:i]]
        sorun = ""
        for adres in adresler:
            try:
                veri, tur, uzanti = gorsel_indir(adres, haber["link"])
            except Exception as e:
                sorun = str(e)[:100]
                continue
            try:
                return self.gorsel_yukle(veri, tur, dosya_adi(baslik, uzanti), baslik, haber["kaynak"])
            except Exception as e:
                log(f"    (görsel WordPress'e yüklenemedi: {str(e)[:100]})")
                return None
        if sorun:
            log(f"    (görsel eklenemedi: {sorun})")
        return None

    def kapak_yukle(self, oyun_adi, kategori, tur, baslik):
        """Habere özel kapak çizer ve medya kütüphanesine yükler. Sorun çıkarsa None döner."""
        try:
            from kapak import kapak_jpeg
            veri = kapak_jpeg(oyun_adi or baslik, kategori, kategori_rengi(kategori),
                              tur, haber_turleri().get(tur), tohum_metni=baslik)
            y = self.oturum.post(
                self.api + "/media", data=veri, timeout=90,
                headers={"Content-Type": "image/jpeg",
                         "Content-Disposition": f'attachment; filename="{dosya_adi(baslik, "jpg")}"'},
            )
            if y.status_code >= 400:
                raise RuntimeError(f"WordPress medya {y.status_code}: {y.text[:200]}")
            medya_id = y.json()["id"]
            try:
                self._istek("POST", f"/media/{medya_id}", json={"title": baslik, "alt_text": baslik})
            except RuntimeError:
                pass
            return medya_id
        except Exception as e:
            log(f"    (kapak oluşturulamadı: {str(e)[:100]})")
            return None

    def etkinlik_id(self, ad):
        """Temadaki 'Etkinlik' alanında bu adın numarasını bulur, yoksa oluşturur.
        Tema bu alanı henüz tanımıyorsa (eski tema) None döner ve haber rozetsiz gönderilir."""
        if not ad or getattr(self, "etkinlik_yok", False):
            return None
        onbellek = self.__dict__.setdefault("etkinlik_onbellek", {})
        if ad in onbellek:
            return onbellek[ad]
        try:
            for e in self._istek("GET", "/etkinlik", params={"slug": etiket_slug(ad)}):
                onbellek[ad] = e["id"]
                return e["id"]
            try:
                yeni = self._istek("POST", "/etkinlik", json={"name": ad})
                onbellek[ad] = yeni["id"]
            except RuntimeError as hata:
                eslesme = re.search(r'"term_id"\s*:\s*(\d+)', str(hata))
                if not eslesme:
                    raise
                onbellek[ad] = int(eslesme.group(1))
            return onbellek[ad]
        except RuntimeError as hata:
            if "404" in str(hata):
                self.etkinlik_yok = True
                log("  ! Temada 'Etkinlik' alanı yok; etkinlik rozeti için temayı güncelleyin.")
            else:
                log(f"  ! Etkinlik rozeti eklenemedi: {str(hata)[:120]}")
            return None

    def yazi_gonder(self, haber, sonuc, medya_id=None):
        icerik = "\n".join(f"<p>{html.escape(p)}</p>" for p in sonuc["paragraflar"])
        icerik += (
            f'\n<p class="kaynak-notu">Kaynak: <a href="{html.escape(haber["link"])}" '
            f'target="_blank" rel="nofollow noopener">{html.escape(haber["kaynak"])}</a></p>'
        )
        etiketler = []
        for e in sonuc["etiketler"]:
            try:
                no = self.etiket_id(e)
            except RuntimeError:
                continue
            if no and no not in etiketler:
                etiketler.append(no)
        veri = {
            "title": sonuc["baslik"],
            "content": icerik,
            "excerpt": sonuc["ozet"],
            "status": ayarlar.YAYIN_DURUMU,
            "categories": [self.kategori_onbellek[sonuc["kategori"].lower()]],
            "tags": etiketler,
            "meta": {
                "mrhksc_kaynak_adi": haber["kaynak"],
                "mrhksc_kaynak_url": haber["link"],
                "mrhksc_onem": sonuc["onem"],
                "mrhksc_tur": sonuc.get("tur", "Haber"),
                "mrhksc_oyun": sonuc.get("oyun_adi", ""),
            },
        }
        if medya_id:
            veri["featured_media"] = medya_id
        etkinlik_no = self.etkinlik_id(sonuc.get("etkinlik", ""))
        if etkinlik_no:
            veri["etkinlik"] = [etkinlik_no]
        try:
            return self._istek("POST", "/posts", json=veri)
        except RuntimeError as e:
            # Tema henüz güncellenmediyse yeni özel alanlar reddedilebilir: önce onlarsız, sonra hiç meta olmadan dene
            if "meta" not in str(e).lower():
                raise
            for alan in ("mrhksc_tur", "mrhksc_oyun"):
                veri["meta"].pop(alan, None)
            try:
                return self._istek("POST", "/posts", json=veri)
            except RuntimeError as e2:
                if "meta" not in str(e2).lower():
                    raise
                veri.pop("meta")
                return self._istek("POST", "/posts", json=veri)


# ------------------------------------------------------------------
# Ana akış
# ------------------------------------------------------------------

def ortam(ad):
    deger = os.environ.get(ad, "").strip()
    if not deger:
        log(f"HATA: {ad} ayarlanmamış. GitHub > Settings > Secrets and variables > Actions bölümüne ekle.")
        sys.exit(1)
    return deger


def ozet_yaz():
    yol = os.environ.get("GITHUB_STEP_SUMMARY")
    if yol:
        with open(yol, "a", encoding="utf-8") as f:
            f.write("## mrhksc haber hattı\n\n```\n" + "\n".join(GUNLUK) + "\n```\n")


def kaynak_testi():
    _, rapor = tum_kaynaklar()
    log("KAYNAK TESTİ")
    for ad, durum, adet in rapor:
        log(f"  {ad:<20} {durum:<28} {adet} haber")
    ozet_yaz()


def calistir(deneme=False):
    import anthropic

    istemci = anthropic.Anthropic(api_key=ortam("ANTHROPIC_API_KEY"))
    wp = None
    if not deneme:
        wp = WordPress(ortam("WP_URL"), ortam("WP_USER"), ortam("WP_APP_PASSWORD"))
        log(f"WordPress bağlantısı tamam ({wp.baglanti_testi()}). Yayın durumu: {ayarlar.YAYIN_DURUMU}")
        wp.kategorileri_hazirla()

    durum = durum_yukle()
    haberler, rapor = tum_kaynaklar()
    bozuk = [ad for ad, d, _ in rapor if d != "çalışıyor"]
    log(f"{len(ayarlar.KAYNAKLAR) - len(bozuk)} kaynaktan {len(haberler)} haber alındı.")
    if bozuk:
        log("Çalışmayan kaynaklar: " + ", ".join(bozuk))

    adaylar = on_filtre(haberler, durum)
    hedef = ayarlar.CALISMA_BASINA_HABER
    en_fazla_deneme = hedef * 3  # maliyet sınırı
    gonderilen, denenen = 0, 0

    for h in adaylar:
        if gonderilen >= hedef or denenen >= en_fazla_deneme:
            break
        denenen += 1
        kayitlar = durum["yayinlanan_basliklar"]
        son_basliklar = [b["baslik"] for b in kayitlar[-60:]]
        bakilanlar = benzer_kayitlar(h, kayitlar)
        try:
            eslesen = ayni_olay_mi(istemci, h, bakilanlar)
        except Exception as e:
            eslesen = None
            log(f"  ! Tekrar kontrolü yapılamadı: {type(e).__name__}: {str(e)[:100]}")
        if eslesen:
            durum["linkler"][h["anahtar"]] = time.time()
            log(f"  - Tekrar ({h['kaynak']}): {h['baslik'][:60]}  = {eslesen['baslik'][:60]}")
            continue
        govde, sayfa_gorsel = makale_oku(h["link"])
        rss_gorsel = h.get("rss_gorsel", "")
        gorsel_adresi = sayfa_gorsel or rss_gorsel
        try:
            sonuc = claude_degerlendir(istemci, h, govde, son_basliklar)
        except Exception as e:
            hatalar = durum.setdefault("hatalar", {})
            hatalar[h["anahtar"]] = hatalar.get(h["anahtar"], 0) + 1
            if hatalar[h["anahtar"]] >= 2:
                durum["linkler"][h["anahtar"]] = time.time()  # iki kez başarısız oldu, bir daha deneme
                hatalar.pop(h["anahtar"], None)
                sonraki = "atlandı"
            else:
                sonraki = "sonraki çalışmada tekrar denenecek"
            log(f"  ! Yapay zeka hatası, {sonraki}: {h['baslik'][:60]}  ({type(e).__name__}: {str(e)[:120]})")
            continue

        durum["linkler"][h["anahtar"]] = time.time()

        if not sonuc.get("oyun_haberi"):
            log(f"  - Oyun dışı: {h['baslik'][:70]}  ({sonuc.get('neden', '')})")
            continue
        if sonuc.get("tekrar"):
            log(f"  - Tekrar: {h['baslik'][:70]}")
            continue
        # Aynı oyunla ilgili son haberlerle bir kez daha, bu sefer oyun adına göre karşılaştır
        oyun_kayitlari = [k for k in benzer_kayitlar(h, kayitlar, sonuc.get("oyun_adi", ""))
                          if k not in bakilanlar]
        try:
            eslesen = ayni_olay_mi(istemci, h, oyun_kayitlari)
        except Exception as e:
            eslesen = None
            log(f"  ! Tekrar kontrolü yapılamadı: {type(e).__name__}: {str(e)[:100]}")
        if eslesen:
            log(f"  - Tekrar ({h['kaynak']}): {h['baslik'][:60]}  = {eslesen['baslik'][:60]}")
            continue
        if sonuc["onem"] < ayarlar.MIN_ONEM:
            log(f"  - Önemsiz ({sonuc['onem']}/5): {h['baslik'][:70]}")
            continue
        if (not sonuc.get("baslik") or len(sonuc["paragraflar"]) < 2
                or min(len(p) for p in sonuc["paragraflar"]) < 40):
            log(f"  - Eksik metin üretildi, atlandı: {h['baslik'][:70]}")
            continue

        if deneme:
            log(f"\n  + [{sonuc['kategori']} · {sonuc['tur']}{' · ' + sonuc['etkinlik'] if sonuc.get('etkinlik') else ''}] ({sonuc['onem']}/5) {sonuc['baslik']}")
            log(f"    Özet: {sonuc['ozet']}")
            for p in sonuc["paragraflar"]:
                log(f"    {p}")
            log(f"    Etiketler: {', '.join(sonuc['etiketler'])}  |  Kaynak: {h['kaynak']} {h['link']}")
            if gorsel_modu() == "kapak":
                log(f"    Kapak: {sonuc['oyun_adi']}  |  Tür: {sonuc['tur']}\n")
            else:
                log(f"    Görsel: {gorsel_adresi or '(bulunamadı)'}  |  Tür: {sonuc['tur']}\n")
        else:
            mod = gorsel_modu()
            if mod == "kapak":
                medya_id = wp.kapak_yukle(sonuc["oyun_adi"], sonuc["kategori"], sonuc["tur"], sonuc["baslik"])
            elif mod == "kaynak":
                medya_id = wp.haber_gorseli(h, sonuc["baslik"], sayfa_gorsel, rss_gorsel)
            else:
                medya_id = None
            try:
                yazi = wp.yazi_gonder(h, sonuc, medya_id)
                gorsel_notu = "görselli" if medya_id else "görselsiz"
                etkinlik_notu = f" · {sonuc['etkinlik']}" if sonuc.get("etkinlik") else ""
                log(f"  + Gönderildi ({yazi.get('status')}, {gorsel_notu}): [{sonuc['kategori']} · {sonuc['tur']}{etkinlik_notu}] {sonuc['baslik']}")
            except Exception as e:
                log(f"  ! WordPress hatası: {e}")
                if medya_id:
                    wp.medya_sil(medya_id)  # boşta kalan görseli temizle
                durum["linkler"].pop(h["anahtar"], None)  # sonraki çalışmada tekrar dene
                continue

        durum["yayinlanan_basliklar"].append({
            "baslik": sonuc["baslik"],
            "zaman": time.time(),
            "kaynak_baslik": h["baslik"],
            "ozet": sonuc.get("ozet", "")[:220],
            "oyun": etiket_anahtari(sonuc.get("oyun_adi", "")),
            "kelimeler": sorted(kelimeler(h["baslik"] + " " + h.get("ozet", "")[:300])),
        })
        gonderilen += 1

    if not deneme:
        durum_kaydet(durum)
    log(f"Bitti: {denenen} haber değerlendirildi, {gonderilen} haber gönderildi.")
    ozet_yaz()


def gorsel_tamamla(en_fazla=150):
    """Haber hattının daha önce görselsiz gönderdiği haberlere (taslak ve yayında) görsel ekler.
    Kapak modunda kapak çizer, kaynak modunda kaynağın görselini alır. Yapay zeka kullanmaz.
    Elle eklenmiş haberlere ve zaten görseli olan haberlere dokunmaz."""
    mod = gorsel_modu()
    if mod == "yok":
        log("Görsel ayarı 'yok' olduğu için yapılacak bir şey yok.")
        ozet_yaz()
        return
    wp = WordPress(ortam("WP_URL"), ortam("WP_USER"), ortam("WP_APP_PASSWORD"))
    log(f"WordPress bağlantısı tamam ({wp.baglanti_testi()}). Mod: {mod}. Görselsiz haberler aranıyor...")
    kategoriler = {k["id"]: html.unescape(k["name"])
                   for k in wp._istek("GET", "/categories", params={"per_page": 100, "hide_empty": "false"})}
    etiket_adlari = {}

    def etiket_adi(etiket_id):
        if etiket_id not in etiket_adlari:
            try:
                etiket_adlari[etiket_id] = html.unescape(wp._istek("GET", f"/tags/{etiket_id}")["name"])
            except RuntimeError:
                etiket_adlari[etiket_id] = ""
        return etiket_adlari[etiket_id]

    eklenen, bulunamayan, sayfa, bakilan = 0, 0, 1, 0
    while bakilan < en_fazla:
        try:
            yazilar = wp._istek("GET", "/posts", params={
                "status": "publish,draft,pending,future", "context": "edit", "per_page": 50, "page": sayfa,
                "orderby": "date", "order": "desc", "_fields": "id,title,featured_media,meta,categories,tags",
            })
        except RuntimeError as e:
            if "rest_post_invalid_page_number" in str(e):
                break
            raise
        if not yazilar:
            break
        for y in yazilar:
            bakilan += 1
            meta = y.get("meta") if isinstance(y.get("meta"), dict) else {}
            kaynak_url = meta.get("mrhksc_kaynak_url")
            if not kaynak_url or y.get("featured_media"):
                continue
            baslik = html.unescape((y.get("title") or {}).get("raw") or (y.get("title") or {}).get("rendered") or "")
            if mod == "kapak":
                kat_adlari = [kategoriler.get(i, "") for i in y.get("categories") or []]
                kategori = next((k for k in kat_adlari if k in ayarlar.KATEGORILER), None) \
                    or (kat_adlari[0] if kat_adlari else "Çoklu Platform")
                oyun = meta.get("mrhksc_oyun") or next((etiket_adi(t) for t in (y.get("tags") or []) if etiket_adi(t)), "")
                tur = meta.get("mrhksc_tur") or "Haber"
                medya_id = wp.kapak_yukle(oyun or baslik, kategori, tur, baslik)
            else:
                _, adres = makale_oku(kaynak_url)
                haber = {"link": kaynak_url, "kaynak": meta.get("mrhksc_kaynak_adi") or "Kaynak"}
                medya_id = wp.haber_gorseli(haber, baslik, adres)
            if not medya_id:
                bulunamayan += 1
                log(f"  - Görsel eklenemedi: {baslik[:70]}")
                continue
            try:
                wp._istek("POST", f"/posts/{y['id']}", json={"featured_media": medya_id})
                eklenen += 1
                log(f"  + {'Kapak' if mod == 'kapak' else 'Görsel'} eklendi: {baslik[:70]}")
            except RuntimeError as e:
                wp.medya_sil(medya_id)
                log(f"  ! Eklenemedi: {baslik[:60]} ({str(e)[:80]})")
        sayfa += 1
    log(f"Bitti: {bakilan} yazıya bakıldı, {eklenen} habere görsel eklendi, {bulunamayan} haberde eklenemedi.")
    ozet_yaz()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="mrhksc.com oyun haberi hattı")
    ap.add_argument("--deneme", action="store_true", help="WordPress'e göndermeden sonuçları göster")
    ap.add_argument("--kaynak-testi", action="store_true", help="Sadece RSS kaynaklarını kontrol et")
    ap.add_argument("--gorsel-tamamla", action="store_true", help="Görselsiz gönderilmiş haberlere görsel ekle")
    arg = ap.parse_args()
    try:
        if arg.kaynak_testi:
            kaynak_testi()
        elif arg.gorsel_tamamla:
            gorsel_tamamla()
        else:
            calistir(deneme=arg.deneme)
    except (requests.ConnectionError, requests.Timeout) as e:
        log("HATA: Siteye bağlanılamadı (birkaç kez denendi). Site o an yanıt vermiyor olabilir; "
            "bir sonraki çalışmada kendiliğinden tekrar denenir.")
        log(f"Ayrıntı: {str(e)[:200]}")
        ozet_yaz()
        sys.exit(1)
