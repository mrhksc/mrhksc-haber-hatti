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
from pathlib import Path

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
    ][-80:]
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
        })
    return haberler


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

def makale_metni(link):
    """Haber sayfasından paragraf metnini alır. Alamazsa boş döner (RSS özeti kullanılır)."""
    try:
        y = requests.get(link, headers={"User-Agent": TARAYICI}, timeout=ZAMAN_ASIMI)
        y.raise_for_status()
        soup = BeautifulSoup(y.text, "html.parser")
        for etiket in soup(["script", "style", "nav", "header", "footer", "aside", "form", "figure"]):
            etiket.decompose()
        govde = soup.find("article") or soup.find("main") or soup.body or soup
        paragraflar = [p.get_text(" ", strip=True) for p in govde.find_all("p")]
        paragraflar = [p for p in paragraflar if len(p) > 60]
        return re.sub(r"\s+", " ", "\n".join(paragraflar))[:6000]
    except Exception:
        return ""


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
                "etiketler": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
                "baslik": {"type": "string", "description": "Türkçe başlık, en fazla 90 karakter"},
                "ozet": {"type": "string", "description": "1-2 cümlelik Türkçe özet, en fazla 220 karakter"},
                "paragraflar": {"type": "array", "items": {"type": "string"}, "description": "2-4 kısa Türkçe paragraf"},
            },
            "required": ["oyun_haberi", "tekrar", "onem", "neden", "kategori",
                         "etiketler", "baslik", "ozet", "paragraflar"],
        },
    }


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
        sonuc["kategori"] = "Sektör"
    sonuc["etiketler"] = [str(e).strip() for e in (sonuc.get("etiketler") or []) if str(e).strip()][:4]
    sonuc["paragraflar"] = [p.strip() for p in (sonuc.get("paragraflar") or []) if str(p).strip()]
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
        anahtar = ad.lower()
        if anahtar in self.etiket_onbellek:
            return self.etiket_onbellek[anahtar]
        bulunan = self._istek("GET", "/tags", params={"search": ad, "per_page": 20})
        for e in bulunan:
            if html.unescape(e["name"]).lower() == anahtar:
                self.etiket_onbellek[anahtar] = e["id"]
                return e["id"]
        yeni = self._istek("POST", "/tags", json={"name": ad})
        self.etiket_onbellek[anahtar] = yeni["id"]
        return yeni["id"]

    def yazi_gonder(self, haber, sonuc):
        icerik = "\n".join(f"<p>{html.escape(p)}</p>" for p in sonuc["paragraflar"])
        icerik += (
            f'\n<p class="kaynak-notu">Kaynak: <a href="{html.escape(haber["link"])}" '
            f'target="_blank" rel="nofollow noopener">{html.escape(haber["kaynak"])}</a></p>'
        )
        etiketler = []
        for e in sonuc["etiketler"]:
            try:
                etiketler.append(self.etiket_id(e))
            except RuntimeError:
                pass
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
            },
        }
        try:
            return self._istek("POST", "/posts", json=veri)
        except RuntimeError as e:
            # Tema henüz yüklenmediyse özel alanlar reddedilebilir; onlarsız tekrar dene
            if "meta" in str(e).lower():
                veri.pop("meta")
                return self._istek("POST", "/posts", json=veri)
            raise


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
        son_basliklar = [b["baslik"] for b in durum["yayinlanan_basliklar"]]
        try:
            sonuc = claude_degerlendir(istemci, h, makale_metni(h["link"]), son_basliklar)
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
        if sonuc["onem"] < ayarlar.MIN_ONEM:
            log(f"  - Önemsiz ({sonuc['onem']}/5): {h['baslik'][:70]}")
            continue
        if not sonuc.get("baslik") or len(sonuc["paragraflar"]) < 2:
            log(f"  - Eksik metin üretildi, atlandı: {h['baslik'][:70]}")
            continue

        if deneme:
            log(f"\n  + [{sonuc['kategori']}] ({sonuc['onem']}/5) {sonuc['baslik']}")
            log(f"    Özet: {sonuc['ozet']}")
            for p in sonuc["paragraflar"]:
                log(f"    {p}")
            log(f"    Etiketler: {', '.join(sonuc['etiketler'])}  |  Kaynak: {h['kaynak']} {h['link']}\n")
        else:
            try:
                yazi = wp.yazi_gonder(h, sonuc)
                log(f"  + Gönderildi ({yazi.get('status')}): [{sonuc['kategori']}] {sonuc['baslik']}")
            except Exception as e:
                log(f"  ! WordPress hatası: {e}")
                durum["linkler"].pop(h["anahtar"], None)  # sonraki çalışmada tekrar dene
                continue

        durum["yayinlanan_basliklar"].append({"baslik": sonuc["baslik"], "zaman": time.time()})
        gonderilen += 1

    if not deneme:
        durum_kaydet(durum)
    log(f"Bitti: {denenen} haber değerlendirildi, {gonderilen} haber gönderildi.")
    ozet_yaz()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="mrhksc.com oyun haberi hattı")
    ap.add_argument("--deneme", action="store_true", help="WordPress'e göndermeden sonuçları göster")
    ap.add_argument("--kaynak-testi", action="store_true", help="Sadece RSS kaynaklarını kontrol et")
    arg = ap.parse_args()
    if arg.kaynak_testi:
        kaynak_testi()
    else:
        calistir(deneme=arg.deneme)
