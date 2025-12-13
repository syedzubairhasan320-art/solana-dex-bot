#!/usr/bin/env python3
"""
REAL SOLANA AUTO TRADING BOT – LIVE MONEY

RULES (LOCKED)
- Coin age: 0–14 days
- Liquidity >= 50,000 USD
- Score >= 60
- Max open trades: 2
- Max trades/day: 5

RISK
- Stop Loss: -10%
- Take Profit: +25%
- Trailing TP: 10%
- Daily Kill Switch: -10% equity

EXECUTION
- Jupiter REAL swaps
- SOL -> TOKEN -> SOL
"""

import os, time, json, base64, logging, requests
from datetime import datetime, timezone
from dotenv import load_dotenv
from solana.rpc.api import Client
from solana.keypair import Keypair
from solana.transaction import Transaction

# ================= ENV =================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

RPC_URL = os.getenv("RPC_URL")
PRIVATE_KEY = os.getenv("PRIVATE_KEY")
WALLET_ADDRESS = os.getenv("WALLET_ADDRESS")

TRADE_AMOUNT_SOL = float(os.getenv("TRADE_AMOUNT_SOL", "0.02"))

TG_TOKEN = os.getenv("TG_TOKEN")
TG_CHAT_ID = os.getenv("TG_CHAT_ID")

# ================= CONSTANTS =================
AGE_MIN = 0
AGE_MAX = 14
MIN_LIQ = 50000
MIN_SCORE = 60

MAX_OPEN_TRADES = 2
MAX_TRADES_PER_DAY = 5

STOP_LOSS = -0.10
TAKE_PROFIT = 0.25
TRAILING_TP = 0.10
DAILY_KILL = -0.10

SCAN_INTERVAL = 30
SOL_MINT = "So11111111111111111111111111111111111111112"

# ================= LOG =================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
log = logging.getLogger("BOT")

# ================= VALIDATION =================
if not RPC_URL or not PRIVATE_KEY or not WALLET_ADDRESS:
    raise SystemExit("Missing RPC_URL / PRIVATE_KEY / WALLET_ADDRESS")

client = Client(RPC_URL)

# ================= WALLET =================
def load_keypair(pk):
    if pk.strip().startswith("["):
        return Keypair.from_secret_key(bytes(json.loads(pk)))
    return Keypair.from_base58_string(pk)

kp = load_keypair(PRIVATE_KEY)

# ================= TELEGRAM =================
def tg(msg):
    if not TG_TOKEN or not TG_CHAT_ID:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
            json={"chat_id": TG_CHAT_ID, "text": msg},
            timeout=10,
        )
    except:
        pass

# ================= HELPERS =================
def safe_json(r):
    try:
        return r.json() if r and r.text else None
    except:
        return None

def calc_score(p):
    score = 10
    liq = p.get("liquidity", {}).get("usd", 0)
    vol = p.get("volume", {}).get("h24", 0)
    mom = p.get("priceChange", {}).get("h1", 0)
    socials = p.get("info", {}).get("socials", [])

    if liq >= 200000: score += 25
    elif liq >= 100000: score += 20
    elif liq >= 50000: score += 15

    if vol >= 500000: score += 25
    elif vol >= 200000: score += 18
    elif vol >= 100000: score += 12

    if mom >= 10: score += 20
    elif mom >= 5: score += 12

    if len(socials) >= 3: score += 15
    elif len(socials) >= 1: score += 8

    return score

# ================= DATA =================
def fetch_pairs():
    r = requests.get(
        "https://api.dexscreener.com/latest/dex/pairs/solana",
        timeout=15,
    )
    d = safe_json(r)
    return d.get("pairs", []) if d else []

# ================= JUPITER =================
def jupiter_quote(inp, out, amt):
    r = requests.get(
        "https://quote-api.jup.ag/v6/quote",
        params={
            "inputMint": inp,
            "outputMint": out,
            "amount": amt,
            "slippageBps": 100,
        },
        timeout=15,
    )
    return safe_json(r)

def jupiter_swap(quote):
    r = requests.post(
        "https://quote-api.jup.ag/v6/swap",
        json={
            "quoteResponse": quote,
            "userPublicKey": WALLET_ADDRESS,
            "wrapAndUnwrapSol": True,
        },
        timeout=20,
    )
    d = safe_json(r)
    if not d:
        return None

    tx = Transaction.deserialize(base64.b64decode(d["swapTransaction"]))
    tx.sign(kp)
    return client.send_transaction(tx, kp, opts={"skip_preflight": True})

# ================= STATE =================
open_trades = {}
trades_today = 0
start_equity = None
day = datetime.now(timezone.utc).date()

# ================= MAIN =================
def main():
    global trades_today, start_equity, day

    tg("🚀 REAL SOLANA BOT LIVE")
    log.info("BOT STARTED – REAL MONEY")

    start_equity = client.get_balance(kp.public_key)["result"]["value"]

    while True:
        try:
            # Daily reset
            if datetime.now(timezone.utc).date() != day:
                trades_today = 0
                start_equity = client.get_balance(kp.public_key)["result"]["value"]
                day = datetime.now(timezone.utc).date()

            # Kill switch
            bal = client.get_balance(kp.public_key)["result"]["value"]
            if (bal - start_equity) / start_equity <= DAILY_KILL:
                tg("🛑 DAILY KILL SWITCH HIT")
                log.error("KILL SWITCH ACTIVATED")
                time.sleep(3600)
                continue

            pairs = fetch_pairs()
            log.info("SCAN %d PAIRS", len(pairs))

            # ===== ENTRY =====
            for p in pairs:
                if len(open_trades) >= MAX_OPEN_TRADES:
                    break
                if trades_today >= MAX_TRADES_PER_DAY:
                    break

                base = p.get("baseToken", {})
                symbol = base.get("symbol")
                mint = base.get("address")

                if not symbol or not mint or symbol in open_trades:
                    continue

                age_ms = p.get("pairCreatedAt", 0)
                age = int((time.time()*1000 - age_ms)/86400000) if age_ms else 999
                liq = p.get("liquidity", {}).get("usd", 0)
                price = float(p.get("priceUsd", 0) or 0)
                score = calc_score(p)

                if not (AGE_MIN <= age <= AGE_MAX):
                    continue
                if liq < MIN_LIQ or score < MIN_SCORE:
                    continue

                lamports = int(TRADE_AMOUNT_SOL * 1e9)
                quote = jupiter_quote(SOL_MINT, mint, lamports)
                if not quote:
                    continue

                tx = jupiter_swap(quote)
                log.info("BUY %s TX=%s", symbol, tx)
                tg(f"🟢 BUY {symbol}\nTX: {tx}")

                open_trades[symbol] = {
                    "mint": mint,
                    "entry": price,
                    "peak": price,
                }
                trades_today += 1

            # ===== EXIT =====
            for sym, t in list(open_trades.items()):
                p = next((x for x in pairs if x.get("baseToken", {}).get("symbol") == sym), None)
                if not p:
                    continue

                price = float(p.get("priceUsd", 0) or 0)
                entry = t["entry"]
                change = (price - entry) / entry

                t["peak"] = max(t["peak"], price)
                trail = (price - t["peak"]) / t["peak"]

                exit_reason = None
                if change <= STOP_LOSS:
                    exit_reason = "STOP LOSS"
                elif change >= TAKE_PROFIT and trail <= -TRAILING_TP:
                    exit_reason = "TRAIL TP"

                if exit_reason:
                    quote = jupiter_quote(t["mint"], SOL_MINT, int(1e9))
                    tx = jupiter_swap(quote)
                    log.info("SELL %s | %s TX=%s", sym, exit_reason, tx)
                    tg(f"🔴 SELL {sym}\n{exit_reason}\nTX: {tx}")
                    del open_trades[sym]

            time.sleep(SCAN_INTERVAL)

        except Exception as e:
            log.exception("ERROR")
            tg(f"❌ BOT ERROR: {e}")
            time.sleep(10)

if __name__ == "__main__":
    main()
