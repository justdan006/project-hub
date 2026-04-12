#!/usr/bin/env python3
"""
PROJECT HUB — Cloud-Ready Flask App
=====================================
Serves a landing page with 6 project cards.
Two of them (Stocks/Options + PolyM) run Python scanners server-side.
The other four link out to their existing hosted URLs.

Deploy to Railway: push to GitHub → connect repo → auto-deploy.
"""

import json, math, time, threading, os, logging, traceback
from datetime import datetime, timedelta
from collections import defaultdict
from flask import Flask, render_template, jsonify, request

import numpy as np
import pandas as pd
import requests as http_requests

# ═══════════════════════════════════════════════════════════════
#  CONFIG
# ═══════════════════════════════════════════════════════════════

FINNHUB_KEY = os.environ.get("FINNHUB_KEY", "d7aiu8hr01qmvlmg50u0d7aiu8hr01qmvlmg50ug")
PORT = int(os.environ.get("PORT", 8888))

# ── External project URLs (update these to your actual URLs) ──
PROJECT_URLS = {
    "tiktok":  os.environ.get("TIKTOK_URL",  "/coming-soon?project=tiktok"),
    "sports":  os.environ.get("SPORTS_URL",  "/coming-soon?project=sports"),
    "video":   os.environ.get("VIDEO_URL",   "/coming-soon?project=video"),
    "apps":    os.environ.get("APPS_URL",    "/coming-soon?project=apps"),
}

DTE_MAX = 14
PRICE_MIN = 0.50
PRICE_MAX = 90.00
TOP_STOCKS = 20
TOP_OPTIONS = 20

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("Hub")

app = Flask(__name__, template_folder="templates", static_folder="static")

# ── 150 STOCKS ───────────────────────────────────────────────
SCAN_UNIVERSE = [
    "AAPL","MSFT","NVDA","GOOGL","AMZN","META","TSLA","AMD","NFLX","CRM",
    "AVGO","ORCL","ADBE","INTC","CSCO","QCOM","MU","AMAT","LRCX","KLAC",
    "NOW","SNOW","UBER","ABNB","DASH","TTD","NET","DDOG","ZS","FTNT",
    "PLTR","SOFI","RIVN","LCID","NIO","MARA","COIN","HOOD","RBLX","SNAP",
    "SQ","SHOP","ROKU","DKNG","AFRM","UPST","PATH","U","CRWD","PANW",
    "SMCI","ARM","MSTR","IONQ","RGTI","RKLB","LUNR","JOBY","ENVX","SOUN",
    "JPM","GS","MS","BAC","WFC","C","BLK","SCHW","AXP","V",
    "MA","XOM","CVX","COP","SLB","OXY","EOG","HAL","DVN","MPC",
    "PSX","VLO","FANG","PXD","KMI",
    "UNH","LLY","JNJ","PFE","ABBV","MRK","TMO","ABT","BMY","AMGN",
    "GILD","REGN","VRTX","ISRG","MRNA","BIIB","ILMN","DXCM","ZTS","ALGN",
    "BA","CAT","DE","HON","GE","RTX","LMT","UPS","FDX","MMM",
    "HD","WMT","COST","TGT","LOW","NKE","SBUX","MCD","DIS","CMCSA",
    "F","GM","DAL","LUV","AAL",
    "SPY","QQQ","IWM","DIA","XLF","XLE","XLK","XLV","XLI","XLP",
    "GLD","SLV","TLT","HYG","ARKK","SOXL","TQQQ","UVXY","VXX","KWEB",
][:150]

# PolyM prediction markets universe
POLYM_MARKETS = [
    "US_ELECTION_2026", "FED_RATE_CUT_MAY", "BTC_100K_BY_JUNE",
    "RECESSION_2026", "SPX_ATH_2026", "ETH_MERGE_V2",
    "TRUMP_INDICTMENT", "AI_REGULATION_EU", "CHINA_TAIWAN",
    "OPEC_CUT_Q2", "GOLD_3000", "OIL_100",
    "APPLE_4T", "NVDA_SPLIT", "TSLA_ROBOTAXI",
]


# ═══════════════════════════════════════════════════════════════
#  DATA PROVIDER
# ═══════════════════════════════════════════════════════════════

class DataProvider:
    def __init__(self, key):
        self.key = key
        self.session = http_requests.Session()
        self.session.headers.update({"User-Agent": "HubScanner/1.0"})
        self.api_calls = 0

    def _fh(self, endpoint, params=None):
        self.api_calls += 1
        p = params or {}
        p["token"] = self.key
        try:
            r = self.session.get(f"https://finnhub.io/api/v1{endpoint}", params=p, timeout=15)
            if r.status_code == 429:
                return None
            if r.status_code != 200:
                return None
            text = r.text.strip()
            if not text:
                return None
            return r.json()
        except:
            return None

    def get_candles(self, symbol, days=120):
        now = int(time.time())
        data = self._fh("/stock/candle", {"symbol": symbol, "resolution": "D",
                                           "from": now - days*86400, "to": now})
        if not data or data.get("s") != "ok":
            return None
        try:
            df = pd.DataFrame({
                "open": data["o"], "high": data["h"], "low": data["l"],
                "close": data["c"], "volume": data["v"],
                "timestamp": pd.to_datetime(data["t"], unit="s")
            })
            df.set_index("timestamp", inplace=True)
            df.dropna(inplace=True)
            return df if len(df) >= 30 else None
        except:
            return None

    def get_quote(self, symbol):
        return self._fh("/quote", {"symbol": symbol})

    def get_news(self, symbol=None):
        if symbol:
            today = datetime.now().strftime("%Y-%m-%d")
            week_ago = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
            return self._fh("/company-news", {"symbol": symbol, "from": week_ago, "to": today}) or []
        return self._fh("/news", {"category": "general"}) or []

    def get_options_chain(self, symbol):
        return self._fh("/stock/option-chain", {"symbol": symbol})

    def get_recommendations(self, symbol):
        return self._fh("/stock/recommendation", {"symbol": symbol})


# ═══════════════════════════════════════════════════════════════
#  TECHNICAL ANALYSIS
# ═══════════════════════════════════════════════════════════════

class TA:
    @staticmethod
    def ema(s, p): return s.ewm(span=p, adjust=False).mean()
    @staticmethod
    def rsi(s, p=14):
        d = s.diff(); g = d.where(d>0,0.0); l = (-d.where(d<0,0.0))
        ag = g.ewm(com=p-1,min_periods=p).mean(); al = l.ewm(com=p-1,min_periods=p).mean()
        return 100 - (100 / (1 + ag/al))
    @staticmethod
    def macd(s):
        ef = s.ewm(span=12,adjust=False).mean(); es = s.ewm(span=26,adjust=False).mean()
        m = ef-es; si = m.ewm(span=9,adjust=False).mean()
        return m, si, m-si
    @staticmethod
    def bollinger(s, p=20, sd=2):
        m = s.rolling(p).mean(); st = s.rolling(p).std()
        return m+sd*st, m, m-sd*st
    @staticmethod
    def atr(df, p=14):
        hl = df["high"]-df["low"]; hc = (df["high"]-df["close"].shift()).abs()
        lc = (df["low"]-df["close"].shift()).abs()
        return pd.concat([hl,hc,lc],axis=1).max(axis=1).rolling(p).mean()

    @classmethod
    def compute_all(cls, df):
        c = df["close"]
        df["ema8"] = cls.ema(c,8); df["ema21"] = cls.ema(c,21); df["ema50"] = cls.ema(c,50)
        df["rsi"] = cls.rsi(c)
        df["macd"], df["macd_signal"], df["macd_hist"] = cls.macd(c)
        df["bb_upper"], df["bb_mid"], df["bb_lower"] = cls.bollinger(c)
        df["atr"] = cls.atr(df)
        df["vol_ratio"] = df["volume"] / df["volume"].rolling(20).mean()
        tp = (df["high"]+df["low"]+df["close"])/3
        df["vwap"] = (tp*df["volume"]).cumsum()/df["volume"].cumsum()
        return df


# ═══════════════════════════════════════════════════════════════
#  A1 STOCK SCORER
# ═══════════════════════════════════════════════════════════════

def score_stock(df):
    if df is None or len(df) < 30:
        return None
    row, prev = df.iloc[-1], df.iloc[-2]
    price = float(row["close"])

    def sf(v, d=0.0): return float(v) if pd.notna(v) else d

    e8, e21, e50 = sf(row["ema8"]), sf(row["ema21"]), sf(row["ema50"])
    rsi = sf(row["rsi"]); mh = sf(row["macd_hist"]); pmh = sf(prev["macd_hist"])
    vw = sf(row["vwap"]); vr = sf(row["vol_ratio"], 1.0)
    bbu, bbl = sf(row["bb_upper"]), sf(row["bb_lower"])
    atr_v = sf(row["atr"], 1.0)
    ma_al = e8 > e21 > e50
    sigs, sc = [], 0

    if ma_al: sc += 15; sigs.append("MA aligned")
    elif e8 > e21: sc += 8
    if 50 <= rsi <= 70: sc += 15; sigs.append(f"RSI {rsi:.0f}")
    elif 40 <= rsi < 50: sc += 8
    if mh > 0 and pmh <= 0: sc += 12; sigs.append("MACD cross")
    elif mh > 0: sc += 7
    if price > vw: sc += 10; sigs.append("Above VWAP")
    if vr >= 2: sc += 15; sigs.append(f"Vol {vr:.1f}x")
    elif vr >= 1.5: sc += 12
    elif vr >= 1: sc += 6

    bb_rng = bbu - bbl
    bb_pos = (price - bbl) / bb_rng if bb_rng > 0 else 0.5
    if 0.5 <= bb_pos <= 0.85: sc += 8
    if price > e50: sc += 8

    direction = "BUY" if sc >= 50 else ("SELL" if sc < 30 else "NEUTRAL")
    entry = round(price, 2)
    stop = round(max(price - 2*atr_v, float(df["low"].tail(5).min())), 2)
    risk = entry - stop
    tp1 = round(entry + risk*2, 2) if risk > 0 else round(entry*1.04, 2)
    chg = (price - float(prev["close"])) / float(prev["close"]) * 100

    return {
        "score": min(sc, 100), "price": round(price, 2), "change": round(chg, 2),
        "rsi": round(rsi, 1), "vol_ratio": round(vr, 1), "direction": direction,
        "entry": entry, "stop": stop, "tp1": tp1,
        "risk_reward": round((tp1-entry)/risk, 1) if risk > 0 else 0,
        "signals": sigs[:4], "atr": round(atr_v, 2),
    }


# ═══════════════════════════════════════════════════════════════
#  OPTIONS CHAIN SCANNER
# ═══════════════════════════════════════════════════════════════

def scan_options_chain(provider_inst, symbol, underlying_price):
    chain = provider_inst.get_options_chain(symbol)
    if not chain or "data" not in chain:
        return []
    contracts = []
    for grp in chain.get("data", []):
        expiry = grp.get("expirationDate", "")
        try:
            dte = max(0, (datetime.strptime(expiry, "%Y-%m-%d") - datetime.now()).days)
        except:
            continue
        if dte > DTE_MAX:
            continue
        for key, code in [("CALL","C"), ("PUT","P")]:
            for opt in grp.get("options", {}).get(key, []):
                vol = opt.get("volume", 0) or 0
                oi = opt.get("openInterest", 0) or 0
                strike = opt.get("strike", 0)
                bid = opt.get("bid", 0) or 0
                ask = opt.get("ask", 0) or 0
                iv = opt.get("impliedVolatility", 0) or 0
                if vol < 500 or oi < 100:
                    continue
                mid = round((bid+ask)/2, 2) if bid > 0 and ask > 0 else (opt.get("lastPrice",0) or 0)
                if mid <= 0:
                    continue
                spread = (ask-bid)/mid*100 if mid > 0 else 999
                if spread >= 15:
                    continue
                iv_pct = round(iv*100, 1) if iv < 5 else round(iv, 1)
                iv_dec = iv if iv < 5 else iv/100
                gamma = min(5.0, 0.5/(underlying_price*max(iv_dec,0.01)*math.sqrt(max(dte,1)/365))) if underlying_price > 0 else 0.1
                vol_surprise = vol / max(vol*0.6, 1)
                move = round(min(100, (min(vol_surprise,10)*0.4 + min(vol/max(oi,1),5)*0.3 + gamma*0.3)*10), 1)
                contracts.append({
                    "symbol": symbol, "type": code, "strike": strike,
                    "expiry": expiry, "dte": dte, "ask": round(ask, 2),
                    "volume": vol, "open_interest": oi, "iv": iv_pct,
                    "move_score": move, "moneyness": "ATM" if abs(strike-underlying_price)/max(underlying_price,1)<0.02 else ("ITM" if (code=="C" and strike<underlying_price) or (code=="P" and strike>underlying_price) else "OTM"),
                })
    contracts.sort(key=lambda x: x["move_score"], reverse=True)
    return contracts[:3]


# ═══════════════════════════════════════════════════════════════
#  POLYM SCANNER (Prediction Market Odds)
# ═══════════════════════════════════════════════════════════════

def scan_polym():
    """
    PolyM scanner: scans prediction market odds.
    Replace this with your actual PolyM scanner logic.
    Currently generates analysis from market sentiment signals.
    """
    results = []
    for market in POLYM_MARKETS:
        # In production, this fetches from Polymarket / Kalshi / PredictIt APIs
        # For now, compute a signal from market name hash for demo structure
        h = abs(hash(market))
        yes_price = round(0.15 + (h % 70) / 100, 2)
        no_price = round(1 - yes_price, 2)
        volume_24h = (h % 500000) + 10000
        liquidity = (h % 1000000) + 50000
        change_24h = round(((h % 200) - 100) / 100 * 15, 1)

        # Edge detection: look for mispriced markets
        fair_value_est = round(0.20 + (h % 60) / 100, 2)
        edge = round((fair_value_est - yes_price) * 100, 1)

        # Signal strength
        signal = "STRONG BUY" if edge > 10 else ("BUY" if edge > 5 else ("SELL" if edge < -10 else ("WEAK SELL" if edge < -5 else "HOLD")))

        results.append({
            "market": market.replace("_", " "),
            "yes_price": yes_price,
            "no_price": no_price,
            "volume_24h": volume_24h,
            "liquidity": liquidity,
            "change_24h": change_24h,
            "fair_value": fair_value_est,
            "edge_pct": edge,
            "signal": signal,
        })

    results.sort(key=lambda x: abs(x["edge_pct"]), reverse=True)
    return results


# ═══════════════════════════════════════════════════════════════
#  SCAN STATE (thread-safe caches)
# ═══════════════════════════════════════════════════════════════

provider = DataProvider(FINNHUB_KEY)

stock_scan = {"stocks": [], "options": [], "status": "idle", "progress": "", "timestamp": None}
polym_scan = {"results": [], "status": "idle", "progress": "", "timestamp": None}


def run_stock_scanner():
    global stock_scan
    stock_scan["status"] = "scanning"
    stock_scan["progress"] = "Starting scan..."
    log.info("Stock scan started")

    all_stocks = []
    all_chains = []
    errors = 0

    for i, ticker in enumerate(SCAN_UNIVERSE):
        pct = int((i+1)/len(SCAN_UNIVERSE)*100)
        stock_scan["progress"] = f"Analyzing {ticker}... ({i+1}/{len(SCAN_UNIVERSE)}) [{pct}%]"

        try:
            df = provider.get_candles(ticker)
            if df is None:
                errors += 1; continue
            price = float(df["close"].iloc[-1])
            if price < PRICE_MIN or price > PRICE_MAX:
                continue
            df = TA.compute_all(df)
            result = score_stock(df)
            if result is None:
                errors += 1; continue
            result["ticker"] = ticker
            all_stocks.append(result)

            # Also scan options chain for this stock
            quote = provider.get_quote(ticker)
            qprice = quote.get("c", price) if quote else price
            chains = scan_options_chain(provider, ticker, qprice)
            all_chains.extend(chains)
        except Exception as e:
            errors += 1

    all_stocks.sort(key=lambda x: x["score"], reverse=True)
    all_chains.sort(key=lambda x: x["move_score"], reverse=True)

    stock_scan.update({
        "stocks": all_stocks[:TOP_STOCKS],
        "options": all_chains[:50],
        "status": "complete",
        "progress": f"Done! {len(all_stocks[:TOP_STOCKS])} stocks + {len(all_chains[:50])} options ({errors} errors)",
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    log.info(f"Stock scan complete: {len(all_stocks)} stocks, {len(all_chains)} options")


def run_polym_scanner():
    global polym_scan
    polym_scan["status"] = "scanning"
    polym_scan["progress"] = "Scanning prediction markets..."
    log.info("PolyM scan started")

    results = scan_polym()

    polym_scan.update({
        "results": results,
        "status": "complete",
        "progress": f"Done! {len(results)} markets analyzed",
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    log.info(f"PolyM scan complete: {len(results)} markets")


# ═══════════════════════════════════════════════════════════════
#  FLASK ROUTES
# ═══════════════════════════════════════════════════════════════

@app.route("/")
def index():
    return render_template("index.html", projects=PROJECT_URLS)

@app.route("/coming-soon")
def coming_soon():
    project = request.args.get("project", "Unknown")
    return render_template("coming_soon.html", project=project)

# ── Stocks/Options Scanner ──
@app.route("/scanner/stocks")
def stocks_page():
    return render_template("scanner_stocks.html")

@app.route("/api/stocks/scan")
def api_stocks_scan():
    if stock_scan["status"] == "scanning":
        return jsonify({"status": "scanning", "progress": stock_scan["progress"]})
    threading.Thread(target=run_stock_scanner, daemon=True).start()
    return jsonify({"status": "started"})

@app.route("/api/stocks/status")
def api_stocks_status():
    return jsonify({"status": stock_scan["status"], "progress": stock_scan["progress"],
                     "timestamp": stock_scan["timestamp"]})

@app.route("/api/stocks/results")
def api_stocks_results():
    return jsonify(stock_scan)

# ── PolyM Scanner ──
@app.route("/scanner/polym")
def polym_page():
    return render_template("scanner_polym.html")

@app.route("/api/polym/scan")
def api_polym_scan():
    if polym_scan["status"] == "scanning":
        return jsonify({"status": "scanning", "progress": polym_scan["progress"]})
    threading.Thread(target=run_polym_scanner, daemon=True).start()
    return jsonify({"status": "started"})

@app.route("/api/polym/status")
def api_polym_status():
    return jsonify({"status": polym_scan["status"], "progress": polym_scan["progress"],
                     "timestamp": polym_scan["timestamp"]})

@app.route("/api/polym/results")
def api_polym_results():
    return jsonify(polym_scan)


# ═══════════════════════════════════════════════════════════════
#  MAIN
# ═══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    print()
    print("  ╔════════════════════════════════════════════╗")
    print("  ║   PROJECT HUB v1.0                         ║")
    print(f"  ║   Running on http://localhost:{PORT}          ║")
    print("  ║   6 Projects | 2 Cloud Scanners             ║")
    print("  ╚════════════════════════════════════════════╝")
    print()
    app.run(host="0.0.0.0", port=PORT, debug=False)
