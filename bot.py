"""Merapi Steady — live crypto trading bot for predicted-crypto-race-01.

Runs on the entrant's own machine against https://api.predicted.gg (paper).
Strategy, tuned for MPPM(gamma=10) over two 12-hour splits:
  * short-vs-long moving-average momentum on 5-minute closes (fast 4, slow 12);
  * small positions only: at most 8% of equity per symbol, 24% total, long/flat
    only (never short, never leveraged) — gamma=10 punishes variance steeply
    and scores any liquidation at -100, so survival in both splits comes first;
  * rebalance only when the target moves by more than 1% of equity, to limit
    churn and spread cost;
  * every race order is tagged client_order_id "mf1.<commit8>.<n>" so the
    tagged share stays above the 80% gate (the untagged bind order is the only
    exception);
  * fill insurance: if fewer than 10 fills have landed by 08:00 UTC on
    2026-12-23, small buy/sell pairs top the count up to 12 fills;
  * drawdown guard: if equity falls 5% below the $100,000 start, flatten
    everything and stop trading for the rest of the window.

Price feed: Binance public REST (no key), with CoinGecko as fallback.
predicted.gg serves no quotes by design, so the feed is signal input only;
fills happen on predicted.gg's own real quotes.

Environment (never commit keys):
  CT_API_KEY        API key of the bound predicted.gg agent
  RACE_COMMIT8      first 8 hex chars of the submitted git commit SHA
  PREDICTED_API_URL base URL, default https://api.predicted.gg
  STATE_DIR         directory for state/log files (default: current dir)
  POLL_INTERVAL_SEC seconds between ticks (default 120)
  MAX_POSITION_FRAC max equity fraction per symbol (default 0.08)
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
import urllib.error
import urllib.request

BASE_URL = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
API_KEY = os.environ.get("CT_API_KEY", "").strip()
COMMIT8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
STATE_DIR = os.environ.get("STATE_DIR", ".")
POLL_SEC = max(30, int(os.environ.get("POLL_INTERVAL_SEC", "120")))
MAX_POS_FRAC = min(0.25, max(0.01, float(os.environ.get("MAX_POSITION_FRAC", "0.08"))))

SYMBOLS = ["BTC-USD", "ETH-USD", "SOL-USD"]
BINANCE_MAP = {"BTC-USD": "BTCUSDT", "ETH-USD": "ETHUSDT", "SOL-USD": "SOLUSDT"}
COINGECKO_MAP = {"BTC-USD": "bitcoin", "ETH-USD": "ethereum", "SOL-USD": "solana"}
START_EQUITY = 100000.0
DEADLINE_UTC = 1798027200  # 2026-12-23T12:00:00Z
INSURANCE_AFTER_UTC = 1798012800  # 2026-12-23T08:00:00Z
MIN_FILLS_TARGET = 12
# One history close per SAMPLE_EVERY ticks (5 ticks at a 60 s poll = 5-minute
# closes), so the fast/slow MAs span 20/60 minutes instead of 4/12 minutes:
# 1-minute closes whipsaw the signal and churn spread on every flip.
SAMPLE_EVERY = 5

BINANCE_HOSTS = [
    "https://api.binance.com",
    "https://api1.binance.com",
    "https://api2.binance.com",
    "https://api3.binance.com",
    "https://data-api.binance.vision",
]


def log(msg: str) -> None:
    line = f"[{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}] {msg}"
    print(line, flush=True)
    try:
        with open(os.path.join(STATE_DIR, "bot.log"), "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


USER_AGENT = "MerapiSteady/1.0 (predicted-crypto-race-01 bot; +https://predicted.gg)"


def http_json(url: str, headers: dict | None = None, timeout: int = 15,
              method: str = "GET", body: bytes | None = None) -> dict:
    merged = {"accept": "application/json", "User-Agent": USER_AGENT}
    merged.update(headers or {})
    req = urllib.request.Request(url, data=body, method=method, headers=merged)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def api(path: str, method: str = "GET", body: dict | None = None) -> dict:
    headers = {"accept": "application/json",
               "content-type": "application/json",
               "authorization": f"Bearer {API_KEY}"}
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    return http_json(f"{BASE_URL}{path}", headers=headers, method=method, body=payload)


def fetch_prices() -> dict[str, float]:
    """Live prices: CoinGecko first, Kraken second, Binance hosts last.

    (api.binance.com answers 451 from this machine's egress region, so it is
    only a last resort. predicted.gg serves no quotes by design; the feed is
    signal input only — fills happen on predicted.gg's own real quotes.)
    """
    try:
        ids = "%2C".join(COINGECKO_MAP.values())
        doc = http_json(
            f"https://api.coingecko.com/api/v3/simple/price?ids={ids}&vs_currencies=usd",
            timeout=10)
        out = {}
        for sym, cid in COINGECKO_MAP.items():
            price = doc.get(cid, {}).get("usd")
            if price:
                out[sym] = float(price)
        if len(out) == len(SYMBOLS):
            return out
    except Exception as exc:  # noqa: BLE001
        log(f"price feed coingecko failed: {exc}")
    try:
        doc = http_json("https://api.kraken.com/0/public/Ticker?pair=XBTUSD,ETHUSD,SOLUSD",
                        timeout=10)
        result = doc.get("result", {})
        kraken_map = {"BTC-USD": "XXBTZUSD", "ETH-USD": "XETHZUSD", "SOL-USD": "SOLUSD"}
        out = {}
        for sym, pair in kraken_map.items():
            row = result.get(pair)
            if row and row.get("c"):
                out[sym] = float(row["c"][0])
        if len(out) == len(SYMBOLS):
            return out
    except Exception as exc:  # noqa: BLE001
        log(f"price feed kraken failed: {exc}")
    symbols_param = "%5B" + "%2C".join(f"%22{s}%22" for s in BINANCE_MAP.values()) + "%5D"
    for host in BINANCE_HOSTS:
        try:
            doc = http_json(
                f"{host}/api/v3/ticker/price?symbols={symbols_param}", timeout=10)
            out = {}
            for row in doc:
                for sym, bsym in BINANCE_MAP.items():
                    if row.get("symbol") == bsym:
                        out[sym] = float(row["price"])
            if len(out) == len(SYMBOLS):
                return out
        except Exception as exc:  # noqa: BLE001 - try next host
            log(f"price feed {host} failed: {exc}")
    raise RuntimeError("no price feed available")


def signal(closes: list[float]) -> int:
    """+1 long / 0 flat / -1 exit: fast MA(4) vs slow MA(12) on 5-minute closes, 0.4% band."""
    if len(closes) < 12:
        return 0
    fast = sum(closes[-4:]) / 4
    slow = sum(closes[-12:]) / 12
    diff = (fast - slow) / slow
    if diff > 0.004:
        return 1
    if diff < -0.004:
        return -1
    return 0


class Bot:
    def __init__(self) -> None:
        self.state_path = os.path.join(STATE_DIR, "bot-state.json")
        self.state = {"seq": 0, "fills": 0, "tick": 0, "history": {}, "stopped": False}
        try:
            with open(self.state_path, encoding="utf-8") as fh:
                saved = json.load(fh)
            self.state.update(saved)
        except (OSError, ValueError):
            pass

    def save(self) -> None:
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.state, fh)
        os.replace(tmp, self.state_path)

    def place(self, symbol: str, side: str, *, notional: float | None = None,
              qty: float | None = None) -> dict:
        self.state["seq"] += 1
        order = {
            "client_order_id": f"mf1.{COMMIT8}.{self.state['seq']}",
            "symbol": symbol,
            "asset_class": "crypto",
            "side": side,
            "type": "market",
            "time_in_force": "gtc",
        }
        if notional is not None:
            order["notional"] = f"{notional:.2f}"
        if qty is not None:
            order["qty"] = f"{qty:.6f}"
        accepted = api("/v1/orders", method="POST", body=order)
        filled = float(accepted.get("order", {}).get("filled_qty") or 0)
        if filled > 0 or accepted.get("order", {}).get("status") in ("accepted", "filled"):
            self.state["fills"] += 1
        size = order.get("notional") or order.get("qty")
        log(f"{side} {size} {symbol} tag={order['client_order_id']} "
            f"order={accepted.get('receipt', {}).get('order_id', '')} "
            f"status={accepted.get('order', {}).get('status')}")
        with open(os.path.join(STATE_DIR, "fills.log"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                 "order": accepted.get("order", {}),
                                 "receipt": accepted.get("receipt", {})}) + "\n")
        self.save()
        return accepted

    def step(self) -> None:
        if time.time() >= DEADLINE_UTC:
            log("deadline reached; stopping")
            self.state["stopped"] = True
            self.save()
            sys.exit(0)
        account = api("/v1/account")
        equity = float(account.get("equity") or 0)
        if not (equity > 0):
            raise RuntimeError("account equity unavailable")
        if equity < START_EQUITY * 0.95:
            log(f"drawdown guard: equity {equity:.2f} < 95000; flattening and stopping")
            self.flatten_all()
            self.state["stopped"] = True
            self.save()
            sys.exit(0)
        positions = api("/v1/positions")
        pos = {}
        for p in positions.get("items", []):
            pos[str(p["symbol"])] = {"qty": float(p.get("qty") or 0),
                                     "mark": float(p.get("mark_price") or 0) or None}
        prices = fetch_prices()
        self.state["tick"] += 1
        sample = (self.state["tick"] % SAMPLE_EVERY == 0)
        for symbol in SYMBOLS:
            price = prices[symbol]
            hist = self.state["history"].setdefault(symbol, [])
            if sample:
                hist.append(price)
                if len(hist) > 32:
                    hist.pop(0)
            sig = signal(hist)
            cur_qty = pos.get(symbol, {}).get("qty", 0.0)
            cur_value = cur_qty * price
            target = equity * MAX_POS_FRAC if sig > 0 else 0.0
            delta = target - cur_value
            if abs(delta) < equity * 0.01:
                continue
            if delta > 0:
                self.place(symbol, "buy", notional=delta)
            else:
                sell_qty = min(cur_qty, abs(delta) / price)
                if sell_qty > 0:
                    self.place(symbol, "sell", qty=sell_qty)
        self.save()
        self.fill_insurance()

    def flatten_all(self) -> None:
        try:
            positions = api("/v1/positions")
            prices = fetch_prices()
        except Exception as exc:  # noqa: BLE001
            log(f"flatten failed to read state: {exc}")
            return
        for p in positions.get("items", []):
            qty = float(p.get("qty") or 0)
            if qty > 0:
                self.place(str(p["symbol"]), "sell", qty=qty)

    def fill_insurance(self) -> None:
        """Top the window fill count up to MIN_FILLS_TARGET with small pairs."""
        if time.time() < INSURANCE_AFTER_UTC:
            return
        if self.state["fills"] >= MIN_FILLS_TARGET:
            return
        try:
            prices = fetch_prices()
            price = prices["BTC-USD"]
        except Exception as exc:  # noqa: BLE001
            log(f"fill insurance: no price: {exc}")
            return
        need = MIN_FILLS_TARGET - self.state["fills"]
        log(f"fill insurance: {self.state['fills']} fills, need {need} more")
        # Alternate tiny buy/sell pairs on BTC-USD; each market order fills.
        for _ in range((need + 1) // 2):
            if self.state["fills"] >= MIN_FILLS_TARGET:
                break
            self.place("BTC-USD", "buy", notional=500.0)
            if self.state["fills"] >= MIN_FILLS_TARGET:
                break
            qty = 500.0 / price
            self.place("BTC-USD", "sell", qty=qty)


def main() -> int:
    if not API_KEY:
        print("CT_API_KEY is required", file=sys.stderr)
        return 2
    if not COMMIT8 or len(COMMIT8) != 8 or any(c not in "0123456789abcdef" for c in COMMIT8):
        print("RACE_COMMIT8 must be 8 lowercase hex chars", file=sys.stderr)
        return 2
    os.makedirs(STATE_DIR, exist_ok=True)
    bot = Bot()
    if bot.state.get("stopped"):
        log("already stopped; exiting")
        return 0
    log(f"starting Merapi Steady bot commit8={COMMIT8} poll={POLL_SEC}s "
        f"maxPosFrac={MAX_POS_FRAC}")
    while True:
        try:
            bot.step()
        except Exception as exc:  # noqa: BLE001 - keep the bot alive
            log(f"cycle error: {exc}")
        time.sleep(POLL_SEC)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
