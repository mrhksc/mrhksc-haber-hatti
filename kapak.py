# -*- coding: utf-8 -*-
"""
mrhksc.com kapak görseli üretici.

Her haber için 1200x675 bir kapak çizer: kategori renginde desen, kategori ve haber türü
etiketi, büyük oyun adı ve site imzası. Görselin tamamı burada üretilir; yazı tipleri
(DM Sans, DM Mono) açık lisanslıdır (font/OFL.txt). Dışarıdan hiçbir görsel kullanılmaz.

    kapak_ciz(oyun_adi, kategori, kategori_rengi, tur=None, tur_rengi=None, tohum_metni="") -> PIL.Image
"""

import hashlib
import io
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

KLASOR = Path(__file__).resolve().parent
FONT = KLASOR / "font" / "DMSans.ttf"
MONO = KLASOR / "font" / "DMMono-Medium.ttf"

G, Y = 1200, 675
KENAR = 72
ZEMIN = (19, 19, 18)
YAZI = (240, 238, 232)
SOLUK = (150, 147, 138)
VARSAYILAN_RENK = "#B5B1A7"


def renk_coz(hex_kod):
    h = (hex_kod or VARSAYILAN_RENK).lstrip("#")
    if len(h) != 6:
        h = VARSAYILAN_RENK.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def parlaklik(renk):
    def kanal(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (kanal(c) for c in renk)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ustune_yazi_rengi(renk):
    """Renkli zemin üzerinde okunacak yazı rengi: koyu ya da açık, hangisi daha zıtsa."""
    l = parlaklik(renk)
    koyu = (l + 0.05) / (parlaklik(ZEMIN) + 0.05)
    acik = (parlaklik((255, 255, 255)) + 0.05) / (l + 0.05)
    return ZEMIN if koyu >= acik else (255, 255, 255)


INGILIZCE = {"playstation", "nintendo", "xbox", "pc", "indie", "esports", "switch", "steam"}


def tr_buyuk(metin):
    """Büyük harfe çevirir: Türkçe kelimelerde i→İ, marka adlarında (PlayStation, Nintendo) İngilizce kural."""
    kelimeler = []
    for k in metin.split(" "):
        if k.lower() in INGILIZCE:
            kelimeler.append(k.upper())
        else:
            kelimeler.append(k.replace("i", "İ").replace("ı", "I").upper())
    return " ".join(kelimeler)


def yazi_tipi(boyut, agirlik=500):
    f = ImageFont.truetype(str(FONT), boyut)
    try:
        f.set_variation_by_axes([max(9, min(40, boyut / 2)), agirlik])
    except Exception:
        pass
    return f


def sar(metin, font, genislik, ciz):
    satirlar, satir = [], ""
    for kelime in metin.split():
        deneme = f"{satir} {kelime}".strip()
        if ciz.textlength(deneme, font=font) <= genislik or not satir:
            satir = deneme
        else:
            satirlar.append(satir)
            satir = kelime
    if satir:
        satirlar.append(satir)
    return satirlar


def sigdir(metin, genislik, en_fazla_satir, buyuk, kucuk, agirlik, ciz, adim=4):
    """Metni en büyük boyutta, en fazla N satıra sığdırır; sığmazsa son satırı kısaltır."""
    boyut = buyuk
    while boyut >= kucuk:
        f = yazi_tipi(boyut, agirlik)
        satirlar = sar(metin, f, genislik, ciz)
        if len(satirlar) <= en_fazla_satir and all(ciz.textlength(s, font=f) <= genislik for s in satirlar):
            return f, satirlar, boyut
        boyut -= adim
    f = yazi_tipi(kucuk, agirlik)
    satirlar = sar(metin, f, genislik, ciz)
    if len(satirlar) > en_fazla_satir:
        satirlar = satirlar[:en_fazla_satir]
        while ciz.textlength(satirlar[-1] + "…", font=f) > genislik and " " in satirlar[-1]:
            satirlar[-1] = satirlar[-1].rsplit(" ", 1)[0]
        satirlar[-1] += "…"
    return f, satirlar, kucuk


def desen(img, renk, tohum):
    """Sağ tarafa kategori renginde, habere göre değişen geometrik bir desen çizer."""
    r = random.Random(tohum)
    bos = (0, 0, 0, 0)

    cap = r.randint(520, 700)
    cx = G - r.randint(60, 220)
    cy = r.choice([r.randint(-80, 120), r.randint(Y - 120, Y + 80)])
    kutu = (cx - cap // 2, cy - cap // 2, cx + cap // 2, cy + cap // 2)

    katman = Image.new("RGBA", (G, Y), bos)
    c = ImageDraw.Draw(katman)
    c.ellipse(kutu, fill=renk + (255,))
    aci = math.radians(r.choice([30, 45, 60, -30, -45]))
    aralik = r.choice([18, 22, 26])
    dx, dy = math.cos(aci), math.sin(aci)
    for k in range(-60, 60):
        ox, oy = cx + k * aralik * -dy, cy + k * aralik * dx
        c.line((ox - dx * 900, oy - dy * 900, ox + dx * 900, oy + dy * 900), fill=ZEMIN + (255,), width=4)
    maske = Image.new("L", (G, Y), 0)
    ImageDraw.Draw(maske).ellipse(kutu, fill=255)
    daire = Image.composite(katman, Image.new("RGBA", (G, Y), bos), maske)

    halka = Image.new("RGBA", (G, Y), bos)
    hr = cap // 2 + r.randint(40, 70)
    ImageDraw.Draw(halka).ellipse((cx - hr, cy - hr, cx + hr, cy + hr), outline=renk + (110,), width=3)

    noktalar = Image.new("RGBA", (G, Y), bos)
    nc = ImageDraw.Draw(noktalar)
    nx0, ny0 = r.randint(560, 760), r.choice([60, Y - 220])
    nokta_rengi = tuple(round(ZEMIN[i] * 0.65 + YAZI[i] * 0.35) for i in range(3))
    for i in range(6):
        for j in range(5):
            x, y = nx0 + i * 26, ny0 + j * 26
            nc.ellipse((x - 3, y - 3, x + 3, y + 3), fill=nokta_rengi + (255,))

    img.alpha_composite(halka)
    img.alpha_composite(noktalar)
    img.alpha_composite(daire)

    # Yazının okunması için sol taraf her zaman sakin kalsın
    sol = Image.new("RGBA", (G, Y), bos)
    sd = ImageDraw.Draw(sol)
    for x in range(0, 760):
        a = 255 if x < 600 else int(255 * (1 - (x - 600) / 160))
        sd.line((x, 0, x, Y), fill=ZEMIN + (a,))
    img.alpha_composite(sol)


def kesik_cerceve(ciz, kutu, renk, cizgi=14, bosluk=9, kalinlik=2):
    x0, y0, x1, y1 = kutu
    for (ax, ay, bx, by) in ((x0, y0, x1, y0), (x0, y1, x1, y1), (x0, y0, x0, y1), (x1, y0, x1, y1)):
        uzunluk = math.hypot(bx - ax, by - ay)
        t = 0
        while t < uzunluk:
            t2 = min(t + cizgi, uzunluk)
            ciz.line((ax + (bx - ax) * t / uzunluk, ay + (by - ay) * t / uzunluk,
                      ax + (bx - ax) * t2 / uzunluk, ay + (by - ay) * t2 / uzunluk), fill=renk, width=kalinlik)
            t = t2 + bosluk


def etiket(ciz, x, y, metin, renk, dolu=True, kesik=False):
    f = ImageFont.truetype(str(MONO), 22)
    metin = tr_buyuk(metin)
    w = ciz.textlength(metin, font=f)
    kutu = (x, y, x + w + 28, y + 42)
    if dolu:
        ciz.rounded_rectangle(kutu, radius=6, fill=renk)
        ciz.text((x + 14, y + 21), metin, font=f, fill=ustune_yazi_rengi(renk), anchor="lm")
    else:
        if kesik:
            kesik_cerceve(ciz, kutu, renk)
        else:
            ciz.rounded_rectangle(kutu, radius=6, outline=renk, width=2)
        ciz.text((x + 14, y + 21), metin, font=f, fill=renk, anchor="lm")
    return kutu[2]


def kapak_ciz(oyun_adi, kategori, kategori_rengi, tur=None, tur_rengi=None, tohum_metni=""):
    renk = renk_coz(kategori_rengi)
    tohum = int(hashlib.sha1((tohum_metni or oyun_adi).encode("utf-8")).hexdigest()[:8], 16)

    img = Image.new("RGBA", (G, Y), ZEMIN + (255,))
    desen(img, renk, tohum)
    ciz = ImageDraw.Draw(img)

    x = etiket(ciz, KENAR, KENAR, kategori, renk)
    if tur and tur != "Haber":
        etiket(ciz, x + 12, KENAR, tur, renk_coz(tur_rengi), dolu=False, kesik=(tur == "Söylenti"))

    f, satirlar, boyut = sigdir(oyun_adi, 640, 3, 128, 64, 700, ciz)
    satir_y = boyut * 1.02
    y0 = (Y - satir_y * len(satirlar)) / 2 + boyut * 0.78 + 10
    for i, s in enumerate(satirlar):
        ciz.text((KENAR - 4, y0 + i * satir_y), s, font=f, fill=YAZI, anchor="ls")

    f1, f2 = yazi_tipi(30, 600), yazi_tipi(30, 300)
    ciz.text((KENAR, Y - KENAR + 4), "mrhksc", font=f1, fill=YAZI, anchor="ls")
    ciz.text((KENAR + ciz.textlength("mrhksc", font=f1), Y - KENAR + 4), ".com", font=f2, fill=SOLUK, anchor="ls")
    return img.convert("RGB")


def kapak_jpeg(*args, **kwargs):
    """Kapağı JPEG baytları olarak döndürür (WordPress'e yüklemek için)."""
    tampon = io.BytesIO()
    kapak_ciz(*args, **kwargs).save(tampon, "JPEG", quality=88, optimize=True, progressive=True)
    return tampon.getvalue()
