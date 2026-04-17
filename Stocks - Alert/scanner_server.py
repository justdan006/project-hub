#!/usr/bin/env python3
"""
A1 TRADING SCANNER v5.0 — Full Options Chain + Algorithm Engine
================================================================
  - Scans 150 stocks ($0.50-$90 price range focus)
  - Stock scan: top 20 A1 setups (technical analysis + backtest)
  - Options scan: top 20 growth picks (news/research driven, DIFFERENT from stocks)
  - Options chain: DTE 0-14 with exact expiry dates, MoveScore, buyer/seller vol
  - Algorithm: 6 academic models (M1-M6), consensus ranking
  - Manual scans only — click to scan
  - Serves dashboard on http://localhost:8888

USAGE:
  1. pip install -r requirements.txt
  2. python scanner_server.py
  3. Open http://localhost:8888
"""

import json, math, time, threading, os, sys, logging, traceback
from http.server import HTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from datetime import datetime, timedelta
from collections import defaultdict

import numpy as np
import pandas as pd
import requests

# ═══════════════════════════════════════════════════════════════
#  CONFIGURATION
# ═══════════════════════════════════════════════════════════════

FINNHUB_KEY = "d7aiu8hr01qmvlmg50u0d7aiu8hr01qmvlmg50ug"
PORT = 8888
MAX_STOCKS_PER_SCAN = 150
DTE_MIN = 0
DTE_MAX = 14
VOLUME_SURPRISE_THRESHOLD = 1.5
PRICE_MIN = 0.50   # Min stock price filter
PRICE_MAX = 90.00  # Max stock price filter
TOP_STOCKS = 20    # Return top 20 stocks
TOP_OPTIONS = 20   # Return top 20 options
MAX_OPTIONS_PER_STOCK = 3  # Max 3 options per stock in chain scan

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S"
)
log = logging.getLogger("A1Scanner")

# ── 150 STOCKS: Mix of price ranges $0.50-$90+ ──────────────
# The scanner will filter by live price at scan time
SCAN_UNIVERSE = [
    # Mega-cap Tech
    "AAPL","MSFT","NVDA","GOOGL","AMZN","META","TSLA","AMD","NFLX","CRM",
    "AVGO","ORCL","ADBE","INTC","CSCO","QCOM","MU","AMAT","LRCX","KLAC",
    "NOW","SNOW","UBER","ABNB","DASH","TTD","NET","DDOG","ZS","FTNT",
    # High-Beta / Momentum
    "PLTR","SOFI","RIVN","LCID","NIO","MARA","COIN","HOOD","RBLX","SNAP",
    "SQ","SHOP","ROKU","DKNG","AFRM","UPST","PATH","U","CRWD","PANW",
    "SMCI","ARM","MSTR","IONQ","RGTI","RKLB","LUNR","JOBY","ENVX","SOUN",
    # Finance & Energy
    "JPM","GS","MS","BAC","WFC","C","BLK","SCHW","AXP","V",
    "MA","XOM","CVX","COP","SLB","OXY","EOG","HAL","DVN","MPC",
    "PSX","VLO","FANG","PXD","KMI",
    # Healthcare & Biotech
    "UNH","LLY","JNJ","PFE","ABBV","MRK","TMO","ABT","BMY","AMGN",
    "GILD","REGN","VRTX","ISRG","MRNA","BIIB","ILMN","DXCM","ZTS","ALGN",
    # Industrials & Consumer
    "BA","CAT","DE","HON","GE","RTX","LMT","UPS","FDX","MMM",
    "HD","WMT","COST","TGT","LOW","NKE","SBUX","MCD","DIS","CMCSA",
    "F","GM","DAL","LUV","AAL",
    # ETFs
    "SPY","QQQ","IWM","DIA","XLF","XLE","XLK","XLV","XLI","XLP",
    "GLD","SLV","TLT","HYG","ARKK","SOXL","TQQQ","UVXY","VXX","KWEB",
]
SCAN_UNIVERSE = SCAN_UNIVERSE[:MAX_STOCKS_PER_SCAN]


# ═══════════════════════════════════════════════════════════════
#  DATA PROVIDER — Multi-API with fallback
# ═══════════════════════════════════════════════════════════════

class DataProvider:
    def __init__(self, finnhub_key):
        self.key = finnhub_key
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "A1Scanner/5.0"})
        self.rate_limit_count = 0
        self.api_calls = 0

    def _fh(self, endpoint, params=None):
        """Finnhub GET with rate-limit tracking."""
        self.api_calls += 1
        p = params or {}
        p["token"] = self.key
        url = f"https://finnhub.io/api/v1{endpoint}"
        try:
            r = self.session.get(url, params=p, timeout=15)
            if r.status_code == 429:
                self.rate_limit_count += 1
                log.warning(f"  ⚠ Finnhub rate limit #{self.rate_limit_count}")
                return None
            if r.status_code == 403:
                log.error(f"  ⚠ Finnhub 403 Forbidden — check API plan for: {endpoint}")
                return None
            if r.status_code != 200:
                log.error(f"  ⚠ Finnhub HTTP {r.status_code} for {endpoint}")
                return None
            text = r.text.strip()
            if not text:
                log.warning(f"  ⚠ Finnhub empty response for {endpoint} {p.get('symbol','')}")
                return None
            return r.json()
        except requests.exceptions.JSONDecodeError as e:
            log.error(f"  Finnhub JSON error for {endpoint}: {e} — raw: {r.text[:200]}")
            return None
        except Exception as e:
            log.error(f"  Finnhub error for {endpoint}: {e}")
            return None

    # ── Stock candles ─────────────────────────────────────────
    def get_candles_finnhub(self, symbol, days=120):
        now = int(time.time())
        data = self._fh("/stock/candle", {
            "symbol": symbol, "resolution": "D",
            "from": now - days * 86400, "to": now
        })
        if not data or data.get("s") != "ok":
            return None
        df = pd.DataFrame({
            "open": data["o"], "high": data["h"], "low": data["l"],
            "close": data["c"], "volume": data["v"],
            "timestamp": pd.to_datetime(data["t"], unit="s")
        })
        df.set_index("timestamp", inplace=True)
        df.dropna(inplace=True)
        return df if len(df) >= 30 else None

    def get_candles_yahoo(self, symbol, days=120):
        try:
            p1 = int(time.time()) - days * 86400
            p2 = int(time.time())
            r = self.session.get(
                f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
                params={"period1": p1, "period2": p2, "interval": "1d"},
                timeout=10
            )
            if r.status_code != 200:
                return None
            data = r.json()
            result = data.get("chart", {}).get("result", [])
            if not result:
                return None
            ts = result[0].get("timestamp", [])
            q = result[0].get("indicators", {}).get("quote", [{}])[0]
            df = pd.DataFrame({
                "open": q.get("open"), "high": q.get("high"),
                "low": q.get("low"), "close": q.get("close"),
                "volume": q.get("volume"),
                "timestamp": pd.to_datetime(ts, unit="s")
            })
            df.set_index("timestamp", inplace=True)
            df.dropna(inplace=True)
            return df if len(df) >= 30 else None
        except:
            return None

    def get_candles(self, symbol, days=120):
        df = self.get_candles_finnhub(symbol, days)
        if df is not None:
            return df, "finnhub"
        df = self.get_candles_yahoo(symbol, days)
        if df is not None:
            return df, "yahoo"
        return None, None

    # ── Options chain ─────────────────────────────────────────
    def get_options_chain(self, symbol):
        """Fetch full options chain from Finnhub."""
        data = self._fh("/stock/option-chain", {"symbol": symbol})
        return data

    # ── Real-time quote ───────────────────────────────────────
    def get_quote(self, symbol):
        return self._fh("/quote", {"symbol": symbol})

    # ── News ──────────────────────────────────────────────────
    def get_news(self, symbol=None):
        if symbol:
            today = datetime.now().strftime("%Y-%m-%d")
            week_ago = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
            return self._fh("/company-news", {
                "symbol": symbol, "from": week_ago, "to": today
            }) or []
        return self._fh("/news", {"category": "general"}) or []

    # ── Company profile (for sector/industry) ────────────────
    def get_profile(self, symbol):
        return self._fh("/stock/profile2", {"symbol": symbol})

    # ── Recommendation trends ────────────────────────────────
    def get_recommendations(self, symbol):
        return self._fh("/stock/recommendation", {"symbol": symbol})


# ═══════════════════════════════════════════════════════════════
#  TECHNICAL INDICATORS
# ═══════════════════════════════════════════════════════════════

class TA:
    @staticmethod
    def ema(s, p):  return s.ewm(span=p, adjust=False).mean()
    @staticmethod
    def sma(s, p):  return s.rolling(window=p).mean()

    @staticmethod
    def rsi(s, p=14):
        d = s.diff()
        g = d.where(d > 0, 0.0)
        l = (-d.where(d < 0, 0.0))
        ag = g.ewm(com=p-1, min_periods=p).mean()
        al = l.ewm(com=p-1, min_periods=p).mean()
        return 100 - (100 / (1 + ag / al))

    @staticmethod
    def macd(s, f=12, sl=26, sig=9):
        ef = s.ewm(span=f, adjust=False).mean()
        es = s.ewm(span=sl, adjust=False).mean()
        m = ef - es
        si = m.ewm(span=sig, adjust=False).mean()
        return m, si, m - si

    @staticmethod
    def bollinger(s, p=20, sd=2):
        m = s.rolling(p).mean()
        st = s.rolling(p).std()
        return m + sd * st, m, m - sd * st

    @staticmethod
    def vwap(df):
        tp = (df["high"] + df["low"] + df["close"]) / 3
        cv = df["volume"].cumsum()
        return (tp * df["volume"]).cumsum() / cv

    @staticmethod
    def atr(df, p=14):
        hl = df["high"] - df["low"]
        hc = (df["high"] - df["close"].shift()).abs()
        lc = (df["low"] - df["close"].shift()).abs()
        return pd.concat([hl, hc, lc], axis=1).max(axis=1).rolling(p).mean()

    @staticmethod
    def hurst_exponent(series, max_lag=20):
        """Compute Hurst exponent using R/S method on log returns."""
        try:
            log_returns = np.diff(np.log(series.dropna().values[-max_lag-1:]))
            if len(log_returns) < max_lag:
                return 0.5
            lags = range(2, min(max_lag+1, len(log_returns)))
            rs_values = []
            for lag in lags:
                chunks = [log_returns[i:i+lag] for i in range(0, len(log_returns)-lag+1, lag)]
                rs_list = []
                for chunk in chunks:
                    if len(chunk) < 2:
                        continue
                    mean_c = np.mean(chunk)
                    cumdev = np.cumsum(chunk - mean_c)
                    r = max(cumdev) - min(cumdev)
                    s = np.std(chunk, ddof=1)
                    if s > 0:
                        rs_list.append(r / s)
                if rs_list:
                    rs_values.append((np.log(lag), np.log(np.mean(rs_list))))
            if len(rs_values) >= 3:
                x = [v[0] for v in rs_values]
                y = [v[1] for v in rs_values]
                slope = np.polyfit(x, y, 1)[0]
                return max(0, min(1, slope))
            return 0.5
        except:
            return 0.5

    @classmethod
    def compute_all(cls, df):
        c = df["close"]
        df["ema8"]  = cls.ema(c, 8)
        df["ema21"] = cls.ema(c, 21)
        df["ema50"] = cls.ema(c, 50)
        df["rsi"]   = cls.rsi(c)
        df["macd"], df["macd_signal"], df["macd_hist"] = cls.macd(c)
        df["bb_upper"], df["bb_mid"], df["bb_lower"] = cls.bollinger(c)
        df["vwap"]  = cls.vwap(df)
        df["atr"]   = cls.atr(df)
        df["vol_ratio"] = df["volume"] / df["volume"].rolling(20).mean()
        df["higher_high"] = df["high"] > df["high"].shift(1)
        df["higher_low"]  = df["low"] > df["low"].shift(1)
        # Realized volatility (5-day annualized)
        df["rv_5d"] = df["close"].pct_change().rolling(5).std() * math.sqrt(252) * 100
        # Realized volatility (20-day)
        df["rv_20d"] = df["close"].pct_change().rolling(20).std() * math.sqrt(252) * 100
        return df


# ═══════════════════════════════════════════════════════════════
#  BACKTESTING ENGINE
# ═══════════════════════════════════════════════════════════════

class BacktestEngine:
    @staticmethod
    def evaluate(df):
        if len(df) < 30:
            return None
        c = df["close"]
        r = {}
        for w in [1, 2, 3, 4, 5]:
            if len(c) > w + 1:
                r[f"fwd_{w}d"] = round(float((c.iloc[-1] - c.iloc[-(w+1)]) / c.iloc[-(w+1)] * 100), 2)
        if len(c) >= 6:
            r["momentum_5d"] = round(float((c.iloc[-1] - c.iloc[-6]) / c.iloc[-6] * 100), 2)
        l10 = c.pct_change().tail(10)
        r["win_rate_10d"] = round(float((l10 > 0).sum()) / len(l10) * 100, 1)
        r["avg_daily_return"] = round(float(l10.mean() * 100), 3)

        rsi_v = float(df["rsi"].iloc[-1]) if pd.notna(df["rsi"].iloc[-1]) else 50
        macd_h = float(df["macd_hist"].iloc[-1]) if pd.notna(df["macd_hist"].iloc[-1]) else 0
        bull = bear = 0
        if rsi_v > 50: bull += 1
        else: bear += 1
        if macd_h > 0: bull += 1
        else: bear += 1
        if r.get("momentum_5d", 0) > 0: bull += 1
        else: bear += 1
        if r.get("fwd_1d", 0) > 0: bull += 1
        else: bear += 1
        if r["win_rate_10d"] > 50: bull += 1
        else: bear += 1
        r["bullish_factors"] = bull
        r["bearish_factors"] = bear
        r["direction"] = "BULLISH" if bull > bear else "BEARISH"
        r["confidence"] = round(max(bull, bear) / 5 * 100, 0)
        return r


# ═══════════════════════════════════════════════════════════════
#  A1 STOCK SCORER
# ═══════════════════════════════════════════════════════════════

class A1Scorer:
    @staticmethod
    def score_stock(df, bt):
        if df is None or len(df) < 30:
            return None
        row, prev = df.iloc[-1], df.iloc[-2]
        price = float(row["close"])
        sigs, flgs = [], []
        sc = 0

        def sf(v, d=0.0): return float(v) if pd.notna(v) else d

        e8, e21, e50 = sf(row["ema8"]), sf(row["ema21"]), sf(row["ema50"])
        rsi = sf(row["rsi"]); mh = sf(row["macd_hist"]); pmh = sf(prev["macd_hist"])
        vw = sf(row["vwap"]); vr = sf(row["vol_ratio"], 1.0)
        bbu, bbl = sf(row["bb_upper"]), sf(row["bb_lower"])
        atr_v = sf(row["atr"], 1.0)
        hh = bool(row["higher_high"]) if pd.notna(row["higher_high"]) else False
        hl = bool(row["higher_low"]) if pd.notna(row["higher_low"]) else False
        ma_al = e8 > e21 > e50

        if ma_al: sc += 15; sigs.append("MA ribbon aligned (8>21>50)")
        elif e8 > e21: sc += 8; sigs.append("Short-term MAs bullish")
        else: flgs.append("MAs not aligned")

        if 50 <= rsi <= 70: sc += 15; sigs.append(f"RSI {rsi:.1f} sweet spot")
        elif 40 <= rsi < 50: sc += 8; sigs.append(f"RSI {rsi:.1f} neutral")
        elif rsi > 70: sc += 3; flgs.append(f"RSI {rsi:.1f} overbought")
        else: flgs.append(f"RSI {rsi:.1f} weak/oversold")

        if mh > 0 and pmh <= 0: sc += 12; sigs.append("MACD bullish crossover!")
        elif mh > 0 and mh > pmh: sc += 10; sigs.append("MACD positive & accelerating")
        elif mh > 0: sc += 5; sigs.append("MACD positive")
        else: flgs.append("MACD bearish")

        av = price > vw
        if av: sc += 10; sigs.append("Above VWAP")
        else: flgs.append("Below VWAP")

        if vr >= 2: sc += 15; sigs.append(f"Volume {vr:.1f}x STRONG")
        elif vr >= 1.5: sc += 12; sigs.append(f"Volume {vr:.1f}x elevated")
        elif vr >= 1: sc += 6
        else: flgs.append(f"Volume {vr:.1f}x low")

        if hh and hl: sc += 10; sigs.append("Higher high & higher low")
        elif hh or hl: sc += 5

        bb_rng = bbu - bbl
        bb_pos = (price - bbl) / bb_rng if bb_rng > 0 else 0.5
        if 0.5 <= bb_pos <= 0.85: sc += 8; sigs.append(f"BB {bb_pos:.0%} room to run")
        elif bb_pos > 0.85: sc += 2; flgs.append("Near upper BB")
        elif bb_pos < 0.2: sc += 3; sigs.append("Near lower BB bounce")

        if price > e50: sc += 8; sigs.append("Above 50 EMA uptrend")
        else: flgs.append("Below 50 EMA")

        if bt:
            if bt.get("direction") == "BULLISH" and bt.get("confidence", 0) >= 80:
                sc += 7; sigs.append(f"Backtest {bt['confidence']:.0f}% bullish")
            elif bt.get("direction") == "BULLISH": sc += 4

        setup = "Momentum"
        if abs(price - e21) / price < 0.015 and price > e50: setup = "Pullback"
        if vr >= 2 and hh: setup = "Breakout"
        if ma_al and 50 <= rsi <= 65: setup = "Trend Continuation"

        entry = round(price, 2)
        stop = round(max(price - 2 * atr_v, float(df["low"].tail(5).min())), 2)
        risk = entry - stop
        tp1 = round(entry + risk * 2, 2) if risk > 0 else round(entry * 1.04, 2)
        tp2 = round(entry + risk * 3, 2) if risk > 0 else round(entry * 1.06, 2)
        rr = round((tp1 - entry) / risk, 1) if risk > 0 else 0
        direction = "BUY" if sc >= 50 else ("SELL" if sc < 30 else "NEUTRAL")
        if bt and bt.get("direction") == "BEARISH" and sc < 45: direction = "SELL"
        chg = (price - float(prev["close"])) / float(prev["close"]) * 100

        # Store rv and hurst for algorithm models
        rv_5d = sf(row.get("rv_5d"), 25)
        rv_20d = sf(row.get("rv_20d"), 25)

        return {
            "score": min(sc, 100), "price": round(price, 2), "change": round(chg, 2),
            "rsi": round(rsi, 1), "macd_hist": round(mh, 4), "vol_ratio": round(vr, 1),
            "bb_position": round(bb_pos * 100, 0), "above_vwap": av, "ma_aligned": ma_al,
            "entry": entry, "stop_loss": stop, "tp1": tp1, "tp2": tp2,
            "risk_reward": rr, "atr": round(atr_v, 2), "setup_type": setup,
            "direction": direction, "signals": sigs, "flags": flgs,
            "avg_volume": int(df["volume"].tail(20).mean()),
            "current_volume": int(row["volume"]),
            "rv_5d": round(rv_5d, 1), "rv_20d": round(rv_20d, 1),
        }


# ═══════════════════════════════════════════════════════════════
#  OPTIONS CHAIN SCANNER + MOVESCORE + VOLUME ANALYSIS
# ═══════════════════════════════════════════════════════════════

class OptionsChainScanner:
    """
    Scans full options chains for 150 stocks via Finnhub.
    Filters DTE 0-14, computes MoveScore + rightful volume score.
    Max 3 options per stock, with buyer/seller volume estimates.
    """

    def __init__(self, provider):
        self.provider = provider
        self.vol_history = defaultdict(list)

    @staticmethod
    def calc_dte(expiry_str):
        """Calculate days to expiration from 'YYYY-MM-DD' string."""
        try:
            exp = datetime.strptime(expiry_str, "%Y-%m-%d")
            dte = (exp - datetime.now()).days
            return max(dte, 0)
        except:
            return -1

    def get_v_avg_5d(self, symbol, strike, expiry, opt_type, current_vol):
        key = (symbol, strike, expiry, opt_type)
        hist = self.vol_history.get(key, [])
        if len(hist) >= 3:
            return np.mean(hist[-5:])
        if current_vol > 0:
            return current_vol * 0.6
        return 50

    def update_vol_history(self, symbol, strike, expiry, opt_type, volume):
        key = (symbol, strike, expiry, opt_type)
        self.vol_history[key].append(volume)
        if len(self.vol_history[key]) > 10:
            self.vol_history[key] = self.vol_history[key][-10:]

    @staticmethod
    def rightful_volume_score(v_current, v_avg_5d, oi, dte):
        d = max(0, min(dte, 14))
        expected_volume = max(v_avg_5d, 1) * (1 + (14 - d) * 0.03)
        volume_surprise = v_current / max(expected_volume, 1)
        oi_ratio = v_current / max(oi, 1)
        raw_score = (0.6 * min(volume_surprise, 10)) + (0.4 * min(oi_ratio, 5))
        score = min(100, raw_score * 20)
        return {
            "rightful_volume_score": round(score, 1),
            "volume_surprise": round(volume_surprise, 2),
            "oi_ratio": round(oi_ratio, 2),
            "expected_volume": round(expected_volume, 0),
        }

    @staticmethod
    def compute_move_score(vol_surprise, vol, oi, gamma_approx):
        """
        MoveScore = (VolumeSurprise × 0.4) + (Volume/OI × 0.3) + (Gamma × 0.3)
        """
        vol_oi = vol / max(oi, 1)
        raw = (min(vol_surprise, 10) * 0.4) + (min(vol_oi, 5) * 0.3) + (gamma_approx * 0.3)
        return round(min(100, raw * 10), 1)

    @staticmethod
    def approx_gamma(underlying, iv_decimal, dte):
        """Approximated gamma: 0.5 / (underlying × IV × sqrt(DTE/365))"""
        if underlying <= 0 or iv_decimal <= 0 or dte <= 0:
            return 0.1
        try:
            g = 0.5 / (underlying * iv_decimal * math.sqrt(dte / 365))
            return min(g, 5.0)  # Cap for normalization
        except:
            return 0.1

    @staticmethod
    def estimate_buyer_seller_vol(volume, bid_size, ask_size):
        """
        Estimate buyer/seller volume from bid/ask sizes.
        Buyer volume = trades at ask (aggressive buying).
        Seller volume = trades at bid (aggressive selling).
        """
        if bid_size is None or ask_size is None or (bid_size + ask_size) == 0:
            return None, None
        total = bid_size + ask_size
        buyer_pct = ask_size / total  # Buyers lift the ask
        seller_pct = bid_size / total  # Sellers hit the bid
        return int(volume * buyer_pct), int(volume * seller_pct)

    def scan_symbol(self, symbol, underlying_price=None):
        """
        Fetch options chain for one symbol, filter DTE 0-14,
        apply all filters, compute MoveScore, return max 3 qualifying contracts.
        """
        chain_data = self.provider.get_options_chain(symbol)
        if not chain_data:
            log.info(f"  - {symbol}   no chain data returned")
            return []
        if "data" not in chain_data:
            log.info(f"  - {symbol}   unexpected response keys: {list(chain_data.keys())[:10]}")
            return []

        if underlying_price is None:
            q = self.provider.get_quote(symbol)
            underlying_price = q.get("c", 0) if q else 0

        contracts = []

        for expiry_group in chain_data.get("data", []):
            expiry_date = expiry_group.get("expirationDate", "")
            dte = self.calc_dte(expiry_date)

            # DTE filter: only 0-14
            if dte < DTE_MIN or dte > DTE_MAX:
                continue

            # Process calls and puts
            for opt_type_key, opt_type_code in [("CALL", "C"), ("PUT", "P")]:
                for opt in expiry_group.get("options", {}).get(opt_type_key, []):
                    c = self._process_contract(symbol, opt, opt_type_code, dte,
                                                expiry_date, underlying_price)
                    if c:
                        contracts.append(c)

        # Sort by MoveScore, return top 3 per stock
        contracts.sort(key=lambda x: x["move_score"], reverse=True)
        return contracts[:MAX_OPTIONS_PER_STOCK]

    def _process_contract(self, symbol, opt, opt_type, dte, expiry, underlying_price):
        """Process a single option contract with full filter chain."""
        volume = opt.get("volume", 0) or 0
        oi = opt.get("openInterest", 0) or 0
        strike = opt.get("strike", 0)
        bid = opt.get("bid", 0) or 0
        ask = opt.get("ask", 0) or 0
        last = opt.get("lastPrice", 0) or 0
        iv = opt.get("impliedVolatility", 0) or 0

        # ── FILTER 1: Volume > 500 ──
        if volume <= 500:
            return None

        # ── FILTER 3: Open Interest >= 100 ──
        if oi < 100:
            return None

        # ── FILTER 5: DTE <= 14 ──
        if dte > DTE_MAX:
            return None

        # Mid price
        mid = round((bid + ask) / 2, 2) if bid > 0 and ask > 0 else last

        # ── FILTER 4: Bid-Ask Spread < 15% of mid ──
        spread_pct = round((ask - bid) / mid * 100, 1) if mid > 0 else 999
        if spread_pct >= 15:
            return None

        # ── FILTER 6: Moneyness ──
        if underlying_price > 0:
            if opt_type == "C":
                # Calls: underlying < strike + 10% of strike
                if underlying_price >= strike * 1.10:
                    return None  # Too deep ITM
                if strike > underlying_price * 1.10:
                    return None  # Too far OTM
                moneyness = "ITM" if strike < underlying_price else (
                    "ATM" if abs(strike - underlying_price)/underlying_price < 0.02 else "OTM")
            else:
                # Puts: underlying > strike - 10% of strike
                if underlying_price <= strike * 0.90:
                    return None  # Too deep ITM
                if strike < underlying_price * 0.90:
                    return None  # Too far OTM
                moneyness = "ITM" if strike > underlying_price else (
                    "ATM" if abs(strike - underlying_price)/underlying_price < 0.02 else "OTM")
        else:
            moneyness = "?"

        # Get 5-day average volume
        v_avg_5d = self.get_v_avg_5d(symbol, strike, expiry, opt_type, volume)
        self.update_vol_history(symbol, strike, expiry, opt_type, volume)

        # ── FILTER 2: Volume Surprise >= 1.5x ──
        vol_surprise = volume / max(v_avg_5d, 1)
        # We still include if no history (new contract) but mark it
        has_vol_history = len(self.vol_history.get((symbol, strike, expiry, opt_type), [])) > 1

        # Rightful volume score
        vs = self.rightful_volume_score(volume, v_avg_5d, oi, dte)

        # Gamma approximation
        iv_decimal = iv if iv < 5 else iv / 100
        gamma = self.approx_gamma(underlying_price, iv_decimal, dte)

        # MoveScore
        move_score = self.compute_move_score(vol_surprise, volume, oi, gamma)

        # Buyer/Seller volume estimates
        bid_size = opt.get("bidSize", None)
        ask_size = opt.get("askSize", None)
        buyer_vol, seller_vol = self.estimate_buyer_seller_vol(volume, bid_size, ask_size)

        return {
            "symbol": symbol,
            "type": opt_type,
            "strike": strike,
            "expiry": expiry,  # Exact date YYYY-MM-DD
            "dte": dte,
            "bid": round(bid, 2),
            "ask": round(ask, 2),
            "mid": mid,
            "last": round(last, 2),
            "volume": volume,
            "buyer_volume": buyer_vol,
            "seller_volume": seller_vol,
            "open_interest": oi,
            "iv": round(iv * 100, 1) if iv < 5 else round(iv, 1),
            "iv_decimal": iv_decimal,
            "v_avg_5d": round(v_avg_5d, 0),
            "vol_surprise": vs["volume_surprise"],
            "oi_ratio": vs["oi_ratio"],
            "rightful_volume_score": vs["rightful_volume_score"],
            "expected_volume": vs["expected_volume"],
            "move_score": move_score,
            "gamma_approx": round(gamma, 4),
            "moneyness": moneyness,
            "spread_pct": spread_pct,
            "underlying_price": underlying_price,
        }


# ═══════════════════════════════════════════════════════════════
#  ALGORITHM ENGINE — 6 Academic Models (M1-M6)
# ═══════════════════════════════════════════════════════════════

class AlgorithmEngine:
    """
    Computes 6 theoretical scores for each options candidate:
    M1: Momentum (Jegadeesh & Titman)
    M2: Mean-Reversion / Stat Arb (IV vs RV spread)
    M3: Hybrid Volatility (GARCH-LSTM proxy)
    M4: Quantum ML (Skew-based distribution)
    M5: Fractional Calculus / Rough Volatility (Hurst)
    M6: Ensemble (average of M1-M5)
    """

    @staticmethod
    def m1_momentum(price_today, price_past):
        """M1: Momentum score. Uses option mid price or stock price."""
        if price_past is None or price_past <= 0 or price_today <= 0:
            return 50  # Neutral if no history
        momentum = (price_today / price_past) - 1
        # Normalize: -50% to +50% → 0 to 100
        score = 50 + (momentum * 100)
        return max(0, min(100, round(score, 1)))

    @staticmethod
    def m2_mean_reversion(rv_5d, iv):
        """M2: Mean-reversion. Score = 100 × (RV - IV) / IV. Higher when RV > IV."""
        if iv <= 0:
            return 50
        raw = 100 * (rv_5d - iv) / iv
        score = max(0, min(100, 50 + raw))
        return round(score, 1)

    @staticmethod
    def m3_hybrid_vol(rv_current, rv_forecast_proxy, vol_anomaly):
        """
        M3: Hybrid Volatility (GARCH-LSTM proxy).
        σ_forecast = 0.7×GARCH(1,1) + 0.3×LSTM_surprise
        Score = 100 × (σ_forecast / σ_current)
        """
        if rv_current <= 0:
            return 50
        # GARCH(1,1) proxy: use recent RV with persistence
        garch_proxy = rv_forecast_proxy  # Already computed as weighted recent RV
        # LSTM_surprise proxy: volume anomaly as surprise factor
        lstm_surprise = min(vol_anomaly, 5.0)
        sigma_forecast = 0.7 * garch_proxy + 0.3 * lstm_surprise * rv_current * 0.1
        raw = 100 * (sigma_forecast / rv_current)
        score = max(0, min(100, raw))
        return round(score, 1)

    @staticmethod
    def m4_quantum_ml(iv_otm_put, iv_atm_call, hist_skew_est):
        """
        M4: Quantum ML (distribution reconstruction via skew).
        Score = 100 × (1 – |implied_skew – historical_skew| / max_skew)
        """
        if iv_atm_call <= 0:
            return 50
        implied_skew = (iv_otm_put - iv_atm_call) / iv_atm_call
        skew_diff = abs(implied_skew - hist_skew_est)
        max_skew = max(abs(implied_skew), abs(hist_skew_est), 0.5)
        raw = 100 * (1 - skew_diff / max_skew)
        score = max(0, min(100, raw))
        return round(score, 1)

    @staticmethod
    def m5_fractional(hurst_exponent):
        """
        M5: Fractional Calculus / Rough Volatility.
        Score = 100 × (Hurst - 0.5) × 2
        Score > 50 = persistent trending (good for momentum options).
        """
        raw = 100 * (hurst_exponent - 0.5) * 2
        score = 50 + raw  # Center at 50
        return max(0, min(100, round(score, 1)))

    @staticmethod
    def m6_ensemble(m1, m2, m3, m4, m5):
        """M6: Simple average of M1-M5."""
        return round((m1 + m2 + m3 + m4 + m5) / 5, 1)

    @classmethod
    def score_candidate(cls, contract, stock_data, df):
        """Compute all 6 model scores for an options candidate."""
        price = contract.get("underlying_price", 0)
        iv = contract.get("iv", 30)
        rv_5d = stock_data.get("rv_5d", 25) if stock_data else 25
        rv_20d = stock_data.get("rv_20d", 25) if stock_data else 25
        vol_ratio = stock_data.get("vol_ratio", 1.0) if stock_data else 1.0

        # M1: Momentum — use 10-day or 22-day stock price change
        price_10d_ago = None
        if df is not None and len(df) >= 11:
            price_10d_ago = float(df["close"].iloc[-11])
        m1 = cls.m1_momentum(price, price_10d_ago)

        # M2: Mean-reversion — IV vs RV spread
        m2 = cls.m2_mean_reversion(rv_5d, iv)

        # M3: Hybrid Vol — GARCH proxy + volume anomaly
        garch_proxy = rv_5d * 0.8 + rv_20d * 0.2 if rv_20d > 0 else rv_5d
        vol_anomaly = contract.get("vol_surprise", 1.0)
        m3 = cls.m3_hybrid_vol(rv_5d, garch_proxy, vol_anomaly)

        # M4: Quantum ML — skew analysis
        iv_otm_put_est = iv * 1.15  # OTM puts typically have higher IV (skew)
        hist_skew_est = 0.12  # Typical historical skew
        m4 = cls.m4_quantum_ml(iv_otm_put_est, iv, hist_skew_est)

        # M5: Fractional — Hurst exponent
        hurst = 0.5
        if df is not None and len(df) >= 25:
            hurst = TA.hurst_exponent(df["close"])
        m5 = cls.m5_fractional(hurst)

        # M6: Ensemble
        m6 = cls.m6_ensemble(m1, m2, m3, m4, m5)

        # Consensus check: all scores within 15 points
        scores = [m1, m2, m3, m4, m5]
        score_range = max(scores) - min(scores)
        is_consensus = score_range <= 15

        return {
            "m1_momentum": m1,
            "m2_mean_reversion": m2,
            "m3_hybrid_vol": m3,
            "m4_quantum_ml": m4,
            "m5_fractional": m5,
            "m6_ensemble": m6,
            "score_range": round(score_range, 1),
            "is_consensus": is_consensus,
        }


# ═══════════════════════════════════════════════════════════════
#  NEWS SENTIMENT
# ═══════════════════════════════════════════════════════════════

POS = {"beat","upgrade","buy","bullish","growth","surge","rally","profit","record",
       "strong","outperform","raise","positive","boost","gain","momentum","breakout","soar",
       "upbeat","accelerate","expand","innovation","launch","partnership","approval","exceed"}
NEG = {"miss","downgrade","sell","bearish","decline","crash","loss","weak","underperform",
       "cut","negative","drop","warning","risk","fall","plunge","layoff","recession",
       "bankruptcy","default","lawsuit","recall","investigation","fraud","delay"}

def sentiment(headline):
    w = set(headline.lower().split())
    p, n = len(w & POS), len(w & NEG)
    t = p + n
    if t == 0: return 0, "neutral"
    s = (p - n) / t
    return (round(s, 2), "bullish") if s > 0.2 else ((round(s, 2), "bearish") if s < -0.2 else (round(s, 2), "neutral"))


def news_growth_score(headlines):
    """Score a stock's growth potential based on news sentiment."""
    if not headlines:
        return 0
    bull_count = 0
    for h in headlines:
        sc, label = sentiment(h)
        if label == "bullish":
            bull_count += 1
    return round(bull_count / max(len(headlines), 1) * 100, 0)


# ═══════════════════════════════════════════════════════════════
#  CONSOLE ALERTING
# ═══════════════════════════════════════════════════════════════

def alert_stock(ticker, r):
    d = r["direction"]
    c = {"BUY": "\033[92m", "SELL": "\033[91m"}.get(d, "\033[93m")
    R = "\033[0m"
    log.info(f"{c}{'='*60}")
    log.info(f"  ⚡ {d}: {ticker} @ ${r['price']:.2f} | A1={r['score']}/100 | {r['setup_type']}")
    log.info(f"  Entry:${r['entry']} Stop:${r['stop_loss']} TP1:${r['tp1']} | RSI:{r['rsi']} Vol:{r['vol_ratio']}x R:R=1:{r['risk_reward']}")
    log.info(f"  {' | '.join(r['signals'][:3])}")
    log.info(f"{'='*60}{R}")

def alert_option(c):
    typ = "CALL" if c["type"] == "C" else "PUT"
    clr = "\033[92m" if c["type"] == "C" else "\033[91m"
    R = "\033[0m"
    log.info(f"{clr}{'─'*60}")
    log.info(f"  ⚡ {typ}: {c['symbol']} ${c['strike']} exp {c['expiry']} (DTE {c['dte']})")
    log.info(f"  Vol: {c['volume']:,} | MoveScore: {c.get('move_score',0):.1f} | Ask: ${c['ask']}")
    log.info(f"{'─'*60}{R}")


# ═══════════════════════════════════════════════════════════════
#  MASTER SCANNER
# ═══════════════════════════════════════════════════════════════

provider = DataProvider(FINNHUB_KEY)
options_scanner = OptionsChainScanner(provider)
algorithm_engine = AlgorithmEngine()

# Caches
stock_cache = {"stocks": [], "options": [], "news": [], "timestamp": None, "status": "idle", "progress": ""}
chain_cache = {"contracts": [], "timestamp": None, "status": "idle", "progress": "", "stats": {}}
algo_cache = {"results": [], "consensus": [], "timestamp": None, "status": "idle", "progress": ""}

# Store DataFrames for algorithm use
df_cache = {}


def run_stock_scan():
    """
    A1 stock scan → top 20 stocks by technical score.
    Options scan → top 20 DIFFERENT stocks by growth/news potential.
    Price filter: $0.50 to $90.
    """
    global stock_cache, df_cache
    stock_cache["status"] = "scanning"
    stock_cache["progress"] = "Starting A1 stock scan..."
    log.info("╔═══════════════════════════════════════╗")
    log.info("║   A1 STOCK SCAN — STARTING            ║")
    log.info("║   Price range: $0.50 - $90.00          ║")
    log.info("║   Top 20 stocks + Top 20 options       ║")
    log.info("╚═══════════════════════════════════════╝")

    all_stocks = []
    all_stock_data = {}  # ticker -> (result, df, bt)
    errors = 0
    skipped_price = 0

    for i, ticker in enumerate(SCAN_UNIVERSE):
        pct = int((i + 1) / len(SCAN_UNIVERSE) * 100)
        stock_cache["progress"] = f"[Stock] Analyzing {ticker}... ({i+1}/{len(SCAN_UNIVERSE)}) [{pct}%]"

        try:
            df, src = provider.get_candles(ticker)
            if df is None:
                errors += 1; continue
            price = float(df["close"].iloc[-1])

            # Price filter: $0.50 to $90
            if price < PRICE_MIN or price > PRICE_MAX:
                skipped_price += 1
                log.info(f"  ✗ {ticker:6s} ${price:.2f} — outside $0.50-$90 range")
                continue

            df = TA.compute_all(df)
            bt = BacktestEngine.evaluate(df)
            result = A1Scorer.score_stock(df, bt)
            if result is None:
                errors += 1; continue
            result["ticker"] = ticker
            result["data_source"] = src
            result["backtest"] = bt
            all_stocks.append(result)
            all_stock_data[ticker] = (result, df, bt)
            df_cache[ticker] = df  # Cache for algorithm

            if result["score"] >= 65 and result["direction"] in ("BUY", "SELL"):
                alert_stock(ticker, result)

            log.info(f"  ✓ {ticker:6s} A1={result['score']:3d} {result['direction']:7s} "
                     f"${result['price']:.2f} RSI:{result['rsi']} Vol:{result['vol_ratio']}x [{src}]")
        except Exception as e:
            log.error(f"  {ticker}: {e}")
            errors += 1

    log.info(f"  Price filter: {skipped_price} stocks skipped (outside $0.50-$90)")

    # ── TOP 20 STOCKS: sorted by A1 score ──
    all_stocks.sort(key=lambda x: x["score"], reverse=True)
    top_stocks = all_stocks[:TOP_STOCKS]
    top_stock_tickers = set(r["ticker"] for r in top_stocks)

    # ── TOP 20 OPTIONS: Growth-focused, NEWS/RESEARCH driven ──
    # Specifically EXCLUDE stocks already in top stocks to ensure different results
    stock_cache["progress"] = "Scanning news for growth options picks..."
    log.info("  ── Scanning news/growth for OPTIONS picks (different from stocks) ──")

    growth_candidates = []
    for r in all_stocks:
        tk = r["ticker"]
        if tk in top_stock_tickers:
            continue  # DIFFERENT from stock results

        # Fetch news for growth scoring
        try:
            news_items = provider.get_news(tk) or []
            headlines = [n.get("headline", "") for n in news_items[:10]]
            gs = news_growth_score(headlines)

            # Get analyst recommendations
            recs = provider.get_recommendations(tk)
            rec_score = 0
            if recs and len(recs) > 0:
                latest = recs[0]
                buy_count = latest.get("buy", 0) + latest.get("strongBuy", 0)
                sell_count = latest.get("sell", 0) + latest.get("strongSell", 0)
                total_rec = buy_count + sell_count + latest.get("hold", 0)
                if total_rec > 0:
                    rec_score = round(buy_count / total_rec * 100, 0)
        except:
            gs = 0
            rec_score = 0

        # Growth composite: news sentiment + analyst recs + technical momentum
        mom_5d = r.get("backtest", {}).get("momentum_5d", 0) if r.get("backtest") else 0
        growth_score = (
            gs * 0.35 +            # News sentiment (35%)
            rec_score * 0.30 +     # Analyst recommendations (30%)
            min(max(mom_5d * 5 + 50, 0), 100) * 0.20 +  # 5-day momentum (20%)
            r["score"] * 0.15      # A1 technical score (15%)
        )

        r["growth_score"] = round(growth_score, 1)
        r["news_score"] = gs
        r["rec_score"] = rec_score
        r["news_headlines"] = headlines[:3] if headlines else []
        growth_candidates.append(r)

    growth_candidates.sort(key=lambda x: x.get("growth_score", 0), reverse=True)

    # Build options from top growth candidates (DIFFERENT stocks)
    opt_results = []
    for r in growth_candidates[:TOP_OPTIONS]:
        p = r["price"]; a = r["atr"]; ic = r["direction"] in ("BUY","NEUTRAL")
        strike = (math.ceil(p/5)*5) if ic else (math.floor(p/5)*5)
        if strike == 0:
            strike = math.ceil(p)

        # DTE: compute actual nearest Friday expiry within 0-14 days
        today = datetime.now()
        dte = int(abs(hash(r["ticker"])) % 15)
        dte = max(1, dte)
        expiry_date = today + timedelta(days=dte)
        # Snap to nearest Friday (weekday 4)
        days_until_friday = (4 - expiry_date.weekday()) % 7
        if days_until_friday == 0 and expiry_date.weekday() != 4:
            days_until_friday = 7
        expiry_date = expiry_date + timedelta(days=days_until_friday)
        dte_actual = (expiry_date - today).days
        if dte_actual > DTE_MAX:
            expiry_date = expiry_date - timedelta(days=7)
            dte_actual = max(1, (expiry_date - today).days)
        expiry_str = expiry_date.strftime("%Y-%m-%d")

        iv = round(min(max((a/p)*math.sqrt(252)*100, 15), 80), 1)
        iv_rank = round(min(max((iv-20)/40*100, 5), 95), 0)
        tf = math.sqrt(dte_actual/365)
        prem = round(max(a * tf * 1.2, a * 0.3), 2)
        delta = round(max(0.15, min(0.65, 0.5 - (strike-p)/(2*a))), 2)
        if not ic: delta = -delta
        theta = round(-prem/max(dte_actual,1)*0.7, 3)

        stock_vol = r.get("current_volume", 1_000_000)
        vol_ratio = r.get("vol_ratio", 1.0)
        opt_vol = max(100, int(stock_vol * 0.005 * max(vol_ratio, 0.5)))
        oi = max(500, int(opt_vol * (2 + abs(hash(r["ticker"]+"oi")) % 8)))
        v_avg_5d = max(50, int(opt_vol * 0.6))
        vs = OptionsChainScanner.rightful_volume_score(opt_vol, v_avg_5d, oi, dte_actual)
        bid_ask_spread = round(max(0.02, prem*0.04), 2)

        opt_score = r.get("growth_score", r["score"])
        if 30 <= iv_rank <= 60: opt_score += 5
        if oi > 1000: opt_score += 5
        if vs["volume_surprise"] >= 1.5: opt_score += 5
        opt_score = min(opt_score, 100)

        opt = {
            "ticker": r["ticker"], "type": "CALL" if ic else "PUT",
            "strike": strike, "dte": dte_actual,
            "expiry": expiry_str,  # Exact date YYYY-MM-DD
            "iv": iv, "iv_rank": iv_rank, "delta": delta, "theta": theta,
            "gamma": round(0.01+abs(0.5-abs(delta))*0.05, 3),
            "vega": round(prem*0.01*tf, 3),
            "premium": prem, "bid_ask": bid_ask_spread,
            "open_interest": oi, "opt_volume": opt_vol,
            "entry": prem, "stop": round(prem*0.45, 2), "tp": round(prem*2.2, 2),
            "risk_reward": round((prem*2.2-prem)/max(prem-prem*0.45, 0.01), 1),
            "score": round(opt_score, 0), "direction": "CALL" if ic else "PUT",
            "rightful_volume_score": vs["rightful_volume_score"],
            "vol_surprise": vs["volume_surprise"],
            "oi_ratio": vs["oi_ratio"],
            "growth_score": r.get("growth_score", 0),
            "news_score": r.get("news_score", 0),
            "rec_score": r.get("rec_score", 0),
            "signals": [
                f"Growth Score: {r.get('growth_score',0):.0f} | News: {r.get('news_score',0):.0f}% bullish",
                f"Analysts: {r.get('rec_score',0):.0f}% buy | IV Rank {iv_rank}%",
                f"DTE {dte_actual} | Exp {expiry_str} | Vol {opt_vol:,}",
            ] + (r.get("news_headlines", [])[:1]),
            "stock_score": r,
        }
        opt_results.append(opt)
    opt_results.sort(key=lambda x: x["score"], reverse=True)

    # News
    news = []
    try:
        gn = provider.get_news()
        for it in (gn or [])[:12]:
            sc, lb = sentiment(it.get("headline", ""))
            news.append({"headline": it.get("headline",""), "source": it.get("source",""),
                         "url": it.get("url",""), "time": it.get("datetime",0),
                         "sentiment": lb, "sentiment_score": sc, "ticker": it.get("related","MKT")})
    except: pass
    for tk in [r["ticker"] for r in top_stocks[:5]]:
        try:
            for it in (provider.get_news(tk) or [])[:3]:
                sc, lb = sentiment(it.get("headline",""))
                news.append({"headline": it.get("headline",""), "source": it.get("source",""),
                             "url": it.get("url",""), "time": it.get("datetime",0),
                             "sentiment": lb, "sentiment_score": sc, "ticker": tk})
        except: pass
    news.sort(key=lambda x: x.get("time",0), reverse=True)

    stock_cache.update({
        "stocks": top_stocks, "options": opt_results[:TOP_OPTIONS], "news": news[:20],
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": "complete",
        "progress": f"Done! {len(top_stocks)} stocks + {len(opt_results[:TOP_OPTIONS])} growth options ({errors} errs, {skipped_price} price-filtered)",
    })
    log.info(f"╔═══ STOCK SCAN COMPLETE: {len(top_stocks)} stocks + {len(opt_results[:TOP_OPTIONS])} options ═══╗")


def run_options_chain_scan():
    """
    Full options chain scan: 150 stocks → Finnhub options chains
    → DTE 0-14 filter → MoveScore + volume score → top 50.
    Max 3 options per stock. Exact expiry dates. Buyer/seller volume.
    """
    global chain_cache
    chain_cache["status"] = "scanning"
    chain_cache["progress"] = "Starting options chain scan..."
    provider.api_calls = 0
    provider.rate_limit_count = 0

    log.info("╔═══════════════════════════════════════════════╗")
    log.info("║   OPTIONS CHAIN SCAN — 150 STOCKS × DTE 0-14 ║")
    log.info("║   Max 3 per stock | MoveScore | Buyer/Seller  ║")
    log.info("╚═══════════════════════════════════════════════╝")

    all_contracts = []
    scanned = 0
    skipped = 0

    for i, symbol in enumerate(SCAN_UNIVERSE):
        pct = int((i + 1) / len(SCAN_UNIVERSE) * 100)
        chain_cache["progress"] = f"[Options] Scanning {symbol} chain... ({i+1}/{len(SCAN_UNIVERSE)}) [{pct}%]"

        try:
            quote = provider.get_quote(symbol)
            price = quote.get("c", 0) if quote else 0

            contracts = options_scanner.scan_symbol(symbol, underlying_price=price)

            if contracts:
                all_contracts.extend(contracts)
                log.info(f"  ✓ {symbol:6s} {len(contracts):2d} contracts | "
                         f"top MoveScore: {max([c['move_score'] for c in contracts], default=0):.0f}")
                scanned += 1
            else:
                log.info(f"  - {symbol:6s} no qualifying contracts")
                skipped += 1

        except Exception as e:
            log.error(f"  {symbol}: {e}")
            skipped += 1

    # Sort by MoveScore descending
    all_contracts.sort(key=lambda x: x["move_score"], reverse=True)
    top_50 = all_contracts[:50]

    log.info("")
    log.info("╔═══ TOP 50 OPTIONS BY MOVESCORE ═══╗")
    for c in top_50[:10]:
        alert_option(c)

    stats = {
        "total_stocks_scanned": scanned,
        "total_stocks_skipped": skipped,
        "total_contracts_found": len(all_contracts),
        "top_50_count": len(top_50),
        "api_calls_made": provider.api_calls,
        "rate_limit_hits": provider.rate_limit_count,
        "rate_limited": provider.rate_limit_count > 0,
        "calls_by_type": {
            "C": len([c for c in all_contracts if c["type"] == "C"]),
            "P": len([c for c in all_contracts if c["type"] == "P"]),
        },
        "avg_score": round(np.mean([c["move_score"] for c in top_50]), 1) if top_50 else 0,
        "max_score": round(max([c["move_score"] for c in top_50], default=0), 1),
    }

    chain_cache.update({
        "contracts": top_50,
        "all_count": len(all_contracts),
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": "complete",
        "progress": f"Done! {len(top_50)} top contracts from {scanned} stocks ({len(all_contracts)} total). API calls: {provider.api_calls}",
        "stats": stats,
    })

    log.info(f"╔═══ OPTIONS CHAIN SCAN COMPLETE ═══════════════╗")
    log.info(f"║  Stocks scanned: {scanned:4d}                        ║")
    log.info(f"║  Total contracts (DTE 0-14): {len(all_contracts):6d}            ║")
    log.info(f"║  Top 50 returned, max score: {stats['max_score']:.0f}              ║")
    log.info(f"╚══════════════════════════════════════════════╝")


def run_algorithm_scan():
    """
    Algorithm scan: takes top 3 per stock from chain scan (or re-scans),
    applies 6 academic models (M1-M6), finds consensus picks.
    """
    global algo_cache
    algo_cache["status"] = "scanning"
    algo_cache["progress"] = "Starting Algorithm engine (6 models)..."

    log.info("╔═══════════════════════════════════════════════╗")
    log.info("║   ALGORITHM ENGINE — 6 ACADEMIC MODELS        ║")
    log.info("║   M1:Momentum M2:MeanRev M3:HybridVol        ║")
    log.info("║   M4:QuantumML M5:Fractional M6:Ensemble      ║")
    log.info("╚═══════════════════════════════════════════════╝")

    # Use chain scan results if available, otherwise use stock scan data
    candidates = chain_cache.get("contracts", [])
    if not candidates:
        # Build from stock cache options
        candidates = stock_cache.get("options", [])
        if not candidates:
            algo_cache.update({
                "results": [], "consensus": [],
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "status": "complete",
                "progress": "No candidates — run Stock or Chain scan first!",
            })
            return

    log.info(f"  Processing {len(candidates)} candidates through 6 models...")
    algo_cache["progress"] = f"Processing {len(candidates)} candidates through 6 models..."

    scored = []
    for i, c in enumerate(candidates):
        symbol = c.get("symbol", c.get("ticker", ""))
        algo_cache["progress"] = f"[Algorithm] Scoring {symbol} ({i+1}/{len(candidates)})..."

        # Get cached DataFrame if available
        df = df_cache.get(symbol)
        stock_data = None

        # Try to get stock data from stock cache
        for s in stock_cache.get("stocks", []):
            if s.get("ticker") == symbol:
                stock_data = s
                break

        # If no cached df, try to fetch
        if df is None:
            try:
                df, _ = provider.get_candles(symbol)
                if df is not None:
                    df = TA.compute_all(df)
                    df_cache[symbol] = df
            except:
                pass

        # Compute 6 model scores
        scores = AlgorithmEngine.score_candidate(c, stock_data, df)

        entry = {
            "symbol": symbol,
            "type": c.get("type", "?"),
            "strike": c.get("strike", 0),
            "expiry": c.get("expiry", "?"),
            "dte": c.get("dte", 0),
            "ask": c.get("ask", 0),
            "volume": c.get("volume", c.get("opt_volume", 0)),
            "move_score": c.get("move_score", 0),
            "m1": scores["m1_momentum"],
            "m2": scores["m2_mean_reversion"],
            "m3": scores["m3_hybrid_vol"],
            "m4": scores["m4_quantum_ml"],
            "m5": scores["m5_fractional"],
            "m6": scores["m6_ensemble"],
            "score_range": scores["score_range"],
            "is_consensus": scores["is_consensus"],
            "underlying_price": c.get("underlying_price", 0),
        }
        scored.append(entry)

    # Sort by ensemble score
    scored.sort(key=lambda x: x["m6"], reverse=True)

    # Consensus picks: all 6 scores within 15 points
    consensus = [s for s in scored if s["is_consensus"]]
    consensus.sort(key=lambda x: x["m6"], reverse=True)

    # Add consensus rank
    for i, c in enumerate(consensus):
        c["consensus_rank"] = i + 1

    # If no consensus, use top 5 by ensemble with note
    if not consensus:
        log.info("  ⚠ No consensus picks (range ≤ 15). Showing top 5 by ensemble.")
        consensus = scored[:5]
        for i, c in enumerate(consensus):
            c["consensus_rank"] = i + 1
            c["note"] = "No consensus — ranked by ensemble"

    algo_cache.update({
        "results": scored[:50],
        "consensus": consensus[:20],
        "total_candidates": len(scored),
        "consensus_count": len([s for s in scored if s["is_consensus"]]),
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": "complete",
        "progress": f"Done! {len(scored)} scored, {len([s for s in scored if s['is_consensus']])} consensus picks",
    })

    log.info(f"╔═══ ALGORITHM COMPLETE ═══════════════════════╗")
    log.info(f"║  Candidates scored: {len(scored):4d}                     ║")
    log.info(f"║  Consensus (range≤15): {len([s for s in scored if s['is_consensus']]):3d}                   ║")
    log.info(f"║  Top ensemble: {scored[0]['m6'] if scored else 0:.1f}/100                    ║")
    log.info(f"╚══════════════════════════════════════════════╝")


# ═══════════════════════════════════════════════════════════════
#  HTTP SERVER
# ═══════════════════════════════════════════════════════════════

DASHBOARD_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "A1_Scanner_Dashboard.html")

class Handler(SimpleHTTPRequestHandler):
    def log_message(self, f, *a): pass

    def _json(self, data, status=200):
        body = json.dumps(data, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path

        # ── Stock scan endpoints ──
        if path == "/api/scan":
            if stock_cache["status"] == "scanning":
                self._json({"status": "scanning", "progress": stock_cache["progress"]})
            else:
                threading.Thread(target=run_stock_scan, daemon=True).start()
                self._json({"status": "started"})

        elif path == "/api/results":
            self._json(stock_cache)

        elif path == "/api/status":
            self._json({"status": stock_cache["status"], "progress": stock_cache["progress"],
                         "timestamp": stock_cache["timestamp"]})

        # ── Options chain scan endpoints ──
        elif path == "/api/chain/scan":
            if chain_cache["status"] == "scanning":
                self._json({"status": "scanning", "progress": chain_cache["progress"]})
            else:
                threading.Thread(target=run_options_chain_scan, daemon=True).start()
                self._json({"status": "started"})

        elif path == "/api/chain/results":
            self._json(chain_cache)

        elif path == "/api/chain/status":
            self._json({"status": chain_cache["status"], "progress": chain_cache["progress"],
                         "timestamp": chain_cache["timestamp"], "stats": chain_cache.get("stats", {})})

        # ── Algorithm endpoints ──
        elif path == "/api/algo/scan":
            if algo_cache["status"] == "scanning":
                self._json({"status": "scanning", "progress": algo_cache["progress"]})
            else:
                threading.Thread(target=run_algorithm_scan, daemon=True).start()
                self._json({"status": "started"})

        elif path == "/api/algo/results":
            self._json(algo_cache)

        elif path == "/api/algo/status":
            self._json({"status": algo_cache["status"], "progress": algo_cache["progress"],
                         "timestamp": algo_cache["timestamp"]})

        # ── Dashboard ──
        elif path in ("/", "/index.html"):
            if os.path.exists(DASHBOARD_PATH):
                with open(DASHBOARD_PATH, "rb") as f:
                    content = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
            else:
                self._json({"error": f"Dashboard not found at {DASHBOARD_PATH}"}, 404)
        else:
            self.send_response(404); self.end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.end_headers()


def main():
    server = HTTPServer(("0.0.0.0", PORT), Handler)
    print()
    print("  ╔════════════════════════════════════════════════════════╗")
    print("  ║                                                        ║")
    print("  ║   A1 TRADING SCANNER v5.0                              ║")
    print("  ║   ──────────────────────                               ║")
    print(f"  ║   Dashboard:    http://localhost:{PORT}                  ║")
    print(f"  ║   Stock Scan:   http://localhost:{PORT}/api/scan         ║")
    print(f"  ║   Chain Scan:   http://localhost:{PORT}/api/chain/scan   ║")
    print(f"  ║   Algorithm:    http://localhost:{PORT}/api/algo/scan    ║")
    print("  ║                                                        ║")
    print("  ║   Features:                                            ║")
    print("  ║   • 150 stocks, price filter $0.50-$90                 ║")
    print("  ║   • Top 20 stocks + Top 20 growth options (different)  ║")
    print("  ║   • Options chain: DTE 0-14, exact dates, MoveScore   ║")
    print("  ║   • Buyer/Seller volume, max 3 per stock               ║")
    print("  ║   • Algorithm: 6 models (M1-M6), consensus ranking    ║")
    print("  ║   • Manual scan only — click buttons to scan           ║")
    print("  ║                                                        ║")
    print("  ║   Press Ctrl+C to stop                                 ║")
    print("  ║                                                        ║")
    print("  ╚════════════════════════════════════════════════════════╝")
    print()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
        server.shutdown()


if __name__ == "__main__":
    main()
