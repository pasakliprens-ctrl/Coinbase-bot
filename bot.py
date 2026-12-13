#!/usr/bin/env python3
"""
Coinbase çok coinli trend + momentum botu (sadece spot, kaldıraç yok).

Her gün, günlük mumlar kapandıktan sonra:
  1. Coinbase'deki tüm --quote (USD veya EUR) paritelerini tarar; günlük hacmi --min-volume altında kalanları ve stabil coinleri eler.
  2. Piyasa filtresi: BTC kendi SMA'sının altındaysa hiçbir coin tutulmaz (hepsi nakit).
  3. Kendi SMA'sının üstünde ve son --mom gündeki getirisi pozitif olan coinlerden en güçlü --slots tanesi seçilir.
  4. Bütçe bu coinlere eşit bölünür. Elde tutulan coin ilk 2x--slots içinde kaldıkça satılmaz (gereksiz komisyon olmasın).
  5. Hesap zirvesinden --max-drawdown kadar düşerse her şey satılır ve bot durur.

Komutlar:
  python bot.py backtest                 # Coinbase verisiyle geçmiş testi (tüm coinler)
  python bot.py run                      # SANAL işlem (varsayılan, gerçek emir YOK)
  python bot.py run --live               # GERÇEK emir (CB_LIVE_CONFIRM=EVET + API anahtarı şart)
  python bot.py status

Gerçek mod için ŞUNLARIN HEPSİ gerekir: --live, CB_LIVE_CONFIRM=EVET, COINBASE_API_KEY, COINBASE_API_SECRET
(sadece view+trade izinli, ÇEKİM İZNİ OLMAYAN anahtar) ve: pip install coinbase-advanced-py
"""
import argparse, json, math, os, sys, time, uuid, datetime as dt
import urllib.request, urllib.parse

API = "https://api.coinbase.com/api/v3/brokerage/market"
HERE = os.path.dirname(os.path.abspath(__file__))
STATE_DIR = os.path.join(HERE, "state")
STABLES = {"USDC", "USDT", "DAI", "PYUSD", "EURC", "GUSD", "PAX", "USDS", "FDUSD", "TUSD", "BUSD", "RLUSD", "USD1", "GYEN", "USDE"}
DAY = 86400

# ------------------------------------------------------------------ veri
def _get(path, params=None):
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "trend-bot"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except Exception as e:
            if attempt == 4:
                raise
            time.sleep(2 ** attempt)

def list_universe(min_volume, quote="USD"):
    """quote spot pariteleri, 24s hacmi min_volume (quote cinsinden) üstü olanlar. [(product_id, hacim)] büyükten küçüğe."""
    data = _get("/products", {"product_type": "SPOT", "limit": 2000})
    out = []
    for p in data.get("products", []):
        base = p.get("base_currency_id") or p["product_id"].split("-")[0]
        if p.get("quote_currency_id") != quote or base in STABLES:
            continue
        if p.get("status") != "online" or p.get("trading_disabled") or p.get("is_disabled") or p.get("cancel_only") or p.get("limit_only"):
            continue
        vol = float(p.get("approximate_quote_24h_volume") or 0)
        if vol >= min_volume:
            out.append((p["product_id"], vol))
    return sorted(out, key=lambda x: -x[1])

def fetch_daily(product, days):
    """{gün_başı_ts: kapanış} — sadece kapanmış günler."""
    now = int(time.time()); today0 = now // DAY * DAY
    out, cur_end, start_all = {}, now, now - days * DAY
    while cur_end > start_all:
        cur_start = max(start_all, cur_end - 300 * DAY)
        d = _get(f"/products/{product}/candles", {"start": cur_start, "end": cur_end, "granularity": "ONE_DAY", "limit": 350})
        cs = d.get("candles", [])
        for c in cs:
            t = int(c["start"])
            if t < today0:
                out[t] = float(c["close"])
        cur_end = cur_start
        time.sleep(0.15)
        if not cs:
            break  # coin daha o tarihte listelenmemiş
    return out

def load_prices(products, days):
    prices = {}
    for i, p in enumerate(products):
        try:
            prices[p] = fetch_daily(p, days)
        except Exception as e:
            print(f"  {p} atlandı: {e!r}", file=sys.stderr)
        if (i + 1) % 25 == 0:
            print(f"  {i+1}/{len(products)} coin verisi alındı", file=sys.stderr)
    return prices

# ------------------------------------------------------------------ strateji
def decide(prices, day, held, a):
    """day gününün kapanışına göre hedef coin listesini döndürür. prices: {pid: {ts: close}}"""
    def hist(pid, n):
        s = prices.get(pid, {}); out = []
        for k in range(n - 1, -1, -1):
            v = s.get(day - k * DAY)
            if v is None:
                return None
            out.append(v)
        return out
    btc = hist(f"BTC-{a.quote}", a.sma)
    if btc is None or btc[-1] <= sum(btc) / len(btc):
        return []  # piyasa düşüş trendinde: hepsi nakit
    need = max(a.sma, a.mom + 1)
    scored = []
    for pid in prices:
        h = hist(pid, need)
        if h is None:
            continue
        ma = sum(h[-a.sma:]) / a.sma
        mom = h[-1] / h[-1 - a.mom] - 1
        if h[-1] > ma and mom > 0:
            scored.append((mom, pid))
    scored.sort(reverse=True)
    ranked = [p for _, p in scored]
    keep = [p for p in held if p in ranked[: 2 * a.slots]]
    for p in ranked:
        if len(keep) >= a.slots:
            break
        if p not in keep:
            keep.append(p)
    return keep[: a.slots]

def backtest(prices, a):
    days = sorted({t for s in prices.values() for t in s})
    cash, pos = 1.0, {}  # pos: pid -> USD değeri
    peak, maxdd, trades, curve = 1.0, 0.0, 0, []
    for i, d in enumerate(days):
        if i:
            prev = days[i - 1]
            for p in list(pos):
                c0, c1 = prices[p].get(prev), prices[p].get(d)
                if c0 and c1:
                    pos[p] *= c1 / c0
        target = decide(prices, d, list(pos), a)
        for p in [p for p in pos if p not in target]:
            cash += pos.pop(p) * (1 - a.fee); trades += 1
        eq = cash + sum(pos.values())
        slot = eq / a.slots
        for p in target:
            if p not in pos and cash > 1e-9:
                amt = min(slot, cash); cash -= amt; pos[p] = amt * (1 - a.fee); trades += 1
        eq = cash + sum(pos.values())
        peak = max(peak, eq); maxdd = min(maxdd, eq / peak - 1)
        curve.append((d, eq))
    return curve, trades, maxdd

def backtest_dip(prices, a):
    """'Ucuzlamış' coin stratejisi: kendi ortalamasının çok altına düşen coini al, ortalamaya dönünce sat.
    Çıkış: fiyat SMA(dip_sma) üstüne çıkınca, dip_hold gün dolunca ya da giriş fiyatından dip_stop kadar düşünce."""
    days = sorted({t for s in prices.values() for t in s})
    btc = prices.get(f"BTC-{a.quote}", {})
    def hist(pid, day, n):
        s = prices[pid]; out = []
        for k in range(n - 1, -1, -1):
            v = s.get(day - k * DAY)
            if v is None:
                return None
            out.append(v)
        return out
    cash, pos = 1.0, {}  # pid -> [değer, giriş_günü, giriş_fiyatı]
    peak, maxdd, trades, curve, wins, losses = 1.0, 0.0, 0, [], 0, 0
    for i, d in enumerate(days):
        if i:
            prev = days[i - 1]
            for p in pos:
                c0, c1 = prices[p].get(prev), prices[p].get(d)
                if c0 and c1:
                    pos[p][0] *= c1 / c0
        # çıkışlar
        for p in list(pos):
            h = hist(p, d, a.dip_sma)
            px = prices[p].get(d)
            if px is None:
                continue
            ma = sum(h) / len(h) if h else px
            held = (d - pos[p][1]) // DAY
            if px >= ma or held >= a.dip_hold or px <= pos[p][2] * (1 - a.dip_stop):
                if px > pos[p][2]: wins += 1
                else: losses += 1
                cash += pos.pop(p)[0] * (1 - a.fee); trades += 1
        # piyasa filtresi
        ok = True
        if a.regime == "btc200":
            hb = hist(f"BTC-{a.quote}", d, 200) if btc else None
            ok = bool(hb) and hb[-1] > sum(hb) / 200
        if ok and len(pos) < a.slots:
            cands = []
            for p in prices:
                if p in pos:
                    continue
                h = hist(p, d, a.dip_sma)
                if not h:
                    continue
                dev = h[-1] / (sum(h) / len(h)) - 1
                if dev <= -a.dip_drop:
                    cands.append((dev, p))
            cands.sort()
            eq = cash + sum(v[0] for v in pos.values())
            for dev, p in cands[: a.slots - len(pos)]:
                amt = min(eq / a.slots, cash)
                if amt <= 1e-9:
                    break
                cash -= amt; pos[p] = [amt * (1 - a.fee), d, prices[p][d]]; trades += 1
        eq = cash + sum(v[0] for v in pos.values())
        peak = max(peak, eq); maxdd = min(maxdd, eq / peak - 1)
        curve.append((d, eq))
    print(f"Kazanan işlem: {wins}, kaybeden: {losses}")
    return curve, trades, maxdd

# ------------------------------------------------------------------ durum
def state_path(live, quote="USD"):
    os.makedirs(STATE_DIR, exist_ok=True)
    suffix = "" if quote == "USD" else "_" + quote
    return os.path.join(STATE_DIR, ("LIVE" if live else "paper") + suffix + ".json")

def load_state(path, budget):
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return dict(usd=budget, pos={}, start_equity=budget, peak_equity=budget, halted=False, log=[])

def save_state(path, st):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)

def log(st, msg):
    line = f"{dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')} {msg}"
    print(line); st["log"] = (st.get("log", []) + [line])[-1000:]

# ------------------------------------------------------------------ gerçek emir
class LiveBroker:
    def __init__(self):
        if os.environ.get("CB_LIVE_CONFIRM") != "EVET":
            sys.exit("Gerçek mod için CB_LIVE_CONFIRM=EVET gerekli. Çıkılıyor.")
        if not (os.environ.get("COINBASE_API_KEY") and os.environ.get("COINBASE_API_SECRET")):
            sys.exit("COINBASE_API_KEY / COINBASE_API_SECRET yok. Çıkılıyor.")
        from coinbase.rest import RESTClient
        self.c = RESTClient()

    def available(self, currency):
        cursor = None
        while True:
            r = self.c.get_accounts(limit=250, cursor=cursor).to_dict()
            for acc in r.get("accounts", []):
                if acc["currency"] == currency:
                    return float(acc["available_balance"]["value"])
            if not r.get("has_next"):
                return 0.0
            cursor = r.get("cursor")

    def buy(self, pid, usd):
        return self.c.market_order_buy(client_order_id=str(uuid.uuid4()), product_id=pid, quote_size=f"{usd:.2f}").to_dict()

    def sell(self, pid, qty):
        inc = float(self.c.get_product(pid).to_dict().get("base_increment", "0.00000001"))
        size = math.floor(qty / inc) * inc
        dec = max(0, -int(math.floor(math.log10(inc))))
        if size <= 0:
            return {"atlandi": "miktar çok küçük"}
        return self.c.market_order_sell(client_order_id=str(uuid.uuid4()), product_id=pid, base_size=f"{size:.{dec}f}").to_dict()

# ------------------------------------------------------------------ günlük adım
def step(a):
    path = state_path(a.live, a.quote)
    st = load_state(path, a.budget)
    uni = [p for p, _ in list_universe(a.min_volume, a.quote)]
    uni = list(dict.fromkeys([f"BTC-{a.quote}"] + uni + list(st["pos"])))  # elde tutulanları da izle
    prices = load_prices(uni, max(a.sma, a.mom + 1) + 5)
    day = max(t for s in prices.values() for t in s)
    last = {p: s[day] for p, s in prices.items() if day in s}

    equity = st["usd"] + sum(q * last.get(p, 0) for p, q in st["pos"].items())
    st["peak_equity"] = max(st.get("peak_equity", equity), equity)
    dd = equity / st["peak_equity"] - 1
    log(st, f"Gün {dt.datetime.fromtimestamp(day, dt.timezone.utc).date()} | {len(uni)} coin tarandı ({', '.join(p.split('-')[0] for p in uni)}) | "
            f"değer {equity:.2f} {a.quote} (başlangıç {st['start_equity']:.0f}, zirveden {dd:.1%}) | elde: {list(st['pos']) or 'yok'}")
    if st.get("halted"):
        log(st, "Bot DURDURULMUŞ (kayıp limiti). Devam için state dosyasında halted=false yapın.")
        save_state(path, st); return
    target = decide(prices, day, list(st["pos"]), a)
    if dd <= -a.max_drawdown:
        log(st, f"KAYIP LİMİTİ aşıldı ({dd:.1%}). Her şey satılıp bot durduruluyor."); target = []; st["halted"] = True
    log(st, f"Hedef: {target or 'hepsi nakit'}")

    broker = LiveBroker() if a.live else None
    for p in [p for p in st["pos"] if p not in target]:
        q = st["pos"][p]; px = last.get(p)
        if broker:
            q = min(q, broker.available(p.split("-")[0]))
            u0 = broker.available(a.quote)
            log(st, f"GERÇEK SATIŞ {p} {q} -> {broker.sell(p, q)}")
            time.sleep(3)
            st["usd"] += max(0.0, broker.available(a.quote) - u0)
        else:
            if px is None:
                log(st, f"{p} fiyatı yok, satış ertelendi"); continue
            st["usd"] += q * px * (1 - a.fee); log(st, f"SANAL SATIŞ {p} @ {px}")
        del st["pos"][p]
    equity = st["usd"] + sum(q * last.get(p, 0) for p, q in st["pos"].items())
    slot = equity / a.slots
    for p in target:
        if p in st["pos"]:
            continue
        usd = min(slot, st["usd"])
        if usd < 5:
            break
        px = last[p]
        if broker:
            usd = min(usd, broker.available(a.quote))
            b0 = broker.available(p.split("-")[0])
            log(st, f"GERÇEK ALIM {p} {usd:.2f} {a.quote} -> {broker.buy(p, usd)}")
            time.sleep(3)
            got = broker.available(p.split("-")[0]) - b0
            if got > 0:
                st["pos"][p] = got
        else:
            log(st, f"SANAL ALIM {p} {usd:.2f} {a.quote} @ {px}")
            st["pos"][p] = usd * (1 - a.fee) / px
        st["usd"] -= usd
    save_state(path, st)

def step_dip(a):
    """'Düşeni al' stratejisinin SANAL günlük adımı. Gerçek emir göndermez."""
    if a.live:
        sys.exit("Dip stratejisi şimdilik sadece sanal modda çalışır.")
    path = os.path.join(STATE_DIR, f"paper_dip_{a.quote}.json")
    os.makedirs(STATE_DIR, exist_ok=True)
    st = load_state(path, a.budget); st.setdefault("meta", {})
    uni = [p for p, _ in list_universe(a.min_volume, a.quote)]
    uni = list(dict.fromkeys(uni + list(st["pos"])))
    prices = load_prices(uni, a.dip_sma + 5)
    day = max(t for s in prices.values() for t in s)
    last = {p: s[day] for p, s in prices.items() if day in s}
    def sma_of(p):
        vals = [prices[p].get(day - k * DAY) for k in range(a.dip_sma)]
        return None if None in vals else sum(vals) / len(vals)
    equity = st["usd"] + sum(q * last.get(p, 0) for p, q in st["pos"].items())
    log(st, f"[DİP] Gün {dt.datetime.fromtimestamp(day, dt.timezone.utc).date()} | {len(uni)} coin | değer {equity:.2f} {a.quote} "
            f"(başlangıç {st['start_equity']:.0f}) | elde: {list(st['pos']) or 'yok'}")
    for p in list(st["pos"]):
        px = last.get(p); m = st["meta"].get(p, {})
        if px is None:
            continue
        ma = sma_of(p) or px
        held = (day - m.get("t", day)) // DAY
        why = "ortalamaya döndü" if px >= ma else f"{a.dip_hold} gün doldu" if held >= a.dip_hold else \
              "zarar-kes" if px <= m.get("px", px) * (1 - a.dip_stop) else None
        if why:
            st["usd"] += st["pos"].pop(p) * px * (1 - a.fee); st["meta"].pop(p, None)
            log(st, f"SANAL SATIŞ {p} @ {px} ({why}, giriş {m.get('px')})")
    cands = []
    for p in prices:
        if p in st["pos"] or p not in last:
            continue
        ma = sma_of(p)
        if ma and last[p] / ma - 1 <= -a.dip_drop:
            cands.append((last[p] / ma - 1, p))
    cands.sort()
    log(st, "Ortalamanın altında %{:.0f}+ düşmüş coinler: {}".format(a.dip_drop * 100, ", ".join(f"{p} {d:.0%}" for d, p in cands) or "yok"))
    equity = st["usd"] + sum(q * last.get(p, 0) for p, q in st["pos"].items())
    for d, p in cands[: max(0, a.slots - len(st["pos"]))]:
        amt = min(equity / a.slots, st["usd"])
        if amt < 1:
            break
        st["pos"][p] = amt * (1 - a.fee) / last[p]; st["usd"] -= amt
        st["meta"][p] = {"t": day, "px": last[p]}
        log(st, f"SANAL ALIM {p} {amt:.2f} {a.quote} @ {last[p]} (ortalamanın %{abs(d)*100:.0f} altında)")
    save_state(path, st)

# ------------------------------------------------------------------ ana
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["backtest", "run", "status", "check"])
    ap.add_argument("--slots", type=int, default=5, help="aynı anda en fazla kaç coin")
    ap.add_argument("--sma", type=int, default=50, help="trend ortalaması (gün)")
    ap.add_argument("--mom", type=int, default=30, help="momentum dönemi (gün)")
    ap.add_argument("--quote", default="USD", choices=["USD", "EUR", "USDC"], help="işlem yapılacak para birimi")
    ap.add_argument("--min-volume", type=float, default=5_000_000, help="24s en az hacim (quote cinsinden)")
    ap.add_argument("--budget", type=float, default=1000.0, help="botun kullanacağı en fazla tutar (quote cinsinden)")
    ap.add_argument("--fee", type=float, default=0.006, help="işlem başına komisyon+kayma (sanal/backtest)")
    ap.add_argument("--max-drawdown", type=float, default=0.30, help="zirveden bu kadar düşerse sat ve dur")
    ap.add_argument("--days", type=int, default=1500, help="backtest gün sayısı")
    ap.add_argument("--live", action="store_true", help="GERÇEK emir gönder")
    ap.add_argument("--strategy", default="trend", choices=["trend", "dip"], help="trend: yükselene bin; dip: düşeni al (şimdilik sadece backtest)")
    ap.add_argument("--dip-drop", type=float, default=0.15, help="dip: ortalamanın en az bu kadar altındaysa al")
    ap.add_argument("--dip-sma", type=int, default=20, help="dip: ortalama dönemi (gün)")
    ap.add_argument("--dip-hold", type=int, default=10, help="dip: en fazla kaç gün tut")
    ap.add_argument("--dip-stop", type=float, default=0.15, help="dip: giriş fiyatından bu kadar düşerse zararına sat")
    ap.add_argument("--regime", default="none", choices=["none", "btc200"], help="dip: btc200 = sadece BTC 200 günlük ortalamanın üstündeyken al")
    a = ap.parse_args()

    if a.cmd == "check":
        # Sadece okuma: API anahtarı çalışıyor mu, bakiye görünüyor mu. Emir GÖNDERMEZ.
        if not (os.environ.get("COINBASE_API_KEY") and os.environ.get("COINBASE_API_SECRET")):
            sys.exit("COINBASE_API_KEY / COINBASE_API_SECRET bulunamadı.")
        from coinbase.rest import RESTClient
        c = RESTClient(); cursor = None; n = 0
        while True:
            r = c.get_accounts(limit=250, cursor=cursor).to_dict()
            for acc in r.get("accounts", []):
                n += 1
                v = float(acc["available_balance"]["value"])
                if v > 0 or acc["currency"] == a.quote:
                    print(f"  {acc['currency']}: {v}")
            if not r.get("has_next"):
                break
            cursor = r.get("cursor")
        print(f"API anahtarı çalışıyor. {n} hesap görüldü. Emir gönderilmedi.")
        return
    if a.cmd == "status":
        for f in sorted(os.listdir(STATE_DIR)) if os.path.isdir(STATE_DIR) else []:
            st = json.load(open(os.path.join(STATE_DIR, f)))
            print(f, "nakit:", round(st["usd"], 2), "elde:", st["pos"], "durdu:", st["halted"])
            print("\n".join(st["log"][-10:]))
        return
    if a.cmd == "backtest":
        ulist = list_universe(a.min_volume, a.quote)
        print("Taranan coinler (24s hacim):", ", ".join(f"{p} {v/1e6:.1f}M" for p, v in ulist))
        uni = [p for p, _ in ulist]
        if f"BTC-{a.quote}" not in uni:
            uni.insert(0, f"BTC-{a.quote}")
        print(f"{len(uni)} coin, {a.days} gün verisi çekiliyor...")
        prices = load_prices(uni, a.days)
        curve, trades, maxdd = (backtest_dip if a.strategy == "dip" else backtest)(prices, a)
        btc = prices[f"BTC-{a.quote}"]; t0, t1 = curve[0][0], curve[-1][0]
        f = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).date()
        if a.strategy == "dip":
            print(f"Dönem {f(t0)} -> {f(t1)}, DİP stratejisi, komisyon {a.fee:.2%}, {a.slots} slot, düşüş>={a.dip_drop:.0%} (SMA{a.dip_sma}), en fazla {a.dip_hold}g, stop {a.dip_stop:.0%}, filtre={a.regime}")
        else:
            print(f"Dönem {f(t0)} -> {f(t1)}, komisyon {a.fee:.2%}, {a.slots} slot, SMA{a.sma}, momentum {a.mom}g")
        print(f"Bot:      x{curve[-1][1]:.2f}  işlem={trades}  en kötü düşüş={maxdd:.0%}")
        print(f"BTC tut:  x{btc[t1]/btc[t0]:.2f}")
        yearly = {}
        for t, e in curve:
            yearly.setdefault(f(t).year, []).append((t, e))
        for y, v in yearly.items():
            b0 = btc.get(v[0][0]); b1 = btc.get(v[-1][0])
            print(f"  {y}: bot {v[-1][1]/v[0][1]-1:+.0%}   BTC {(b1/b0-1) if b0 and b1 else float('nan'):+.0%}")
        print("Not: sadece BUGÜN listelenen coinler test edildi (batmış/delist olmuş coinler yok), gerçek sonuç daha kötü olabilir.")
        return
    if a.strategy == "dip":
        step_dip(a); return
    if a.live:
        print("!!! GERÇEK MOD: gerçek para ile emir gönderilecek. Bütçe:", a.budget, a.quote)
    step(a)

if __name__ == "__main__":
    main()
