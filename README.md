# mrhksc haber hattı

mrhksc.com için otomatik oyun haberi hattı. Her 30 dakikada bir:

1. Oyun sitelerinin RSS akışlarından yeni haberleri alır
2. İndirim, rehber, bulmaca gibi gereksiz yazıları anahtar kelimeyle eler
3. Claude'a sorar: oyun haberi mi, önemli mi, daha önce yayınlandı mı?
4. Geçen haberler için kendi cümleleriyle kısa bir Türkçe haber yazdırır
5. Habere özel bir kapak görseli çizer (kategori rengi, haber türü, oyun adı)
6. WordPress'e taslak (ya da doğrudan yayın) olarak gönderir

## Dosyalar

| Dosya | Ne işe yarar |
|---|---|
| `ayarlar.py` | Tüm ayarlar: kaynaklar, kategoriler, taslak/yayın, haber sayısı. **Sadece bu dosyayı düzenlemen yeterli.** |
| `haber_hatti.py` | Ana program |
| `kapak.py` | Kapak görseli çizen kısım |
| `font/` | Kapaklarda kullanılan yazı tipleri (DM Sans, DM Mono; açık lisans) |
| `data/gorulen.json` | Daha önce işlenen haberlerin kaydı (otomatik güncellenir, elle dokunma) |
| `.github/workflows/haber.yml` | 30 dakikada bir çalıştıran zamanlayıcı |

## Gerekli gizli ayarlar (Settings > Secrets and variables > Actions)

| Ad | Değer |
|---|---|
| `ANTHROPIC_API_KEY` | Anthropic Console'dan alınan API anahtarı |
| `WP_URL` | `https://mrhksc.com` |
| `WP_USER` | WordPress kullanıcı adın |
| `WP_APP_PASSWORD` | WordPress'te oluşturduğun uygulama şifresi |

## Elle çalıştırma

GitHub'da **Actions > Haber hattı > Run workflow** ile üç modda çalıştırabilirsin:

- **normal**: her zamanki çalışma
- **deneme**: WordPress'e göndermez, üretilen haberleri sadece çalışma özetinde gösterir
- **kaynak-testi**: hangi RSS kaynağının çalışıp çalışmadığını listeler (yapay zeka kullanmaz, ücretsiz)
- **gorsel-tamamla**: daha önce görselsiz gönderilmiş otomatik haberlere kapak ekler (yapay zeka kullanmaz, ücretsiz)

## Tam otomatik yayına geçmek

`ayarlar.py` içinde `YAYIN_DURUMU = "draft"` satırını `YAYIN_DURUMU = "publish"` yap ve kaydet.

## Renkler

Kategori ve haber türü renkleri `ayarlar.py` içindeki `KATEGORI_RENKLERI` ve `HABER_TURLERI` bölümlerinde.
Sitedeki rozetler için aynı liste temanın `functions.php` dosyasında da var; bir rengi değiştirirsen ikisini birlikte değiştir.
