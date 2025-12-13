#!/usr/bin/env python3
# Solana DEX Trading Bot - Stable Debug Version

import os
import time
import json
import logging
import requests
from datetime import datetime, timezone

from dotenv import load_dotenv
from solana.rpc.api import Client

# ===================== LOAD ENV =====================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

RPC_URL = os.getenv("RPC_URL")
WALLET_ADDRESS = os.getenv("WALLET_ADDRESS")

TG_TOKEN = os.getenv("TG_TOKEN")
TG_CHAT_ID = os.getenv("TG_CHAT_ID")

# ===================== VALIDATION =====================
if not RPC_URL:
    raise RuntimeError("RPC_URL missing in .env")

if not TG_TOKEN or not TG_CHAT_ID:
    raise RuntimeError("Telegram credentials missing")

# ===================== CONFIG =====================
MIN_LIQUIDITY_USD = 50000
AGE_MIN_DAYS = 0
AGE_MAX_DAYS = 14
SCORE_MIN = 60

TRADE_AMOUNT_USD = float(os.getenv("TRADE_AMOUNT_USD", 10))
MAX_OPEN_TRADES = int(os.getenv("MAX_OPEN_TRADES", 2))
MAX_TRADES_PER_DAY = int(os.getenv("MAX_TRADES_PER_DAY", 5))

KILL_SWITCH_PERCENT = int(os.getenv("KILL_SWITCH_PERCENT", 10))

SCAN_INTERVAL = 20  # seconds

# ===================== LOGGING =====================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("bot.log")
    ]
)

log = logging.getLogger("SOLANA_BOT")

# ===================== CLIENT =====================
client = Client(RPC_URL)

# ===================== TELEGRAM =====================
def tg_send(msg: str):
    try:
        url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
        payload = {
            "chat_id": TG_CHAT_ID,
            "text": msg,
            "parse_mode": "HTML"
        }
        r = requests.post(url, json=payload, timeout=10)
        if r.status_code != 200:
            log.warning("Telegram failed: %s", r.text)
    except Exception as e:
        log.warning("Telegram exception: %s", e)

# ===================== PLACEHOLDER DATA =====================
def fetch_new_tokens():
    """
    Replace this with Birdeye / DexScreener later.
    Currently MOCK data for stability.
    """
    return [
        {
            "symbol": "TEST",
            "liquidity": 82000,
            "age_days": 5,
            "score": 67,
            "price": 0.0023
        }
    ]

# ===================== FILTER LOGIC =====================
def token_passes(token):
    reasons = []

    if token["liquidity"] < MIN_LIQUIDITY_USD:
        reasons.append("low_liquidity")

    if not (AGE_MIN_DAYS <= token["age_days"] <= AGE_MAX_DAYS):
        reasons.append("age_outside_range")

    if token["score"] < SCORE_MIN:
        reasons.append("low_score")

    if reasons:
        log.info(
            "REJECT %s | reasons=%s | liq=%s age=%s score=%s",
            token["symbol"], reasons,
            token["liquidity"], token["age_days"], token["score"]
        )
        return False

    log.info(
        "PASS %s | liq=%s age=%s score=%s",
        token["symbol"], token["liquidity"],
        token["age_days"], token["score"]
    )
    return True

# ===================== TRADE ENGINE (SAFE MOCK) =====================
open_trades = 0
trades_today = 0
day_marker = datetime.now(timezone.utc).date()

def reset_daily():
    global trades_today, day_marker
    today = datetime.now(timezone.utc).date()
    if today != day_marker:
        trades_today = 0
        day_marker = today

def execute_trade(token):
    global open_trades, trades_today

    if open_trades >= MAX_OPEN_TRADES:
        log.info("SKIP trade: max open trades reached")
        return

    if trades_today >= MAX_TRADES_PER_DAY:
        log.info("SKIP trade: daily limit reached")
        return

    open_trades += 1
    trades_today += 1

    log.info("TRADE OPEN %s | price=%s", token["symbol"], token["price"])
    tg_send(
        f"🚀 <b>TRADE OPEN</b>\n"
        f"Token: {token['symbol']}\n"
        f"Price: {token['price']}\n"
        f"Liquidity: ${token['liquidity']}\n"
        f"Age: {token['age_days']} days\n"
        f"Score: {token['score']}"
    )

    # Mock holding
    time.sleep(5)

    open_trades -= 1
    log.info("TRADE CLOSE %s", token["symbol"])
    tg_send(f"✅ <b>TRADE CLOSED</b>\nToken: {token['symbol']}")

# ===================== MAIN LOOP =====================
def main():
    tg_send("🚀 Solana DEX Bot Started (DEBUG MODE)")
    log.info("Bot started | Wallet=%s", WALLET_ADDRESS)

    while True:
        try:
            reset_daily()

            tokens = fetch_new_tokens()
            log.info("SCAN: found %d tokens", len(tokens))

            for token in tokens:
                if token_passes(token):
                    execute_trade(token)

            time.sleep(SCAN_INTERVAL)

        except Exception as e:
            log.exception("MAIN LOOP ERROR")
            tg_send(f"❌ Bot error: {str(e)}")
            time.sleep(10)

# ===================== ENTRY =====================
if __name__ == "__main__":
    main()
