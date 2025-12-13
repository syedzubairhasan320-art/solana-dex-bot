# ============================================================
# SOLANA DEX MOMENTUM BOT – SAFE FOUNDATION VERSION
# ============================================================

import os
import time
import math
import requests
import datetime
from dotenv import load_dotenv

# ============================================================
# LOAD ENV
# ============================================================

load_dotenv()

RPC_URL = os.getenv("RPC_URL")
WALLET_ADDRESS = os.getenv("WALLET_ADDRESS")

TG_TOKEN = os.getenv("TG_TOKEN")
TG_CHAT_ID = os.getenv("TG_CHAT_ID")

TRADE_AMOUNT_USD = float(os.getenv("TRADE_AMOUNT_USD", 10))
MAX_OPEN_TRADES = int(os.getenv("MAX_OPEN_TRADES", 2))

AGE_MIN_DAYS = int(os.getenv("AGE_MIN_DAYS", 0))
AGE_MAX_DAYS = int(os.getenv("AGE_MAX_DAYS", 14))
MIN_LIQUIDITY_USD = float(os.getenv("MIN_LIQUIDITY_USD", 50000))

MIN_SCORE = int(os.getenv("MIN_SCORE", 60))

# SAFETY
HARD_SL_PCT = 0.25        # 25% hard stop
TP1_PCT = 0.20            # +20%
TP2_PCT = 0.50            # +50%
TRAIL_PCT = 0.25          # 25% trailing

DRY_RUN = True            # <<< change to False later

SCAN_INTERVAL = 30        # seconds

# ============================================================
# GLOBAL STATE
# ============================================================

open_trades = {}   # token -> trade info
last_scan_log = 0

# ============================================================
# TELEGRAM
# ============================================================

def tg(msg):
    if not TG_TOKEN or not TG_CHAT_ID:
        return
    try:
        url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
        requests.post(
            url,
            json={"chat_id": TG_CHAT_ID, "text": msg},
            timeout=10
        )
    except Exception as e:
        print("[TG ERROR]", e, flush=True)

# ============================================================
# UTIL
# ============================================================

def now_utc():
    return datetime.datetime.utcnow()

def days_old(ts_ms):
    created = datetime.datetime.utcfromtimestamp(ts_ms / 1000)
    return (now_utc() - created).days

# ============================================================
# SCORE ENGINE
# ============================================================

def calc_score(pair):
    score = 0

    liq = pair.get("liquidity", {}).get("usd", 0)
    vol = pair.get("volume", {}).get("h24", 0)
    price_change = pair.get("priceChange", {}).get("h1", 0)

    # Liquidity (25)
    if liq >= 200000:
        score += 25
    elif liq >= 100000:
        score += 20
    elif liq >= 50000:
        score += 15

    # Volume (25)
    if vol >= 500000:
        score += 25
    elif vol >= 200000:
        score += 18
    elif vol >= 100000:
        score += 12

    # Momentum (20)
    if price_change >= 10:
        score += 20
    elif price_change >= 5:
        score += 12

    # Social placeholder (15)
    socials = pair.get("info", {}).get("socials", [])
    if len(socials) >= 3:
        score += 15
    elif len(socials) >= 1:
        score += 8

    # Holder safety placeholder (15)
    score += 10  # conservative default

    return score

# ============================================================
# FETCH DEX DATA (DexScreener)
# ============================================================

def fetch_pairs():
    url = "https://api.dexscreener.com/latest/dex/pairs/solana"
    r = requests.get(url, timeout=15)
    return r.json().get("pairs", [])

# ============================================================
# ENTRY
# ============================================================

def enter_trade(pair):
    symbol = pair["baseToken"]["symbol"]
    price = float(pair["priceUsd"])

    open_trades[symbol] = {
        "entry_price": price,
        "high": price,
        "tp1_done": False,
        "tp2_done": False,
        "time": time.time()
    }

    msg = (
        f"🟢 ENTRY\n"
        f"{symbol}\n"
        f"Price: {price}\n"
        f"Size: ${TRADE_AMOUNT_USD}\n"
        f"Mode: {'DRY' if DRY_RUN else 'LIVE'}"
    )
    print(msg, flush=True)
    tg(msg)

# ============================================================
# MANAGE OPEN TRADES
# ============================================================

def manage_trade(symbol, price):
    t = open_trades[symbol]
    entry = t["entry_price"]

    # update high
    t["high"] = max(t["high"], price)

    # TP1
    if not t["tp1_done"] and price >= entry * (1 + TP1_PCT):
        t["tp1_done"] = True
        tg(f"🟡 TP1 HIT {symbol} +20%")
        print(f"[TP1] {symbol}", flush=True)

    # TP2
    if not t["tp2_done"] and price >= entry * (1 + TP2_PCT):
        t["tp2_done"] = True
        tg(f"🟡 TP2 HIT {symbol} +50%")
        print(f"[TP2] {symbol}", flush=True)

    # Trailing
    if t["tp1_done"]:
        trail_price = t["high"] * (1 - TRAIL_PCT)
        if price <= trail_price:
            exit_trade(symbol, "TRAIL")

    # Hard SL
    if price <= entry * (1 - HARD_SL_PCT):
        exit_trade(symbol, "HARD SL")

def exit_trade(symbol, reason):
    tg(f"🔴 EXIT {symbol} | {reason}")
    print(f"[EXIT] {symbol} {reason}", flush=True)
    del open_trades[symbol]

# ============================================================
# MAIN LOOP
# ============================================================

def main():
    tg("🚀 Solana DEX Bot Started")
    print("BOT STARTED", flush=True)

    while True:
        try:
            pairs = fetch_pairs()
            scanned = 0
            candidates = 0

            for p in pairs:
                scanned += 1

                age = days_old(p.get("pairCreatedAt", 0))
                liq = p.get("liquidity", {}).get("usd", 0)

                if age < AGE_MIN_DAYS or age > AGE_MAX_DAYS:
                    continue
                if liq < MIN_LIQUIDITY_USD:
                    continue

                score = calc_score(p)
                symbol = p["baseToken"]["symbol"]

                if score < MIN_SCORE:
                    continue

                candidates += 1

                # ENTRY
                if symbol not in open_trades and len(open_trades) < MAX_OPEN_TRADES:
                    enter_trade(p)

            # MANAGE OPEN TRADES
            for p in pairs:
                symbol = p["baseToken"]["symbol"]
                if symbol in open_trades:
                    price = float(p["priceUsd"])
                    manage_trade(symbol, price)

            # HEARTBEAT LOG
            if time.time() - last_scan_log > 60:
                print(
                    f"[HEARTBEAT] scanned={scanned} "
                    f"candidates={candidates} "
                    f"open={len(open_trades)}",
                    flush=True
                )

            time.sleep(SCAN_INTERVAL)

        except Exception as e:
            print("[ERROR]", e, flush=True)
            tg(f"❌ Bot error: {e}")
            time.sleep(10)

# ============================================================
if __name__ == "__main__":
    main()
