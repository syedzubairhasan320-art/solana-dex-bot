#!/usr/bin/env python3
"""
OPTION B — FINAL SOLANA AUTO TRADING BOT (PRODUCTION)

Discovery: DexScreener (rotating + cached)
Execution: Jupiter v6
Automation: Auto BUY + Auto SELL

RULES
- Token age: 0–14 days
- Liquidity >= $50,000
- Score >= 60
- Max open trades: 2
- Max trades/day: 10

RISK
- Stop Loss: -9%
- Take Profit trigger: +18%
- Trailing after TP: 6%
- Daily Kill-Switch: -10% (wallet-based)

Telegram
- Startup PnL (SOL + USD)
- Buy / Sell / Kill-switch / Crash alerts
"""

import os, time, json, math, base64, logging, requests
from datetime import datetime, timezone
from dotenv import load_dotenv

from solana.rpc.api import Client
from solders.keypair import Keypair
from solders.transaction import VersionedTransaction
from solders.pubkey import Pubkey

# ================= ENV =================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

RPC_URL = os.getenv("RPC_URL")
PRIVATE_KEY = os.getenv("PRIVATE_KEY")
TG_TOKEN = os.getenv("TG_TOKEN")
TG_CHAT_ID = os.getenv("TG_CHAT_ID")

if not RPC_URL or not PRIVATE_KEY or not TG_TOKEN or not TG_CHAT_ID:
    raise SystemExit("Missing RPC_URL / PRIVATE_KEY / TG_TOKEN / TG_CHAT_ID")

# ================= CONFIG =================
SOL_MINT = "So11111111111111111111111111111111111111112"
LAMPORTS_PER_SOL = 1_000_000_000

AGE_MIN, AGE_MAX = 0, 14
MIN_LIQ_USD = 50_000
MIN_SCORE = 60

MAX_OPEN_TRADES = 2
MAX_TRADES_PER_DAY = 10

STOP_LOSS = -0.09
TP_TRIGGER = 0.18
TRAILING = 0.06
DAILY_KILL = -0.10

SCAN_INTERVAL_SEC = 30
DISCOVERY_INTERVAL_SEC = 45 * 60   # rotate discovery every 45 min
CACHE_FILE = os.path.join(BASE_DIR, "token_cache.json")

TRADE_AMOUNT_SOL = float(os.getenv("TRADE_AMOUNT_SOL", "0.02"))

# ================= LOGGING =================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[logging.StreamHandler(), logging.FileHandler("bot.log")]
)
log = logging.getLogger("BOT")

# ================= CLIENT / WALLET =================
client = Client(RPC_URL)

def load_keypair(pk: str) -> Keypair:
    if pk.strip().startswith("["):
        return Keypair.from_bytes(bytes(json.loads(pk)))
    return Keypair.from_base58_string(pk)

kp = load_keypair(PRIVATE_KEY)
WALLET = kp.pubkey()

# ================= TELEGRAM =================
def tg(msg: str):
    try:
        requests.post(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
            json={"chat_id": TG_CHAT_ID, "text": msg},
            timeout=10,
        )
    except Exception:
        pass

# ================= UTIL =================
def safe_json(r):
    try:
        if not r or "json" not in r.headers.get("Content-Type",""):
            return None
        return r.json()
    except Exception:
        return None

def now_utc():
    return datetime.now(timezone.utc)

def sol_balance() -> float:
    return client.get_balance(WALLET).value / LAMPORTS_PER_SOL

def sol_price_usd() -> float:
    r = requests.get("https://price.jup.ag/v4/price?ids=SOL", timeout=10)
    j = safe_json(r)
    return float(j["data"]["SOL"]["price"]) if j else 0.0

# ================= DEXSCREENER DISCOVERY =================
def discover_pairs():
    """
    Rotating discovery: fetches a limited, safe batch.
    """
    url = "https://api.dexscreener.com/latest/dex/pairs/solana"
    r = requests.get(url, headers={"User-Agent":"Mozilla/5.0"}, timeout=20)
    j = safe_json(r)
    if not j:
        return []
    pairs = j.get("pairs", [])
    out = []
    for p in pairs:
        try:
            age_ms = p.get("pairCreatedAt", 0)
            age_days = int((time.time()*1000 - age_ms)/86400000) if age_ms else 999
            liq = p.get("liquidity", {}).get("usd", 0)
            if age_days < AGE_MIN or age_days > AGE_MAX: continue
            if liq < MIN_LIQ_USD: continue
            base = p.get("baseToken", {})
            out.append({
                "symbol": base.get("symbol"),
                "mint": base.get("address"),
                "createdAt": age_ms,
                "liq": liq,
                "vol24h": p.get("volume", {}).get("h24", 0),
                "chg1h": p.get("priceChange", {}).get("h1", 0),
                "ts": int(time.time())
            })
        except Exception:
            continue
    return out

def load_cache():
    if not os.path.exists(CACHE_FILE):
        return []
    try:
        with open(CACHE_FILE, "r") as f:
            return json.load(f)
    except Exception:
        return []

def save_cache(items):
    with open(CACHE_FILE, "w") as f:
        json.dump(items, f, indent=2)

def rotate_cache(new_items):
    cache = load_cache()
    m = {c["mint"]: c for c in cache}
    for it in new_items:
        if it.get("mint"):
            m[it["mint"]] = it
    # keep cache bounded
    trimmed = list(m.values())
    trimmed = sorted(trimmed, key=lambda x: x.get("ts",0), reverse=True)[:400]
    save_cache(trimmed)
    return trimmed

# ================= JUPITER =================
def jupiter_quote(inp, out, lamports):
    r = requests.get(
        "https://quote-api.jup.ag/v6/quote",
        params={
            "inputMint": inp,
            "outputMint": out,
            "amount": lamports,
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
            "userPublicKey": str(WALLET),
            "wrapAndUnwrapSol": True,
        },
        timeout=20,
    )
    j = safe_json(r)
    if not j:
        return None
    tx = VersionedTransaction.from_bytes(base64.b64decode(j["swapTransaction"]))
    tx.sign([kp])
    return client.send_raw_transaction(tx.serialize(), skip_preflight=True)

# ================= SCORING =================
def score_token(t):
    score = 0
    if t["liq"] >= 200_000: score += 25
    elif t["liq"] >= 100_000: score += 20
    else: score += 15

    if t["vol24h"] >= 500_000: score += 25
    elif t["vol24h"] >= 200_000: score += 18
    elif t["vol24h"] >= 100_000: score += 12

    if t["chg1h"] >= 10: score += 20
    elif t["chg1h"] >= 5: score += 12

    # will add route quality later
    return score

def score_route(q):
    s = 0
    impact = q.get("priceImpactPct", 1)
    routes = len(q.get("routePlan", []))
    if impact <= 0.01: s += 30
    elif impact <= 0.03: s += 20
    elif impact <= 0.05: s += 10
    s += 20 if routes >= 2 else 10
    if int(q.get("outAmount",0)) > 0: s += 10
    return s

# ================= STATE =================
open_trades = {}  # symbol -> dict
trades_today = 0
day_marker = now_utc().date()
baseline_sol = None

# ================= MAIN =================
def main():
    global trades_today, day_marker, baseline_sol

    bal = sol_balance()
    price = sol_price_usd()
    baseline_sol = bal

    tg(
        "🚀 SOLANA BOT STARTED\n\n"
        f"Wallet: {str(WALLET)[:6]}…{str(WALLET)[-4:]}\n"
        f"Balance: {bal:.4f} SOL\n"
        f"≈ ${bal*price:.2f}\n\n"
        "📊 PnL baseline set\n"
        "Daily kill-switch: -10%\n"
        "Max trades/day: 10\n"
        "Max open trades: 2"
    )
    log.info("BOT STARTED")

    last_discovery = 0

    while True:
        try:
            # day reset
            today = now_utc().date()
            if today != day_marker:
                trades_today = 0
                day_marker = today
                baseline_sol = sol_balance()
                tg("🔄 NEW DAY STARTED\nPnL baseline reset")

            # daily kill-switch
            cur = sol_balance()
            if (cur - baseline_sol) / baseline_sol <= DAILY_KILL:
                tg("🛑 DAILY KILL SWITCH HIT\nTrading paused until next UTC day")
                time.sleep(3600)
                continue

            # discovery rotation
            if time.time() - last_discovery > DISCOVERY_INTERVAL_SEC:
                found = discover_pairs()
                if found:
                    cache = rotate_cache(found)
                    log.info("DISCOVERY: %d cached tokens", len(cache))
                last_discovery = time.time()

            cache = load_cache()
            # trading loop
            for t in cache:
                if trades_today >= MAX_TRADES_PER_DAY: break
                if len(open_trades) >= MAX_OPEN_TRADES: break

                sym, mint = t.get("symbol"), t.get("mint")
                if not sym or not mint or sym in open_trades:
                    continue

                base_score = score_token(t)
                if base_score < MIN_SCORE: continue

                lamports = int(TRADE_AMOUNT_SOL * LAMPORTS_PER_SOL)
                q = jupiter_quote(SOL_MINT, mint, lamports)
                if not q: continue

                total_score = base_score + score_route(q)
                if total_score < MIN_SCORE: continue

                sig = jupiter_swap(q)
                if not sig: continue

                entry_sol = lamports / LAMPORTS_PER_SOL
                open_trades[sym] = {
                    "mint": mint,
                    "entry": entry_sol,
                    "peak": entry_sol,
                }
                trades_today += 1

                tg(f"🟢 BUY {sym}\nEntry: {entry_sol:.4f} SOL")
                log.info("BUY %s", sym)

            # manage exits
            for sym, pos in list(open_trades.items()):
                q = jupiter_quote(pos["mint"], SOL_MINT, int(1*LAMPORTS_PER_SOL))
                if not q: continue
                cur_sol = int(q["outAmount"]) / LAMPORTS_PER_SOL
                change = (cur_sol - pos["entry"]) / pos["entry"]

                pos["peak"] = max(pos["peak"], cur_sol)
                trail = (cur_sol - pos["peak"]) / pos["peak"]

                reason = None
                if change <= STOP_LOSS:
                    reason = "STOP LOSS"
                elif change >= TP_TRIGGER and trail <= -TRAILING:
                    reason = "TRAIL TP"

                if reason:
                    sig = jupiter_swap(q)
                    if sig:
                        pnl = change * 100
                        tg(f"🔴 SELL {sym}\n{reason}\nTrade PnL: {pnl:.2f}%")
                        log.info("SELL %s %s", sym, reason)
                        open_trades.pop(sym, None)

            time.sleep(SCAN_INTERVAL_SEC)

        except Exception as e:
            log.exception("MAIN LOOP ERROR")
            tg("❌ BOT ERROR — check VPS logs")
            time.sleep(10)

if __name__ == "__main__":
    main()
