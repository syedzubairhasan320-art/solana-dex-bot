#!/usr/bin/env python3
"""
OPTION A – FINAL SOLANA TRADING BOT (STABLE)

Discovery  : DexScreener (SAFE)
Execution  : Jupiter v6 ONLY

NO token.jup.ag
NO dead endpoints
NO Telegram spam
"""

import os, time, json, base64, logging, requests, signal, sys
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
TG_TOKEN = os.getenv("TG_TOKEN")
TG_CHAT_ID = os.getenv("TG_CHAT_ID")

TRADE_AMOUNT_SOL = float(os.getenv("TRADE_AMOUNT_SOL", "0.02"))

if not RPC_URL or not PRIVATE_KEY:
    raise SystemExit("❌ RPC_URL / PRIVATE_KEY missing")

# ================= CONSTANTS =================
SOL_MINT = "So11111111111111111111111111111111111111112"
LAMPORTS_PER_SOL = 1_000_000_000

MIN_LIQ_USD = 50_000
MAX_TOKEN_AGE_DAYS = 14
MAX_OPEN_TRADES = 2
MAX_TRADES_PER_DAY = 5

SCAN_INTERVAL = 60

DEX_API = "https://api.dexscreener.com/latest/dex/pairs/solana"

# ================= LOGGING =================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
log = logging.getLogger("BOT")

# ================= CLIENT =================
client = Client(RPC_URL)

def load_keypair(pk: str) -> Keypair:
    if pk.strip().startswith("["):
        return Keypair.from_bytes(bytes(json.loads(pk)))
    return Keypair.from_base58_string(pk)

kp = load_keypair(PRIVATE_KEY)
WALLET = str(kp.pubkey())

# ================= TELEGRAM =================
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

# ================= SAFE EXIT =================
def shutdown(sig, frame):
    tg("🛑 BOT STOPPED SAFELY")
    sys.exit(0)

signal.signal(signal.SIGTERM, shutdown)
signal.signal(signal.SIGINT, shutdown)

# ================= HELPERS =================
def safe_json(r):
    try:
        if r and "json" in r.headers.get("Content-Type", ""):
            return r.json()
    except:
        pass
    return None

# ================= DEX DISCOVERY =================
def fetch_pairs():
    try:
        r = requests.get(
            DEX_API,
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10
        )
        data = safe_json(r)
        return data.get("pairs", []) if data else []
    except:
        return []

# ================= JUPITER =================
def jupiter_quote(inp, out, lamports):
    try:
        r = requests.get(
            "https://quote-api.jup.ag/v6/quote",
            params={
                "inputMint": inp,
                "outputMint": out,
                "amount": lamports,
                "slippageBps": 100,
            },
            timeout=10,
        )
        return safe_json(r)
    except:
        return None

def jupiter_swap(quote):
    try:
        r = requests.post(
            "https://quote-api.jup.ag/v6/swap",
            json={
                "quoteResponse": quote,
                "userPublicKey": WALLET,
                "wrapAndUnwrapSol": True,
            },
            timeout=15,
        )
        data = safe_json(r)
        if not data:
            return None

        tx = VersionedTransaction.from_bytes(
            base64.b64decode(data["swapTransaction"])
        )
        tx.sign([kp])
        return client.send_raw_transaction(tx.serialize(), skip_preflight=True)
    except:
        return None

# ================= STATE =================
open_trades = {}
trades_today = 0
current_day = datetime.now(timezone.utc).date()

# ================= MAIN =================
def main():
    global trades_today, current_day

    tg("🚀 SOLANA BOT STARTED (OPTION A)")
    log.info("BOT STARTED")

    while True:
        try:
            today = datetime.now(timezone.utc).date()
            if today != current_day:
                trades_today = 0
                current_day = today

            pairs = fetch_pairs()
            log.info("SCAN %d PAIRS", len(pairs))

            for p in pairs:
                if len(open_trades) >= MAX_OPEN_TRADES:
                    break
                if trades_today >= MAX_TRADES_PER_DAY:
                    break

                base = p.get("baseToken", {})
                symbol = base.get("symbol")
                mint = base.get("address")

                if not symbol or not mint:
                    continue
                if symbol in open_trades:
                    continue

                liq = p.get("liquidity", {}).get("usd", 0)
                created = p.get("pairCreatedAt", 0)
                age_days = int((time.time()*1000 - created) / 86400000) if created else 999

                if liq < MIN_LIQ_USD or age_days > MAX_TOKEN_AGE_DAYS:
                    continue

                lamports = int(TRADE_AMOUNT_SOL * LAMPORTS_PER_SOL)
                quote = jupiter_quote(SOL_MINT, mint, lamports)
                if not quote:
                    continue

                sig = jupiter_swap(quote)
                if not sig:
                    continue

                open_trades[symbol] = {
                    "mint": mint,
                    "entry_sol": TRADE_AMOUNT_SOL,
                    "time": time.time()
                }
                trades_today += 1

                log.info("BUY %s | %s", symbol, sig)
                tg(f"🟢 BUY {symbol}\n{sig}")

            time.sleep(SCAN_INTERVAL)

        except Exception as e:
            log.exception("MAIN LOOP ERROR")
            tg("❌ BOT ERROR – CHECK VPS LOG")
            time.sleep(15)

if __name__ == "__main__":
    main()
