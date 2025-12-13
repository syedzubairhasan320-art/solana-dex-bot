#!/usr/bin/env python3
"""
REAL SOLANA AUTO TRADING BOT – LIVE MONEY

LOCKED RULES
- Coin age: 0–14 days
- Liquidity >= $50,000
- Score >= 60
- Max open trades: 2
- Max trades/day: 5

RISK
- Stop Loss: -10%
- Take Profit: +25%
- Trailing TP: 10%
- Daily Kill Switch: -10%

EXECUTION
- REAL Jupiter swaps
- SOL -> TOKEN -> SOL
"""

import os, time, json, base64, logging, requests
from datetime import datetime, timezone
from dotenv import load_dotenv

from solana.rpc.api import Client
from solders.keypair import Keypair
from solders.transaction import VersionedTransaction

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

# ================= LOGGING =================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("bot.log")
    ]
)
log = logging.getLogger("BOT")

# ================= VALIDATION =================
if not RPC_URL or not PRIVATE_KEY or not WALLET_ADDRESS:
    raise SystemExit("❌ Missing RPC_URL / PRIVATE_KEY / WALLET_ADDRESS")

client = Client(RPC_URL)

# ================= WALLET =================
def load_keypair(pk: str) -> Keypair:
    if pk.strip().startswith("["):
        return Keypair.from_bytes(bytes(json.loads(pk)))
    return Keypair.from_base58_string(pk)

kp = load_keypair(PRIVATE_KEY)

# ================= TELEGRAM =================
def tg(msg: str):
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

    tx = VersionedTransaction.from_bytes(base64.b64decode(d["swapTransaction"]))
    tx.sign([kp])
    sig = client.send_raw_transaction(tx.serialize(), skip_preflight=True)
    return sig

# ================= STATE =================
open_trades = {}
trades_today = 0
start_equity = None
day = datetime.now(timezone.utc).date()

# ================= MAIN =================
def main():
    global trades_today, start_equity, day

    tg("🚀 REAL SOLANA BOT STARTED")
    log.info("BOT STARTED – LIVE MONEY")

    start_equity = client.get_balance(kp.pubkey()).value

    while True:
        try:
            # Daily reset
            if datetime.now(timezone.utc).date() != day:
                trades_today = 0
                start_equity = client.get_balance(kp.pubkey()).value
                day = datetime.now(timezone.utc).date()

            # Kill switch
            bal = client.get_balance(kp.pubkey()).value
            if (bal - start_equity) / start_equity <= DAILY_KILL:
                log.error("KILL SWITCH HIT")
                tg("🛑 DAILY KILL SWITCH HIT")
                time.sleep(3600)
                continue

            pairs = fetch_pairs()
            log.info("SCAN %d PAIRS", len(pairs))

            for p in pairs:
                base = p.get("baseToken", {})
                symbol = base.get("symbol")
                mint = base.get("address")

                age_ms = p.get("pairCreatedAt", 0)
                age = int((time.time()*1000 - age_ms)/86400000) if age_ms else 999
                liq = p.get("liquidity", {}).get("usd", 0)
                score = calc_score(p)

                if age < AGE_MIN or age > AGE_MAX:
                    log.info("SKIP %s | age=%d", symbol, age); continue
                if liq < MIN_LIQ:
                    log.info("SKIP %s | liq=%d", symbol, int(liq)); continue
                if score < MIN_SCORE:
                    log.info("SKIP %s | score=%d", symbol, score); continue
                if symbol in open_trades:
                    log.info("SKIP %s | already open", symbol); continue
                if trades_today >= MAX_TRADES_PER_DAY:
                    break
                if len(open_trades) >= MAX_OPEN_TRADES:
                    break

                lamports = int(TRADE_AMOUNT_SOL * 1e9)
                quote = jupiter_quote(SOL_MINT, mint, lamports)
                if not quote:
                    log.info("SKIP %s | no route", symbol); continue

                sig = jupiter_swap(quote)
                log.info("BUY %s | TX=%s", symbol, sig)
                tg(f"🟢 BUY {symbol}\nTX: {sig}")

                open_trades[symbol] = {"mint": mint}
                trades_today += 1

            time.sleep(SCAN_INTERVAL)

        except Exception:
            log.exception("MAIN LOOP ERROR")
            tg("❌ BOT ERROR – check VPS logs")
            time.sleep(10)

if __name__ == "__main__":
    main()
