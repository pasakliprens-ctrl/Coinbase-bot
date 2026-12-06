# Coinbase çok coinli trend botu

## Ne yapar
Her gün bir kez (00:15 UTC, Türkiye saatiyle 03:15):
1. Coinbase'deki **tüm USD paritelerini** tarar. Günlük işlem hacmi 5 milyon doların altındaki coinleri ve stabil coinleri (USDC, USDT vb.) eler.
2. **Piyasa filtresi:** BTC 50 günlük ortalamasının altındaysa hiçbir coin tutmaz, her şeyi dolarda bekletir. Altcoinler BTC düşerken genelde daha sert düşer.
3. Kendi 50 günlük ortalamasının üstünde olan ve son 30 günde yükselmiş coinlerden **en güçlü 5 tanesini** seçer. Bütçeyi bunlara eşit böler.
4. Elindeki coin ilk 10'da kaldığı sürece satmaz. Böylece gereksiz komisyon ödemez.
5. Hesap zirvesinden %30 düşerse her şeyi satar ve kendini durdurur.

Sadece spot işlem yapar. Kaldıraç ve açığa satış yok. Ayarlar: `--slots`, `--sma`, `--mom`, `--min-volume`, `--budget`, `--max-drawdown`.

## Bilgisayar açık olmadan çalıştırma (GitHub Actions, ücretsiz)
1. GitHub'da **özel (private)** bir repo açın ve bu klasördeki her şeyi oraya yükleyin (`.github` klasörü dahil).
2. Bot her gün kendiliğinden **sanal modda** çalışır ve sonucu `state/paper.json` dosyasına yazar. Elle çalıştırmak için: Actions sekmesi → coinbase-bot → Run workflow.
3. Geçmiş testi gerçek Coinbase verisiyle yapmak için: Actions → backtest → Run workflow. Rapor `reports/` klasörüne yazılır.

Ücret: Private repolarda ayda 2.000 dakika ücretsizdir. Bot günde yaklaşık 2–3 dakika kullanır.

## Gerçek mod (en az birkaç hafta sanal izlemeden açmayın)
Repo → Settings → Secrets and variables → Actions:
- Secrets: `COINBASE_API_KEY`, `COINBASE_API_SECRET`. Coinbase Developer Platform'da oluşturulan anahtar sadece **view + trade** izinli olmalı, **para çekme izni olmamalı**.
- Variables: `BOT_LIVE` = `EVET`. İsteğe bağlı: `BOT_BUDGET` (varsayılan 50), `BOT_QUOTE` (varsayılan USDC), `BOT_SLOTS` (varsayılan 2), `BOT_MIN_VOLUME` (varsayılan 5000000).

`BOT_LIVE` değişkenini silerseniz bot hemen sanal moda döner. Bot sadece kendi aldığı coinleri satar, hesabınızdaki diğer coinlere dokunmaz.

## Bilgisayarda çalıştırma
```
python3 bot.py backtest
python3 bot.py run          # sanal
python3 bot.py status
```

## Bilinmesi gerekenler
- Kazanç garantisi yoktur.
- Çok coinli test sadece bugün listelenen coinleri kapsar. Batmış veya listeden çıkarılmış coinler testte yer almaz, bu yüzden gerçek sonuç testten kötü olabilir.
- Küçük coinlerde fiyat farkı (kayma) ve komisyon daha yüksektir. Coinbase'in en düşük kademesinde işlem başına %0,5–0,9 civarı komisyon ödenir.
