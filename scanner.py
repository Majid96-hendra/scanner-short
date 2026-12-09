#!/usr/bin/env python3
"""Scanner SHORT altcoin pump - Binance Futures.
Data: CoinGecko (gainers + chart 7h) -> level harga dari chart Binance.
Bukan nasihat keuangan."""
import argparse, datetime as dt, json, math, os, time
import requests

CFG = dict(
    MAX_RANK=600, TOP_N=20, MIN_24H=15.0, MIN_7D=40.0, MIN_VOL=2e6,
    MIN_LEG=0.25, TF="1h", BUFFER_ATR=0.5, MIN_RR=2.0,
    FIBS=(0.382, 0.618, 0.786), SIZES=(0.4, 0.4, 0.2),
    EQUITY=1000.0, RISK_PCT=1.0, LEV_MIN=5, LEV_MAX=10,
    MAX_POS=2, MAX_LOSS_DAY=2, MAX_DEV=0.15, FRESH=2, OB_PCT=2.0,
    STATE="state.json",
)
CG = os.getenv("CG_BASE", "https://api.coingecko.com/api/v3")
FAPI = "https://fapi.binance.com"
EXCL = {"BTC", "ETH", "BNB", "USDT", "USDC", "DAI", "FDUSD", "TUSD", "USDE",
        "USDS", "PYUSD", "WBTC", "WETH", "STETH", "WSTETH", "WBETH"}


# ---------- HTTP ----------
def get(url, params=None, headers=None):
    for i in range(4):
        r = requests.get(url, params=params, headers=headers, timeout=20)
        if r.status_code == 429:
            time.sleep(20 * (i + 1))
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("rate limit: " + url)


def cg(path, **p):
    h, k = {}, os.getenv("CG_API_KEY")
    if k:
        h["x-cg-pro-api-key" if "pro-api" in CG else "x-cg-demo-api-key"] = k
    time.sleep(2.5)
    return get(CG + path, p, h)


# ---------- DATA ----------
def candidates():
    rows = []
    for p in (1, 2, 3):
        rows += cg("/coins/markets", vs_currency="usd", order="market_cap_desc",
                   per_page=250, page=p, price_change_percentage="24h,7d")
    ok = []
    for r in rows:
        rk, s = r.get("market_cap_rank"), (r.get("symbol") or "").upper()
        c24 = r.get("price_change_percentage_24h_in_currency")
        c7 = r.get("price_change_percentage_7d_in_currency")
        if not rk or rk > CFG["MAX_RANK"] or s in EXCL:
            continue
        if not r.get("current_price") or (r.get("total_volume") or 0) < CFG["MIN_VOL"]:
            continue
        if c24 is None or c7 is None or c24 > 500 or c7 > 2000:  # glitch
            continue
        ok.append(dict(id=r["id"], sym=s, rank=rk, px=r["current_price"], c24=c24, c7=c7))
    g24 = sorted([x for x in ok if x["c24"] >= CFG["MIN_24H"]], key=lambda x: -x["c24"])[:CFG["TOP_N"]]
    g7 = sorted([x for x in ok if x["c7"] >= CFG["MIN_7D"]], key=lambda x: -x["c7"])[:CFG["TOP_N"]]
    seen, out = set(), []
    for x in g24 + g7:
        if x["id"] not in seen:
            seen.add(x["id"])
            out.append(x)
    return out


def perps():
    info = get(FAPI + "/fapi/v1/exchangeInfo")
    mark = {x["symbol"]: float(x["markPrice"]) for x in get(FAPI + "/fapi/v1/premiumIndex")}
    m = {}
    for s in info["symbols"]:
        if s["contractType"] != "PERPETUAL" or s["status"] != "TRADING" or s["quoteAsset"] != "USDT":
            continue
        b, mult = s["baseAsset"], 1
        for pre, mu in (("1000000", 10 ** 6), ("1000", 1000)):
            if b.startswith(pre):
                b, mult = b[len(pre):], mu
                break
        m.setdefault(b.upper(), []).append((s["symbol"], mult, mark.get(s["symbol"])))
    return m


def match(c, perp):
    """Cocokkan simbol CG -> perp Binance; harga harus dekat (buang glitch/simbol kembar)."""
    for sym, mult, mk in perp.get(c["sym"], []):
        if mk and abs(mk / (c["px"] * mult) - 1) <= CFG["MAX_DEV"]:
            return sym
    return None


def cg_perps():
    """Perp USDT Binance Futures via CoinGecko: {coin_id: simbol}. Buang ticker anomali/stale."""
    m, page = {}, 1
    while page <= 30:
        d = cg("/exchanges/binance_futures/tickers", page=page, depth="false",
               include_exchange_logo="false")
        t = d.get("tickers", [])
        if not t:
            break
        for x in t:
            if x.get("target") != "USDT" or x.get("is_anomaly") or x.get("is_stale"):
                continue
            if "perp" not in str(x.get("contract_type") or "perpetual").lower():
                continue
            if x.get("coin_id"):
                m[x["coin_id"]] = f"{x.get('base')}USDT"
        page += 1
    return m


def cg_ohlc(cid, days=7):
    """Candle 4 jam (CoinGecko, days 2-30). Candle terakhir = berjalan -> dibuang."""
    d = cg(f"/coins/{cid}/ohlc", vs_currency="usd", days=days)
    return [dict(o=k[1], h=k[2], l=k[3], c=k[4]) for k in d][:-1]


def cg_closes(cid):
    d = cg(f"/coins/{cid}/market_chart", vs_currency="usd", days=180, interval="daily")
    return [p[1] for p in d["prices"]][:-1]


def kl(sym, tf, n):
    d = get(FAPI + "/fapi/v1/klines", dict(symbol=sym, interval=tf, limit=n))
    return [dict(o=float(k[1]), h=float(k[2]), l=float(k[3]), c=float(k[4])) for k in d][:-1]  # buang candle berjalan


def glitch(c):
    return any(x["l"] <= 0 or x["h"] / x["l"] > 2 for x in c)


# ---------- ANALISIS ----------
def leg(c):
    hi = max(range(len(c)), key=lambda i: c[i]["h"])
    if hi == 0:
        return None
    lo = min(range(hi), key=lambda i: c[i]["l"])
    return lo, hi, c[hi]["h"] / c[lo]["l"] - 1


def atr(c, n=14):
    tr = [max(x["h"] - x["l"], abs(x["h"] - p["c"]), abs(x["l"] - p["c"])) for p, x in zip(c, c[1:])]
    return sum(tr[-n:]) / max(1, min(n, len(tr)))


def cg_leg(cid):
    d = cg(f"/coins/{cid}/ohlc", vs_currency="usd", days=7)
    c = [dict(o=k[1], h=k[2], l=k[3], c=k[4]) for k in d]
    r = leg(c) if len(c) > 5 else None
    return r[2] if r else 0


def analyze(c):
    r = leg(c)
    if not r:
        return None, "tanpa leg pump"
    lo, hi, pct = r
    if pct < CFG["MIN_LEG"]:
        return None, f"leg {pct * 100:.0f}% kecil"
    n, P, L = len(c), c[hi]["h"], c[lo]["l"]
    if n - 1 - hi < 3:
        return None, "puncak belum terbentuk"
    pl = min(range(hi + 1, n), key=lambda i: c[i]["l"])
    if pl >= n - 1:
        return None, "belum ada pantulan / lower high"
    a = atr(c)
    LH = max(x["h"] for x in c[pl + 1:])
    if LH >= P - 0.25 * a:
        return None, "belum lower high"
    if LH - c[pl]["l"] < a:
        return None, "pantulan terlalu kecil"

    rej = None
    for i in range(n - 1, max(n - 1 - CFG["FRESH"], pl), -1):
        x, p = c[i], c[i - 1]
        rng = x["h"] - x["l"]
        if rng <= 0 or x["h"] < LH - 0.5 * a:  # harus di zona LH
            continue
        wick = (x["h"] - max(x["o"], x["c"])) / rng
        engulf = p["c"] > p["o"] and x["c"] < x["o"] and x["o"] >= p["c"] and x["c"] <= p["o"]
        if wick >= 0.5:
            rej = (i, "pin bar")
            break
        if engulf:
            rej = (i, "bearish engulfing")
            break
    if not rej:
        return None, "belum ada candle tolak (jangan entry)"

    x = c[rej[0]]
    entry = c[-1]["c"]
    if entry >= LH:
        return None, "harga di atas LH / masih naik"
    if entry < x["c"] - a:
        return None, "sudah turun jauh dari tolakan (telat)"

    sl = LH + CFG["BUFFER_ATR"] * a  # di atas wick, bukan tepat di atas high
    risk = sl - entry
    leg_sz = P - L
    tps = [P - f * leg_sz for f in CFG["FIBS"]]
    if tps[0] >= entry:
        return None, "TP1 sudah terlewati"
    rr = sum(w * (entry - t) for w, t in zip(CFG["SIZES"], tps)) / risk
    if rr < CFG["MIN_RR"]:
        return None, f"RR {rr:.1f} < {CFG['MIN_RR']}"
    return dict(entry=entry, sl=sl, tps=tps, rr=rr, peak=P, low=L, lh=LH,
                pattern=rej[1], leg=pct), None


def trend(cl):
    """Tren 90-180 hari SEBELUM pump. Skip kalau uptrend sehat (pump = momentum)."""
    pre = cl[:-7]
    if len(pre) < 90:
        return False, "listing <90 hari"
    s50, s90 = sum(pre[-50:]) / 50, sum(pre[-90:]) / 90
    ch90 = (pre[-1] / pre[-90] - 1) * 100
    ch180 = f"{(pre[-1] / pre[0] - 1) * 100:+.0f}%" if len(pre) >= 150 else "n/a"
    up = s50 > s90 * 1.10 and pre[-1] > s50
    return (not up), f"pra-pump 90h {ch90:+.0f}% | 180h {ch180}" + (" UPTREND" if up else "")


def orderbook(sym, px):
    """Konfirmasi saja: rasio ask/bid dalam +-OB_PCT%. >=1 = ask lebih tebal."""
    d = get(FAPI + "/fapi/v1/depth", dict(symbol=sym, limit=100))
    lim = px * CFG["OB_PCT"] / 100
    b = sum(float(p) * float(q) for p, q in d["bids"] if float(p) >= px - lim)
    a = sum(float(p) * float(q) for p, q in d["asks"] if float(p) <= px + lim)
    return a / b if b else None


def size(entry, sl):
    risk = CFG["EQUITY"] * CFG["RISK_PCT"] / 100
    notional = risk / (sl - entry) * entry
    lev_need = notional / CFG["EQUITY"]
    if lev_need > CFG["LEV_MAX"]:
        notional = CFG["EQUITY"] * CFG["LEV_MAX"]
        risk = notional / entry * (sl - entry)
    lev = min(CFG["LEV_MAX"], max(CFG["LEV_MIN"], math.ceil(lev_need)))
    sl_pct = (sl / entry - 1) * 100
    if sl_pct * lev > 60:  # likuidasi terlalu dekat dengan SL
        return None
    return dict(qty=notional / entry, notional=notional, lev=lev,
                margin=notional / lev, risk=risk, sl_pct=sl_pct)


# ---------- STATE ----------
def load():
    try:
        return json.load(open(CFG["STATE"]))
    except Exception:
        return {"open": [], "loss": {}}


def save(s):
    json.dump(s, open(CFG["STATE"], "w"), indent=1)


def tg(text):
    """Kirim ke Telegram (butuh env TG_TOKEN + TG_CHAT_ID). Gagal kirim tidak menghentikan scan."""
    tok, chat = os.getenv("TG_TOKEN"), os.getenv("TG_CHAT_ID")
    if not tok or not chat:
        print("(Telegram belum diset)")
        return
    try:
        requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                      data=dict(chat_id=chat, text=text[:4000]), timeout=15).raise_for_status()
        print("Telegram terkirim.")
    except Exception as e:
        print("Telegram gagal:", e)


def fp(x):
    return f"{x:.6g}"


# ---------- MAIN ----------
def main():
    ap = argparse.ArgumentParser(description="Scanner SHORT altcoin pump (Binance Futures)")
    ap.add_argument("--open", metavar="SYM", help="catat posisi terbuka")
    ap.add_argument("--close", metavar="SYM", help="hapus posisi")
    ap.add_argument("--loss", action="store_true", help="catat 1 loss hari ini")
    ap.add_argument("-v", "--verbose", action="store_true", help="tampilkan alasan koin ditolak")
    ap.add_argument("--source", choices=["cg", "binance"], default=os.getenv("SCAN_SOURCE", "cg"),
                    help="cg = CoinGecko saja (default, cocok GitHub Actions); binance = klines Binance")
    ap.add_argument("--test-tg", action="store_true", help="kirim pesan tes ke Telegram")
    a = ap.parse_args()

    if a.test_tg:
        tg("✅ Tes scanner-short: Telegram nyambung."); return
    st = load()
    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    if a.open:
        st["open"].append(a.open.upper()); save(st); print("open:", st["open"]); return
    if a.close:
        st["open"] = [x for x in st["open"] if x != a.close.upper()]; save(st); print("open:", st["open"]); return
    if a.loss:
        st["loss"][today] = st["loss"].get(today, 0) + 1; save(st); print("loss hari ini:", st["loss"][today]); return

    if st["loss"].get(today, 0) >= CFG["MAX_LOSS_DAY"]:
        print(f"STOP: sudah {CFG['MAX_LOSS_DAY']} loss hari ini."); return
    slots = CFG["MAX_POS"] - len(st["open"])
    if slots <= 0:
        print(f"STOP: {CFG['MAX_POS']} posisi sudah terbuka {st['open']}."); return

    cands = candidates()
    use_cg = a.source == "cg"
    perp = cg_perps() if use_cg else perps()
    print(f"sumber: {a.source} | gainers kandidat: {len(cands)} | slot: {slots}")
    hits, skip = [], []
    for c in cands:
        if use_cg:
            sym = perp.get(c["id"])
            if not sym:
                skip.append((c["sym"], "tanpa perp Binance / ticker anomali")); continue
        else:
            sym = match(c, perp)
            if not sym:
                skip.append((c["sym"], "tanpa perp / harga beda (glitch)")); continue
        if sym in st["open"]:
            continue
        try:
            if use_cg:
                k = cg_ohlc(c["id"], 7)
                if len(k) < 30 or glitch(k):
                    skip.append((sym, "data chart CG kurang/glitch")); continue
            else:
                if cg_leg(c["id"]) < CFG["MIN_LEG"]:
                    skip.append((sym, "chart CG 7h: tak ada leg pump")); continue
                k = kl(sym, CFG["TF"], 168)
                if len(k) < 100 or glitch(k):
                    skip.append((sym, "data chart glitch")); continue
            s, why = analyze(k)
            if not s:
                skip.append((sym, why)); continue
            ok, tl = trend(cg_closes(c["id"]) if use_cg else [x["c"] for x in kl(sym, "1d", 181)][:-1])
            if not ok:
                skip.append((sym, "tren: " + tl)); continue
            sz = size(s["entry"], s["sl"])
            if not sz:
                skip.append((sym, "SL terlalu jauh utk leverage")); continue
            ob = None if use_cg else orderbook(sym, s["entry"])
            hits.append((sym, c, s, sz, tl, ob))
        except Exception as e:
            skip.append((sym, f"error: {e}"))

    hits.sort(key=lambda h: -h[2]["rr"])
    if not hits:
        print("\nTIDAK ADA SETUP.")
    for sym, c, s, sz, tl, ob in hits:
        t = s["tps"]
        obs = "n/a (mode CG)" if ob is None else f"ask/bid {ob:.2f} ({'konfirmasi' if ob >= 1 else 'TIDAK konfirmasi'})"
        print(f"\nSHORT {sym} | rank {c['rank']} | {c['c24']:+.0f}% 24j / {c['c7']:+.0f}% 7h")
        print(f"  Entry {fp(s['entry'])} | SL {fp(s['sl'])} (+{sz['sl_pct']:.1f}%) | RR {s['rr']:.1f}R")
        print(f"  TP1 {fp(t[0])} (40%) | TP2 {fp(t[1])} (40%) | TP3 {fp(t[2])} (20%) | SL->BE setelah TP1")
        print(f"  Qty {sz['qty']:.4g} | notional ${sz['notional']:.0f} | lev {sz['lev']}x | risiko ${sz['risk']:.1f}")
        print(f"  Puncak {fp(s['peak'])} | LH {fp(s['lh'])} | tolak: {s['pattern']} | leg +{s['leg'] * 100:.0f}%")
        print(f"  Tren: {tl} | OB: {obs}")
    if len(hits) > slots:
        print(f"\nCatatan: maks {slots} posisi, ambil RR terbaik.")
    if a.verbose:
        print("\nDitolak:")
        for s_, w in skip:
            print(f"  {s_}: {w}")
    print("\nBukan nasihat keuangan. " + ("Level dari candle 4j CoinGecko (gabungan bursa): " if use_cg else "") + "cek ulang high/low di chart Binance Futures sebelum entry.")

    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    if hits:
        parts = [f"🔻 {len(hits)} setup SHORT | {now}"]
        for sym, c, s, sz, tl, ob in hits:
            t = s["tps"]
            obs = "n/a" if ob is None else f"ask/bid {ob:.2f}"
            parts.append(
                f"\n{sym} | rank {c['rank']} | {c['c24']:+.0f}% 24j / {c['c7']:+.0f}% 7h\n"
                f"Entry {fp(s['entry'])} | SL {fp(s['sl'])} (+{sz['sl_pct']:.1f}%) | RR {s['rr']:.1f}R\n"
                f"TP1 {fp(t[0])} (40%) | TP2 {fp(t[1])} (40%) | TP3 {fp(t[2])} (20%)\n"
                f"SL->BE setelah TP1 | lev {sz['lev']}x | risiko ${sz['risk']:.1f}\n"
                f"Tolak: {s['pattern']} | LH {fp(s['lh'])} | OB: {obs}")
        parts.append("\nBukan nasihat keuangan. Cek ulang high/low di chart Binance Futures.")
        tg("\n".join(parts))
    elif os.getenv("TG_HEARTBEAT", "1") == "1":
        tg(f"✅ Scanner jalan | {now}\nKandidat gainers: {len(cands)} | Tidak ada setup.")


if __name__ == "__main__":
    main()
