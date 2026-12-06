#!/usr/bin/env python3
"""
Coinbase trend takip botu (SMA trend stratejisi, sadece spot, kaldıraç yok).

Kural: Günlük kapanış N günlük ortalamanın (SMA) üstündeyse coin tut, altındaysa nakitte (USD) bekle.
Karar günde bir kez, günlük mum kapandıktan sonra verilir.

Modlar:
  python bot.py backtest --product BTC-USD           # Coinbase verisiyle geçmiş testi
  python bot.py run --product BTC-USD                # SANAL işlem (varsayılan, gerçek emir YOK)
  python bot.py run --product BTC-USD --live         # GERÇEK emir (ek onay ve API anahtarı gerekir)
  python bot.py status                               # sanal/gerçek durum özeti

Gerçek mod için ŞUNLARIN HEPSİ gerekir:
  --live bayrağı, ortam değişkeni CB_LIVE_CONFIRM=EVET,
  COINBASE_API_KEY ve COINBASE_API_SECRET (sadece "trade" + "view" izinli, ÇEKİM İZNİ OLMAYAN anahtar),
  pip install coinbase-advanced-py
"""
import argparse, json, math, os, sys, time, uuid, datetime as dt
import urllib.request, urllib.parse

PUBLIC = "https://api.coinbase.com/api/v3/brokerage/market/products/{p}/candles"
STATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state")

# ---------------------------------------------------------------- veri
def fetch_daily(product, days=400):
    """Coinbase public günlük mumları (kimlik doğrulama gerekmez). [(ts, open, high, low, close)] eski->yeni."""
    end = int(time.time()); out = {}
    start_all = end - days * 86400
    cur_end = end
    while cur_end > start_all:
        cur_start = max(start_all, cur_end - 300 * 86400)
        q = urllib.parse.urlencode({"start": cur_start, "end": cur_end, "granularity": "ONE_DAY", "limit": 350})
        req = urllib.request.Request(PUBLIC.format(p=product) + "?" + q, headers={"User-Agent": "trend-bot"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
        for c in data.get("candles", []):
            out[int(c["start"])] = (int(c["start"]), float(c["open"]), float(c["high"]), float(c["low"]), float(c["close"]))
        cur_end = cur_start
        time.sleep(0.2)
    rows = sorted(out.values())
    # Bugünün (henüz kapanmamış) mumunu at: karar sadece kapanmış mumla verilir
    today0 = (end // 86400) * 86400
    return [r for r in rows if r[0] < today0]

def sma(vals, n):
    return sum(vals[-n:]) / n if len(vals) >= n else None

# ---------------------------------------------------------------- strateji
def signal(closes, n):
    m = sma(closes, n)
    if m is None:
        return None
    return 1 if closes[-1] > m else 0

def backtest(rows, n, fee):
    closes = [r[4] for r in rows]
    eq, pos, trades, peak, maxdd = 1.0, 0, 0, 1.0, 0.0
    curve = []
    for i in range(1, len(closes)):
        if pos:
            eq *= closes[i] / closes[i - 1]
        s = signal(closes[: i + 1], n)
        if s is not None and s != pos:
            eq *= 1 - fee; pos = s; trades += 1
        peak = max(peak, eq); maxdd = min(maxdd, eq / peak - 1)
        curve.append(eq)
    bh = closes[-1] / closes[n] if len(closes) > n else float("nan")
    return dict(son_deger=eq, al_tut=bh, islem=trades, max_dusus=maxdd)

# ---------------------------------------------------------------- durum
def state_path(product, live):
    os.makedirs(STATE_DIR, exist_ok=True)
    return os.path.join(STATE_DIR, f"{product}{'_LIVE' if live else '_paper'}.json")

def load_state(path, budget):
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return dict(usd=budget, coin=0.0, start_equity=budget, peak_equity=budget, halted=False, log=[])

def save_state(path, st):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f, indent=2)
    os.replace(tmp, path)

def log(st, msg):
    line = f"{dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')} {msg}"
    print(line); st["log"] = (st.get("log", []) + [line])[-500:]

# ---------------------------------------------------------------- gerçek emir
class LiveBroker:
    def __init__(self, product, max_usd):
        if os.environ.get("CB_LIVE_CONFIRM") != "EVET":
            sys.exit("Gerçek mod için CB_LIVE_CONFIRM=EVET ortam değişkeni gerekli. Çıkılıyor.")
        if not (os.environ.get("COINBASE_API_KEY") and os.environ.get("COINBASE_API_SECRET")):
            sys.exit("COINBASE_API_KEY / COINBASE_API_SECRET ortam değişkenleri yok. Çıkılıyor.")
        from coinbase.rest import RESTClient  # pip install coinbase-advanced-py
        self.c = RESTClient()
        self.product, self.max_usd = product, max_usd
        self.base, self.quote = product.split("-")

    def balances(self):
        bal = {}
        cursor = None
        while True:
            r = self.c.get_accounts(limit=250, cursor=cursor).to_dict()
            for a in r.get("accounts", []):
                bal[a["currency"]] = float(a["available_balance"]["value"])
            if not r.get("has_next"):
                break
            cursor = r.get("cursor")
        return bal.get(self.quote, 0.0), bal.get(self.base, 0.0)

    def buy(self, usd):
        usd = min(usd, self.max_usd)
        r = self.c.market_order_buy(client_order_id=str(uuid.uuid4()), product_id=self.product, quote_size=f"{usd:.2f}")
        return r.to_dict()

    def sell(self, coin):
        p = self.c.get_product(self.product).to_dict()
        inc = float(p.get("base_increment", "0.00000001"))
        size = math.floor(coin / inc) * inc
        dec = max(0, -int(math.floor(math.log10(inc))))
        r = self.c.market_order_sell(client_order_id=str(uuid.uuid4()), product_id=self.product, base_size=f"{size:.{dec}f}")
        return r.to_dict()

# ---------------------------------------------------------------- tek adım
def step(a):
    rows = fetch_daily(a.product, days=a.sma + 30)
    closes = [r[4] for r in rows]
    price = closes[-1]
    sig = signal(closes, a.sma)
    path = state_path(a.product, a.live)
    st = load_state(path, a.budget)
    broker = LiveBroker(a.product, a.budget) if a.live else None
    if broker:
        usd_av, coin_av = broker.balances()
        st["usd"], st["coin"] = min(usd_av, a.budget), coin_av

    equity = st["usd"] + st["coin"] * price
    st["peak_equity"] = max(st.get("peak_equity", equity), equity)
    dd = equity / st["peak_equity"] - 1
    log(st, f"{a.product} kapanış={price:.2f} SMA{a.sma}={sma(closes, a.sma):.2f} sinyal={'AL/TUT' if sig else 'NAKİT'} "
            f"bakiye: {st['usd']:.2f} USD + {st['coin']:.8f} coin = {equity:.2f} USD (zirveden {dd:.1%})")

    if st.get("halted"):
        log(st, "Bot DURDURULMUŞ (kayıp limiti). Devam için state dosyasında halted=false yapın.")
        save_state(path, st); return
    if dd <= -a.max_drawdown:
        log(st, f"KAYIP LİMİTİ aşıldı ({dd:.1%} <= -{a.max_drawdown:.0%}). Pozisyon kapatılıp bot durduruluyor.")
        sig = 0; st["halted"] = True

    holding = st["coin"] * price > 10  # 10 USD altı kırıntıyı yok say
    if sig == 1 and not holding and st["usd"] > 10:
        if broker:
            log(st, f"GERÇEK ALIM: {st['usd']:.2f} USD -> {broker.buy(st['usd'])}")
        else:
            st["coin"] += st["usd"] * (1 - a.fee) / price; st["usd"] = 0.0
            log(st, f"SANAL ALIM @ {price:.2f}")
    elif sig == 0 and holding:
        if broker:
            log(st, f"GERÇEK SATIŞ: {st['coin']:.8f} -> {broker.sell(st['coin'])}")
        else:
            st["usd"] += st["coin"] * price * (1 - a.fee); st["coin"] = 0.0
            log(st, f"SANAL SATIŞ @ {price:.2f}")
    else:
        log(st, "İşlem yok.")
    save_state(path, st)

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["backtest", "run", "status"])
    ap.add_argument("--product", default="BTC-USD")
    ap.add_argument("--sma", type=int, default=50, help="trend ortalaması (gün)")
    ap.add_argument("--budget", type=float, default=1000.0, help="botun kullanacağı en fazla USD")
    ap.add_argument("--fee", type=float, default=0.006, help="işlem başına komisyon+kayma (sanal/backtest)")
    ap.add_argument("--max-drawdown", type=float, default=0.30, help="zirveden bu kadar düşerse sat ve dur")
    ap.add_argument("--days", type=int, default=3000, help="backtest için gün sayısı")
    ap.add_argument("--loop", action="store_true", help="sürekli çalış, her gün 00:10 UTC'de kontrol et")
    ap.add_argument("--live", action="store_true", help="GERÇEK emir gönder (dikkat!)")
    a = ap.parse_args()

    if a.cmd == "backtest":
        rows = fetch_daily(a.product, a.days)
        print(f"{a.product}: {len(rows)} gün, {dt.datetime.utcfromtimestamp(rows[0][0]).date()} -> {dt.datetime.utcfromtimestamp(rows[-1][0]).date()}")
        for n in (20, 50, 100, 200):
            r = backtest(rows, n, a.fee)
            print(f"SMA{n:<4} strateji x{r['son_deger']:.2f}  al-tut x{r['al_tut']:.2f}  işlem={r['islem']}  max düşüş={r['max_dusus']:.0%}")
        return
    if a.cmd == "status":
        for f in sorted(os.listdir(STATE_DIR)) if os.path.isdir(STATE_DIR) else []:
            st = json.load(open(os.path.join(STATE_DIR, f)))
            print(f, {k: st[k] for k in ("usd", "coin", "start_equity", "peak_equity", "halted")}); print("  son:", st["log"][-1] if st["log"] else "-")
        return
    if a.live:
        print("!!! GERÇEK MOD: gerçek para ile emir gönderilecek. Bütçe sınırı:", a.budget, "USD")
    while True:
        try:
            step(a)
        except Exception as e:
            print("HATA:", repr(e), file=sys.stderr)
        if not a.loop:
            break
        now = time.time(); nxt = (now // 86400 + 1) * 86400 + 600
        time.sleep(nxt - now)

if __name__ == "__main__":
    main()
