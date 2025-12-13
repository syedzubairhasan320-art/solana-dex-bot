import asyncio
import time
import os
import math
import requests
from dotenv import load_dotenv
from solana.rpc.api import Client

# ================= LOAD ENV =================
load_dotenv()

RPC_URL = os.getenv("RPC_URL")
WALLET_ADDRESS = os.getenv("WALLET_ADDRESS")
TRADE_AMOUNT_USD = float(os.getenv("TRADE_AMOUNT_USD", 10))
MAX_OPEN_TRADES = int(os.getenv("MAX_OPEN_TRADES", 2))

MIN_LIQUIDITY_USD = float(os.getenv("MIN_LIQUIDITY_USD", 50000))
AGE_MIN_DAYS = int(os.getenv("AGE_MIN_DAYS", 1))
AGE_MAX_DAYS = int(os.getenv("AGE_MAX_DAYS", 10))
SOCIAL_SCORE_MIN = int(os.getenv("SOCIAL_SCORE_MIN", 50))
KILL_SWITCH_PERCENT = float(os.getenv("KILL_SWITCH_PERCENT", 10))

TG_TOKEN = os.getenv("TG_TOKEN")
TG_CHAT_ID = os.getenv("TG_CHAT_ID")

client = Client(RPC_URL)

# ================= GLOBAL STATE =================
open_trades = {}
starting_equity = None
running = True

# ================= TELEGRAM =================
def tg(msg):
    try:
        url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
        requests.post(url, json={"chat_id": TG_CHAT_ID, "text": msg})
    except:
        pass

# ================= HELPERS =================
def get_wallet_balance():
    bal = client.get_balance(WALLET_ADDRESS)
    return bal.value / 1e9 if bal.value else 0

def kill_switch_triggered(current_balance):
    drop = (starting_equity - current_balance) / starting_equity * 100
    return drop >= KILL_SWITCH_PERCENT

# ================= DATA FETCHERS =================
def fetch_dex_pairs():
    url = "https://api.dexscreener.com/latest/dex/pairs/solana"
    r = requests.get(url, timeout=10)
    return r.json().get("pairs", [])

def age_in_days(pair):
    created = pair.get("pairCreatedAt", 0) / 1000
    return (time.time() - created) / 86400

def social_score(pair):
    socials = pair.get("info", {}).get("socials", [])
    return min(len(socials) * 25, 100)

def whale_safe(pair):
    holders = pair.get("info", {}).get("holders", [])
    for h in holders[:3]:
        if h.get("share", 0) > 40:
            return False
    return True

# ================= ENTRY FILTER =================
def is_valid_candidate(pair):
    age = age_in_days(pair)
    liq = pair.get("liquidity", {}).get("usd", 0)
    score = social_score(pair)

    if age < AGE_MIN_DAYS or age > AGE_MAX_DAYS:
        return False
    if liq < MIN_LIQUIDITY_USD:
        return False
    if score < SOCIAL_SCORE_MIN:
        return False
    if not whale_safe(pair):
        return False
    if len(open_trades) >= MAX_OPEN_TRADES:
        return False

    return True

# ================= TRADE LOGIC =================
async def enter_trade(pair):
    symbol = pair["baseToken"]["symbol"]
    price = float(pair["priceUsd"])

    open_trades[symbol] = {
        "entry": price,
        "amount": TRADE_AMOUNT_USD / price,
        "tp1": False,
        "high": price
    }

    tg(f"🟢 ENTRY\n{symbol}\nPrice: {price:.6f}")

async def manage_trade(symbol, price):
    trade = open_trades[symbol]
    entry = trade["entry"]

    trade["high"] = max(trade["high"], price)

    # Partial TP at +25%
    if not trade["tp1"] and price >= entry * 1.25:
        trade["tp1"] = True
        tg(f"🟡 PARTIAL TP\n{symbol}\n+25% booked")

    # Trailing stop (20% from high)
    if trade["tp1"]:
        if price <= trade["high"] * 0.80:
            tg(f"🔴 EXIT (TRAIL)\n{symbol}")
            del open_trades[symbol]

    # Hard stop -15%
    if price <= entry * 0.85:
        tg(f"🔴 STOP LOSS\n{symbol}")
        del open_trades[symbol]

# ================= MAIN LOOP =================
async def main():
    global starting_equity, running

    starting_equity = get_wallet_balance()
    tg("🚀 Solana DEX Bot Started")

    while running:
        balance = get_wallet_balance()
        if kill_switch_triggered(balance):
            tg("⛔ KILL SWITCH ACTIVATED\nBot stopped")
            break

        pairs = fetch_dex_pairs()

        for pair in pairs:
            if not running:
                break

            if is_valid_candidate(pair):
                symbol = pair["baseToken"]["symbol"]
                if symbol not in open_trades:
                    await enter_trade(pair)

        # Manage open trades
        for pair in pairs:
            symbol = pair["baseToken"]["symbol"]
            if symbol in open_trades:
                price = float(pair["priceUsd"])
                await manage_trade(symbol, price)

        await asyncio.sleep(5)

# ================= RUN =================
if __name__ == "__main__":
    asyncio.run(main())
