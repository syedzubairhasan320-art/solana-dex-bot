#!/usr/bin/env python3
"""
FINAL SOLANA DEX + JUPITER TRADING BOT (STABLE)

A) Auto Buy
B) Auto PnL Update (SOL based)
C) DexScreener Discovery (rate-limited)
D) Jupiter v6 Execution ONLY
E) Telegram Alerts (NO spam)
F) Graceful Shutdown Alert
"""

# ===================== IMPORTS =====================
import os
import time
import json
import base64
import logging
import requests
import signal
import sys
from datetime import datetime, timezone
from dotenv import load_dotenv

from solana.rpc.api import Client
from solders.keypair import Keypair
from solders.transaction import VersionedTransaction
from solders.pubkey import Pubkey

# ===================== ENV =====================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

RPC_URL = os.getenv("RPC_URL")
PRIVATE_KEY = os.getenv("PRIVATE_KEY")
TG_TOKEN = os.getenv("TG_TOKEN")
TG_CHAT_ID = os.getenv("TG_CHAT_ID")

TRADE_AMOUNT_SOL = float(os.getenv("TRADE_AMOUNT_SOL", "0.02"))

# ===================== CONSTANTS =====================
SCAN_INTERVAL = 60            # seconds
PNL_UPDATE_INTERVAL = 300     # seconds

MAX_OPEN_TRADES = 2
MAX_TRADES_PER_DAY = 5

MIN_LIQ_USD = 50_000
MIN_SCORE = 60
AGE_MIN_DAYS = 0
AGE_MAX_DAYS = 14

SOL_MINT = "So11111111111111111111111111111111111111112"
LAMPORTS_PER_SOL = 1_000_000_000

DEX_API = "https://api.dexscreener.com/latest/dex/pairs/solana"

# ===================== LOGGING =====================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("bot.log")
    ]
)
log = logging.getLogger("BOT")

# ===================== VALIDATION =====================
if not RPC_URL or not PRIVATE_KEY:
    raise SystemExit("❌ RPC_URL or PRIVATE_KEY missing")

client = Client(RPC_URL)

# ===================== WALLET =====================
def load_keypair(pk: str) -> Keypair:
    pk = pk.strip()
    if pk.startswith("["):
        return Keypair.from_bytes(bytes(json.loads(pk)))
    return Keypair.from_base58_string(pk)

kp = load_keypair(PRIVATE_KEY)
WALLET_PUBKEY = kp.pubkey()

# ===================== TELEGRAM =====================
def tg(msg: str):
    if not TG_TOKEN or not TG_CHAT_ID:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
            json={"chat_id": TG_CHAT_ID, "text": msg},
            timeout=10
        )
    except Exception:
        pass

# ===================== SHUTDOWN ALERT =====================
def shutdown_handler(sig, frame):
    tg("🛑 BOT STOPPED / VPS SHUTDOWN")
    log.warning("BOT STOPPED")
    sys.exit(0)

signal.signal(signal.SIGINT, shutdown_handler)
signal.signal(signal.SIGTERM, shutdown_handler)

# ===================== HELPERS =====================
def safe_json(resp):
    try:
        if not resp or "json" not in resp.headers.get("Content-Type", ""):
            return None
        return resp.json()
    except Exception:
        return None

# ===================== TOKEN AGE =====================
def get_token_age_days(mint: str) -> int:
    try:
        sigs = client.get_signatures_for_address(
            Pubkey.from_string(mint), limit=1
        ).value
        if not sigs:
            return 999

        block_time = client.get_block_time(sigs[0].slot).value
        if not block_time:
            return 999

        return int((time.time() - block_time) / 86400)
    except Exception:
        return 999

# ===================== DEX DISCOVERY =====================
def fetch_dex_pairs():
    try:
        r = requests.get(
            DEX_API,
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=15
        )
        data = safe_json(r)
        return data.get("pairs", []) if data else []
    except Exception:
        return []

# ===================== JUPITER =====================
def jupiter_quote(input_mint, output_mint, lamports):
    try:
        r = requests.get(
            "https://quote-api.jup.ag/v6/quote",
            params={
                "inputMint": input_mint,
                "outputMint": output_mint,
                "amount": lamports,
                "slippageBps": 100
            },
            timeout=15
        )
        return safe_json(r)
    except Exception:
        return None

def jupiter_swap(quote):
    try:
        r = requests.post(
            "https://quote-api.jup.ag/v6/swap",
            json={
                "quoteResponse": quote,
                "userPublicKey": str(WALLET_PUBKEY),
                "wrapAndUnwrapSol": True
            },
            timeout=20
        )
        data = safe_json(r)
        if not data:
            return None

        tx = VersionedTransaction.from_bytes(
            base64.b64decode(data["swapTransaction"])
        )
        tx.sign([kp])
        return client.send_raw_transaction(
            tx.serialize(),
            skip_preflight=True
        )
    except Exception:
        return None

# ===================== SCORE =====================
def calc_score(pair):
    score = 0

    liq = pair.get("liquidity", {}).get("usd", 0)
    vol = pair.get("volume", {}).get("h24", 0)
    change = pair.get("priceChange", {}).get("h1", 0)

    if liq >= 200_000: score += 25
    elif liq >= 100_000: score += 20
    elif liq >= 50_000: score += 15

    if vol >= 500_000: score += 20
    elif vol >= 200_000: score += 15

    if change >= 10: score += 20
    elif change >= 5: score += 10

    return score

# ===================== STATE =====================
open_trades = {}
trades_today = 0
current_day = datetime.now(timezone.utc).date()
last_pnl_update = 0

# ===================== MAIN =====================
def main():
    global trades_today, current_day, last_pnl_update

    tg("🚀 SOLANA BOT STARTED")
    log.info("BOT STARTED")

    while True:
        try:
            today = datetime.now(timezone.utc).date()
            if today != current_day:
                trades_today = 0
                current_day = today

            pairs = fetch_dex_pairs()
            log.info("SCAN %d PAIRS", len(pairs))

            for p in pairs:
                if len(open_trades) >= MAX_OPEN_TRADES:
                    break
                if trades_today >= MAX_TRADES_PER_DAY:
                    break

                base = p.get("baseToken", {})
                mint = base.get("address")
                symbol = base.get("symbol")

                if not mint or not symbol:
                    continue
                if symbol in open_trades:
                    continue

                age = get_token_age_days(mint)
                if age < AGE_MIN_DAYS or age > AGE_MAX_DAYS:
                    continue

                score = calc_score(p)
                if score < MIN_SCORE:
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
                    "entry_sol": TRADE_AMOUNT_SOL
                }
                trades_today += 1

                tg(f"🟢 BUY {symbol}\n{TRADE_AMOUNT_SOL} SOL\nTX: {sig}")
                log.info("BUY %s", symbol)

            # ===== PNL UPDATE =====
            if time.time() - last_pnl_update >= PNL_UPDATE_INTERVAL:
                last_pnl_update = time.time()
                for sym, pos in open_trades.items():
                    quote = jupiter_quote(
                        pos["mint"],
                        SOL_MINT,
                        LAMPORTS_PER_SOL
                    )
                    if not quote:
                        continue

                    cur_sol = int(quote["outAmount"]) / LAMPORTS_PER_SOL
                    pnl = ((cur_sol - pos["entry_sol"]) / pos["entry_sol"]) * 100
                    tg(f"📊 {sym} PnL: {pnl:.2f}%")

            time.sleep(SCAN_INTERVAL)

        except Exception as e:
            log.exception("MAIN LOOP ERROR")
            tg("❌ BOT ERROR – CHECK VPS LOGS")
            time.sleep(15)

if __name__ == "__main__":
    main()
