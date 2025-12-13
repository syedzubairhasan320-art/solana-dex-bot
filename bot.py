#!/usr/bin/env python3
"""
REAL SOLANA AUTO TRADING BOT – LIVE MONEY

LOCKED RULES
- Coin age: 0–14 days
- Liquidity >= $50,000
- Score >= 60
- Max open trades: 2
- Max trades/day: 5

EXECUTION
- REAL Jupiter v6 swaps
- SOL -> TOKEN
- Telegram PnL updates (rate-limited)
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
TRADE_AMOUNT_SOL = float(os.getenv("TRADE_AMOUNT_SOL", "0.02"))

TG_TOKEN = os.getenv("TG_TOKEN")
TG_CHAT_ID = os.getenv("TG_CHAT_ID")

# ================= CONFIG =================
AGE_MIN, AGE_MAX = 0, 14
MIN_LIQ = 50_000
MIN_SCORE = 60

MAX_OPEN_TRADES = 2
MAX_TRADES_PER_DAY = 5

SCAN_INTERVAL = 30
PNL_PUSH_INTERVAL = 300  # 5 min

SOL_MINT = "So11111111111111111111111111111111111111112"

# ================= LOGGING =================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[logging.StreamHandler(), logging.FileHandler("bot.log")]
)
log = logging.getLogger("BOT")

# ================= VALIDATION =================
if not RPC_URL or not PRIVATE_KEY:
    raise SystemExit("❌ Missing RPC_URL / PRIVATE_KEY")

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
        if not r or "json" not in r.headers.get("Content-Type", ""):
            return None
        return r.json()
    except:
        return None

def calc_score(p):
    score = 10
    liq = p.get("liquidity", {}).get("usd", 0)
    vol = p.get("volume", {}).get("h24", 0)
    mom = p.get("priceChange", {}).get("h1", 0)

    if liq >= 200_000: score += 25
    elif liq >= 100_000: score += 20
    elif liq >= 50_000: score += 15

    if vol >= 500_000: score += 25
    elif vol >= 200_000: score += 18
    elif vol >= 100_000: score += 12

    if mom >= 10: score += 20
    elif mom >= 5: score += 12

    return score

# ================= DATA (VPS SAFE) =================
def fetch_pairs():
    r = requests.get(
        "https://api.dexscreener.com/latest/dex/pairs/solana",
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=15,
    )
    data = safe_json(r)
    return data.get("pairs", []) if data else []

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
            "userPublicKey": str(kp.pubkey()),
            "wrapAndUnwrapSol": True,
        },
        timeout=20,
    )
    data = safe_json(r)
    if not data:
        return None

    tx = VersionedTransaction.from_bytes(
        base64.b64decode(data["swapTransaction"])
    )
    tx.sign([kp])
    return client.send_raw_transaction(tx.serialize(), skip_preflight=True)

# ================= STATE =================
open_trades = {}
trades_today = 0
day = datetime.now(timezone.utc).date()
last_pnl_push = 0

# ================= MAIN =================
def main():
    global trades_today, day, last_pnl_push

    tg("🚀 SOLANA BOT LIVE – REAL MONEY")
    log.info("BOT STARTED – LIVE MONEY")

    while True:
        try:
            if datetime.now(timezone.utc).date() != day:
                trades_today = 0
                day = datetime.now(timezone.utc).date()

            pairs = fetch_pairs()
            log.info("SCAN %d TOKENS", len(pairs))

            for p in pairs:
                base = p.get("baseToken", {})
                symbol = base.get("symbol")
                mint = base.get("address")

                if not symbol or not mint:
                    continue

                age_ms = p.get("pairCreatedAt", 0)
                age = int((time.time()*1000 - age_ms)/86400000) if age_ms else 999
                liq = p.get("liquidity", {}).get("usd", 0)
                price = float(p.get("priceUsd", 0) or 0)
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

                open_trades[symbol] = price
                trades_today += 1

            # ===== PNL (RATE LIMITED) =====
            now = time.time()
            if open_trades and now - last_pnl_push >= PNL_PUSH_INTERVAL:
                for sym, entry in open_trades.items():
                    cur = next(
                        (float(x.get("priceUsd", 0)) for x in pairs
                         if x.get("baseToken", {}).get("symbol") == sym),
                        None
                    )
                    if cur:
                        pnl = ((cur - entry) / entry) * 100
                        tg(f"📊 {sym} PnL: {pnl:.2f}%")
                last_pnl_push = now

            time.sleep(SCAN_INTERVAL)

        except Exception:
            log.exception("MAIN LOOP ERROR")
            tg("❌ BOT ERROR – CHECK VPS LOGS")
            time.sleep(10)

if __name__ == "__main__":
    main()
