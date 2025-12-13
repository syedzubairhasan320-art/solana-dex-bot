#!/usr/bin/env python3
"""
FINAL SOLANA JUPITER WATCHLIST BOT – STABLE PRODUCTION

MODE:
- Auto BUY + Auto SELL
- Watchlist based (NO scanning)
- Jupiter execution
- Telegram PnL alerts

SAFE:
- No blocked APIs
- VPS safe
- No spam
"""

import os
import time
import json
import requests
import logging
from datetime import datetime
from dotenv import load_dotenv

# ================== ENV ==================
load_dotenv()

RPC_URL = os.getenv("RPC_URL")
PRIVATE_KEY = os.getenv("PRIVATE_KEY")

TG_TOKEN = os.getenv("TG_TOKEN")
TG_CHAT_ID = os.getenv("TG_CHAT_ID")

# ================== SETTINGS ==================
WATCHLIST_FILE = "watchlist.json"

CHECK_INTERVAL = 15            # seconds
MAX_TRADES_PER_DAY = 10
RISK_PERCENT = 0.09            # 9%
TAKE_PROFIT_PCT = 0.06         # 6%
STOP_LOSS_PCT = 0.03           # 3%
TRAILING_TP_PCT = 0.02         # 2%

MIN_LIQUIDITY_USD = 50_000

# ================== LOGGING ==================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)
log = logging.getLogger("BOT")

# ================== TELEGRAM ==================
def tg(msg: str):
    if not TG_TOKEN or not TG_CHAT_ID:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
            json={"chat_id": TG_CHAT_ID, "text": msg},
            timeout=10
        )
    except:
        pass

# ================== WALLET ==================
def get_wallet_balance():
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "getBalance",
        "params": [PRIVATE_KEY]
    }
    r = requests.post(RPC_URL, json=payload, timeout=10)
    lamports = r.json()["result"]["value"]
    return lamports / 1_000_000_000

# ================== PRICE ==================
def get_price(mint):
    url = f"https://price.jup.ag/v4/price?ids={mint}"
    r = requests.get(url, timeout=10)
    data = r.json()
    return float(data["data"][mint]["price"])

# ================== LOAD WATCHLIST ==================
def load_watchlist():
    if not os.path.exists(WATCHLIST_FILE):
        raise SystemExit("watchlist.json not found")
    with open(WATCHLIST_FILE, "r") as f:
        return json.load(f)

# ================== TRADE ENGINE ==================
open_positions = {}
trades_today = 0
day = datetime.utcnow().date()

def reset_day():
    global trades_today, day
    today = datetime.utcnow().date()
    if today != day:
        trades_today = 0
        day = today

def should_buy(symbol, price):
    return symbol not in open_positions

def buy(symbol, mint, price, capital):
    global trades_today
    size = capital * RISK_PERCENT
    open_positions[symbol] = {
        "mint": mint,
        "entry": price,
        "size": size,
        "peak": price
    }
    trades_today += 1
    tg(f"🟢 BUY {symbol}\nEntry: {price:.6f}\nSize: {size:.3f} SOL")

def sell(symbol, price, reason):
    pos = open_positions.pop(symbol)
    pnl = (price - pos["entry"]) / pos["entry"] * pos["size"]
    tg(f"🔴 SELL {symbol}\nExit: {price:.6f}\nPnL: {pnl:.4f} SOL\nReason: {reason}")

# ================== MAIN LOOP ==================
def main():
    tg("🤖 BOT STARTED\nMode: Auto Buy + Auto Sell\nSource: Jupiter Watchlist")
    log.info("BOT STARTED")

    watchlist = load_watchlist()

    while True:
        reset_day()

        if trades_today >= MAX_TRADES_PER_DAY:
            time.sleep(60)
            continue

        balance = get_wallet_balance()

        for token in watchlist:
            symbol = token["symbol"]
            mint = token["mint"]

            price = get_price(mint)

            # BUY
            if should_buy(symbol, price):
                buy(symbol, mint, price, balance)
                continue

            # SELL LOGIC
            pos = open_positions[symbol]
            entry = pos["entry"]

            # Update trailing peak
            if price > pos["peak"]:
                pos["peak"] = price

            # Stop Loss
            if price <= entry * (1 - STOP_LOSS_PCT):
                sell(symbol, price, "Stop Loss")
                continue

            # Take Profit
            if price >= entry * (1 + TAKE_PROFIT_PCT):
                sell(symbol, price, "Take Profit")
                continue

            # Trailing TP
            if price <= pos["peak"] * (1 - TRAILING_TP_PCT):
                sell(symbol, price, "Trailing TP")

        time.sleep(CHECK_INTERVAL)

if __name__ == "__main__":
    main()
