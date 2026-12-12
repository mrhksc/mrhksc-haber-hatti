# -*- coding: utf-8 -*-
"""
mrhksc.com otomatik haber hattı - AYARLAR

Bu dosyayı GitHub üzerinden düzenleyebilirsin. Kod bilgisi gerekmez:
sadece tırnak içindeki değerleri ve True/False ayarlarını değiştir.
"""

# ---------------------------------------------------------------
# YAYIN DURUMU
#   "draft"   = haberler TASLAK olarak düşer, sen onaylarsın (başlangıç için önerilen)
#   "publish" = haberler doğrudan YAYINLANIR (tam otomatik)
# ---------------------------------------------------------------
YAYIN_DURUMU = "publish"

# Her çalışmada (30 dakikada bir) en fazla kaç haber işlensin?
# Düşük tutmak API maliyetini ve hata riskini azaltır.
CALISMA_BASINA_HABER = 6

# Bundan daha eski haberler atlanır (saat)
EN_ESKI_SAAT = 24

# Önem puanı (1-5) bunun altındaki haberler yayınlanmaz.
# 1-2: küçük/önemsiz, 3: normal haber, 4-5: büyük gelişme
MIN_ONEM = 3

# ---------------------------------------------------------------
# HABER GÖRSELİ
#   "kapak"  = her habere kendi ürettiğimiz kapak çizilir (telif riski yok, önerilen)
#   "kaynak" = kaynak sitenin görseli kullanılır (telif riski var)
#   "yok"    = haberler görselsiz gider
# ---------------------------------------------------------------
GORSEL = "kapak"

# ---------------------------------------------------------------
# KAPSAM - hangi haber türleri girsin?
# ---------------------------------------------------------------
KAPSAM = {
    "donanim": True,         # Ekran kartı, konsol donanımı, oyun ekipmanı haberleri
    "dizi_film": False,      # Oyun uyarlaması dizi/film haberleri (The Last of Us vb.)
    "indirim_firsat": False, # "X oyunu %50 indirimde" tarzı fırsat yazıları
    "rehber": False,         # "Nasıl yapılır", ipucu, bölüm çözümü yazıları
    "inceleme": True,        # Oyun incelemeleri (özet + puan)
}

# ---------------------------------------------------------------
# KAYNAKLAR - sadece oyun odaklı RSS adresleri
#   Bir kaynağı kapatmak için satırın başına # koy.
#   Yeni kaynak eklemek için aynı formatta bir satır ekle.
# ---------------------------------------------------------------
KAYNAKLAR = [
    {"ad": "IGN",                "rss": "https://feeds.feedburner.com/ign/all"},
    {"ad": "Eurogamer",          "rss": "https://www.eurogamer.net/feed"},
    {"ad": "Rock Paper Shotgun", "rss": "https://www.rockpapershotgun.com/feed"},
    {"ad": "PC Gamer",           "rss": "https://www.pcgamer.com/rss/"},
    {"ad": "VG247",              "rss": "https://www.vg247.com/feed"},
    {"ad": "GamesRadar",         "rss": "https://www.gamesradar.com/rss/"},
    {"ad": "Gematsu",            "rss": "https://www.gematsu.com/feed"},
    {"ad": "Nintendo Life",      "rss": "https://www.nintendolife.com/feeds/latest"},
    {"ad": "Push Square",        "rss": "https://www.pushsquare.com/feeds/latest"},
    {"ad": "Pure Xbox",          "rss": "https://www.purexbox.com/feeds/latest"},
    {"ad": "PlayStation Blog",   "rss": "https://blog.playstation.com/feed/"},
    {"ad": "Xbox Wire",          "rss": "https://news.xbox.com/en-us/feed/"},
    {"ad": "Dexerto",            "rss": "https://www.dexerto.com/feed/"},
]

# ---------------------------------------------------------------
# KATEGORİLER - sitede menüde görünecek kategoriler
#   Yapay zeka her habere bunlardan birini seçer.
#   WordPress'te yoksa otomatik oluşturulur.
# ---------------------------------------------------------------
KATEGORILER = [
    "PC",
    "PlayStation",
    "Xbox",
    "Nintendo",
    "Çoklu Platform",
    "Mobil",
    "Esports",
    "Indie",
    "Donanım",
    "Sektör",
]

# ---------------------------------------------------------------
# RENKLER - kapaklarda ve sitedeki kategori rozetlerinde kullanılır
#   Renk kodunu değiştirmen yeterli (ör. "#2F6FED").
#   Not: temadaki functions.php içinde aynı liste var; değiştirirsen ikisini birlikte değiştir.
# ---------------------------------------------------------------
KATEGORI_RENKLERI = {
    "PlayStation":    "#2F6FED",  # mavi
    "Xbox":           "#2DB24C",  # yeşil
    "Nintendo":       "#E63946",  # kırmızı
    "PC":             "#F5A524",  # kehribar
    "Çoklu Platform": "#ECE8DE",  # kırık beyaz: tek bir platforma ait olmayan oyun haberleri
    "Mobil":          "#9B5CF0",  # mor
    "Esports":        "#E2398A",  # fuşya
    "Indie":          "#17B3A0",  # turkuaz
    "Donanım":        "#8A9AB5",  # çelik gri
    "Sektör":         "#C9A15C",  # kum altını: şirketler, satış, satın alma
}

# Haber türleri: kapakta ve sitede kategori rozetinin yanında, çerçeveli küçük etiket olarak görünür.
# Renkleri bilerek açık ve pastel: platform rengiyle yarışmasınlar.
HABER_TURLERI = {
    "Haber":        "#B5B1A7",  # genel
    "Duyuru":       "#6FD6FF",  # yeni oyun, ürün ya da özellik
    "Çıkış Tarihi": "#FFC857",
    "Güncelleme":   "#B9E769",  # yama, sezon, içerik ekleme
    "Fragman":      "#FF8FB1",
    "İnceleme":     "#C8B6FF",
    "Etkinlik":     "#7EE0C3",  # State of Play, Nintendo Direct, fuarlar
    "Söylenti":     "#FF9F5A",  # doğrulanmamış; etiketi kesik çizgili çizilir
}

# ---------------------------------------------------------------
# YAPAY ZEKA
# ---------------------------------------------------------------
# Hızlı ve ucuz model. Özet kalitesini artırmak istersen
# "claude-sonnet-5-5" yazabilirsin (daha pahalı).
MODEL = "claude-haiku-5-5"

# ---------------------------------------------------------------
# ANAHTAR KELİME ÖN FİLTRESİ (yapay zekaya gitmeden önce ucuz eleme)
#   Başlık/özette bu kelimeler geçiyorsa haber hemen elenir.
# ---------------------------------------------------------------
YASAKLI_KELIMELER = [
    "best deals", "deal:", "deals:", "discount code", "promo code", "coupon",
    "black friday deal", "cyber monday deal", "prime day deal",
    "wordle", "connections hint", "nyt connections", "crossword",
    "horoscope", "sponsored", "giveaway",
]

# Rehber kapalıysa bu kalıplar da elenir
REHBER_KALIPLARI = [
    "how to ", "where to find", "walkthrough", "guide:", " guide", "tier list",
    "best loadout", "codes (", "all codes", "solution", "locations",
]
