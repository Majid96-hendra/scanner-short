# Scanner SHORT Altcoin Pump (Binance Futures)

Cari setup short setelah pump: puncak terbentuk → lower high → candle tolak.
Mode default **CoinGecko saja** (cocok GitHub Actions; Binance API sering 451 dari IP GitHub). Mode `--source binance` opsional untuk level dari klines Binance.

> Bukan nasihat keuangan. Trading futures berisiko tinggi.

## Pakai
```bash
pip install -r requirements.txt
export CG_API_KEY=xxx      # opsional (demo key CoinGecko)
python scanner.py          # scan (CoinGecko saja)
python scanner.py --source binance   # level dari klines Binance (lokal)
python scanner.py -v       # + alasan koin ditolak
python scanner.py --open SOLUSDT   # catat posisi terbuka
python scanner.py --close SOLUSDT
python scanner.py --loss           # catat 1 loss hari ini
```
Parameter ada di `CFG` (atas `scanner.py`): equity, risiko %, leverage, dll.

## GitHub Actions
1. Push repo → Settings → Secrets → tambah `CG_API_KEY` (demo key gratis).
2. Tab Actions → `scan-short` → Run workflow. Jalan otomatis tiap 4 jam.
3. Hasil di Job Summary. Limit posisi/loss tidak tersimpan di Actions (stateless): catat manual.

## Alur
1. CoinGecko: top gainers 24j & 7h → buang rank >600, stablecoin/major, volume kecil, % tidak wajar (glitch).
2. Perp Binance USDT: mode CG pakai `/exchanges/binance_futures/tickers` (buang anomali/stale); mode Binance cocokkan simbol + harga ±15%. Tanpa perp → buang.
3. Chart 7h CoinGecko (candle 4j): pastikan ada leg pump ≥25%.
4. Pada candle itu (mode Binance: 1j): cari puncak, pullback, **lower high**, **candle tolak** (pin bar / bearish engulfing) di zona LH, maks 2 candle terakhir.
5. Tren 90–180 hari pra-pump: skip kalau uptrend sehat (SMA50 > SMA90×1.1 dan harga di atas SMA50).
6. Order book: konfirmasi saja, hanya mode Binance (CG tak punya order book).

## Aturan trade
| Item | Aturan |
|---|---|
| Entry | Hanya setelah tolakan terkonfirmasi (close). Bukan di tengah range / saat naik |
| SL | LH + 0.5×ATR (di atas wick) |
| TP | Fib retrace leg pump 0.382 / 0.618 / 0.786 → 40/40/20 |
| Setelah TP1 | SL ke breakeven |
| R:R | Rata-rata tertimbang ≥ 2R |
| Risiko | Maks 2 posisi, maks 2 loss/hari, lev 5–10x, size dari jarak SL |

## Catatan
- Mode CG: candle 4j gabungan bursa → high/low bisa beda dari chart Binance. Cek ulang sebelum entry.
- Field API CoinGecko belum diuji live di sini; kalau error, kirim lognya.
- Binance Futures API bisa diblokir di beberapa negara/IP.
- Rate limit CoinGecko gratis ketat; scan ±2–3 menit.
- Konektor CoinGecko di Claude terpisah dari script ini; script memanggil API sendiri.
- Heuristik, belum di-backtest. Uji di paper trading dulu.
