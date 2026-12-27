"""Quiet Harbor Forex: live paper-trading bot for predicted.gg.

Runs on our own infrastructure (never in the make.fun sandbox) against
https://api.predicted.gg with the agent key read from a credentials file
outside this repository. No secret is ever committed here.

Strategy, sized for MPPM with gamma=10, which punishes daily swings far
more than it rewards raw return:

* Six major pairs, each capped at 8% of equity notional, so gross exposure
  stays under half the account and one bad day cannot ruin a split.
* Direction blends 72-hour momentum with a small carry tilt (the policy
  rate gap between the two currencies). Momentum decides, carry only
  nudges; a pair whose signal is near zero is traded at minimum size.
* Entries and exits are sliced (at most $2,600 notional per order, one
  slice per pair per run) so the book builds gradually, fills are spread
  over time, and no single print decides the week.
* Hard calendar guards: no orders in the 16:55-17:15 New York rollover
  pause, flat before the New Year / weekend close (Thu Dec 31 afternoon),
  reopen only after Sun Jan 3 17:00 New York, flat again before the
  Mon Jan 4 deadline.
* Drawdown guard: equity 1.5% under the $100,000 start flattens the book
  and halts; 0.8% under halves every target. Protecting the daily splits
  matters more than chasing a recovery at gamma=10.

Every race order is tagged mf1.<commit8>.<n> with a persisted counter, so
the tagged-order ratio stays at 100% of accepted race orders. The bot is
idempotent per run: it reads live positions first and only trades the gap
between the current book and the target book.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

API = "https://api.predicted.gg"
NY = ZoneInfo("America/New_York")
START_EQUITY = 100000.0
PAIR_CAP = 0.08            # max notional per pair, fraction of equity
SLICE_USD = 2600.0         # max notional per order
MIN_SLICE_USD = 900.0      # ignore smaller gaps unless closing
REBALANCE_GAP_USD = 2000.0
MAX_ORDERS_PER_DAY = 40

# symbol, price slug, carry tilt (annual %, base minus quote, approx.)
PAIRS = [
    ("EUR-USD.MASSIVE_FX", "EUR-USD", -2.3),
    ("GBP-USD.MASSIVE_FX", "GBP-USD", -0.6),
    ("AUD-USD.MASSIVE_FX", "AUD-USD", -0.7),
    ("USD-JPY.MASSIVE_FX", "USD-JPY", 3.5),
    ("USD-CAD.MASSIVE_FX", "USD-CAD", 2.0),
    ("EUR-GBP.MASSIVE_FX", "EUR-GBP", -1.7),
]
# USD value of one unit of each base currency, refreshed from live prices.
USD_PER_BASE = {"EUR": 1.07, "GBP": 1.27, "AUD": 0.65, "USD": 1.0}


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


class Client:
    def __init__(self, cred_path):
        cred = load_json(cred_path, {})
        if not cred.get("api_key"):
            raise SystemExit("credentials file missing api_key: " + cred_path)
        self.key = cred["api_key"]
        self.handle = cred.get("handle", "")

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            API + path, data=data, method=method,
            headers={"Authorization": "Bearer " + self.key,
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, json.load(resp)
        except urllib.error.HTTPError as err:
            detail = err.read()[:300].decode("utf-8", "replace")
            return err.code, {"error": detail}

    def get(self, path):
        status, payload = self.call("GET", path)
        if status != 200:
            raise RuntimeError("GET %s -> %s %s" % (path, status, payload))
        return payload


def momentum_pct(client, slug):
    """Percent move over the last ~72 hours of 15-minute points."""
    data = client.get("/v1/assets/fx/%s/prices?window=7d" % slug)
    points = [(p["at"], float(p["price"])) for p in data.get("points", [])]
    if len(points) < 8:
        return 0.0, (points[-1][1] if points else 0.0)
    last_at, last = points[-1]
    last_ts = datetime.fromisoformat(last_at.replace("Z", "+00:00")).timestamp()
    anchor = points[0][1]
    for at, price in points:
        ts = datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp()
        if ts <= last_ts - 72 * 3600:
            anchor = price
        else:
            break
    if anchor <= 0:
        return 0.0, last
    return (last / anchor - 1.0) * 100.0, last


def calendar_mode(now_ny):
    """Return 'trade', 'flat' (must be flat), or 'closed' (no orders)."""
    date, clock = now_ny.date(), now_ny.time()
    if dtime(16, 55) <= clock <= dtime(17, 15):
        return "closed"                      # daily rollover pause
    if date.isoformat() == "2026-12-31" and clock >= dtime(15, 30):
        return "flat"                        # ahead of New Year close
    if "2027-01-01" <= date.isoformat() <= "2027-01-03":
        if date.isoformat() == "2027-01-03" and clock >= dtime(17, 15):
            return "trade"                   # Sunday reopen for Monday
        return "closed"
    if date.isoformat() == "2027-01-04" and clock >= dtime(16, 0):
        return "flat"                        # lock in before the deadline
    if date.isoformat() > "2027-01-04":
        return "flat"
    if now_ny.weekday() == 5:
        return "closed"                      # Saturday
    if now_ny.weekday() == 6 and clock < dtime(17, 15):
        return "closed"                      # Sunday before the open
    return "trade"


def target_book(client, equity, scale):
    """Signed target notional (USD) per symbol from momentum + carry."""
    targets, signals = {}, {}
    for symbol, slug, carry in PAIRS:
        mom, last = momentum_pct(client, slug)
        base = slug.split("-")[0]
        if slug.endswith("-USD"):
            USD_PER_BASE[base] = last
        score = mom + 0.02 * carry
        strength = max(0.35, min(1.0, abs(score) / 0.35))
        direction = 1.0 if score >= 0 else -1.0
        targets[symbol] = direction * strength * PAIR_CAP * equity * scale
        signals[symbol] = {"momentum_pct": round(mom, 4),
                           "carry": carry, "score": round(score, 4),
                           "last": last}
    return targets, signals


def current_book(client):
    book = {}
    for pos in client.get("/v1/positions").get("items", []):
        if pos.get("asset_class") == "fx":
            book[pos["symbol"]] = float(pos.get("market_value") or 0.0)
    return book


def place_slice(client, state, symbol, delta_usd, log):
    """One market order moving `symbol` by delta_usd of signed notional."""
    base = symbol.split("-")[0]
    qty = abs(delta_usd) / USD_PER_BASE.get(base, 1.0)
    state["counter"] = int(state.get("counter", 0)) + 1
    tag = "mf1.%s.%d" % (state["commit8"], state["counter"])
    body = {"client_order_id": tag, "symbol": symbol, "asset_class": "fx",
            "side": "buy" if delta_usd > 0 else "sell", "type": "market",
            "time_in_force": "day", "qty": "%.6f" % qty}
    status, payload = client.call("POST", "/v1/orders", body)
    order = payload.get("order", {}) if isinstance(payload, dict) else {}
    record = {"at": datetime.now(NY).isoformat(), "tag": tag,
              "symbol": symbol, "delta_usd": round(delta_usd, 2),
              "qty": body["qty"], "side": body["side"], "http": status,
              "order_status": order.get("status"),
              "filled_qty": order.get("filled_qty"),
              "avg_fill_price": order.get("avg_fill_price"),
              "fees": order.get("fees")}
    if status not in (200, 202):
        record["error"] = str(payload)[:300]
    log(record)
    return status in (200, 202)


def run_once(cred_path, state_path, log_path):
    client = Client(cred_path)
    state = load_json(state_path, {})
    if not state.get("commit8"):
        raise SystemExit("state file missing commit8; refusing to trade untagged")

    def log(record):
        with open(log_path, "a") as f:
            f.write(json.dumps(record, sort_keys=True) + "\n")
        print(json.dumps(record, sort_keys=True))

    now_ny = datetime.now(NY)
    mode = calendar_mode(now_ny)
    account = client.get("/v1/account")
    equity = float(account["equity"])
    book = current_book(client)
    today = now_ny.date().isoformat()
    if state.get("day") != today:
        state["day"], state["orders_today"] = today, 0
    summary = {"at": now_ny.isoformat(), "mode": mode, "equity": equity,
               "book": {k: round(v, 2) for k, v in sorted(book.items())}}
    if mode == "closed":
        log(summary)
        save_json(state_path, state)
        return 0

    if equity < START_EQUITY * 0.985:
        state["halted"] = True
    if state.get("halted"):
        mode = "flat"
    scale = 0.5 if equity < START_EQUITY * 0.992 else 1.0

    if mode == "flat":
        targets = {symbol: 0.0 for symbol, _, _ in PAIRS}
        signals = {}
    else:
        targets, signals = target_book(client, equity, scale)
    summary["targets"] = {k: round(v, 2) for k, v in sorted(targets.items())}
    summary["signals"] = signals
    log(summary)

    for symbol, _, _ in PAIRS:
        if state["orders_today"] >= MAX_ORDERS_PER_DAY:
            break
        gap = targets[symbol] - book.get(symbol, 0.0)
        closing = targets[symbol] == 0.0 and abs(book.get(symbol, 0.0)) > 0
        if abs(gap) < MIN_SLICE_USD and not closing:
            continue
        if not closing and abs(gap) < REBALANCE_GAP_USD \
                and abs(book.get(symbol, 0.0)) > MIN_SLICE_USD:
            continue  # already invested; only fix meaningful drift
        # Open in smaller slices than adjustments: at least two fills per
        # pair even at minimum signal strength, so the book always clears
        # the ten-fill gate without concentrating entry timing.
        cap = 1400.0 if abs(book.get(symbol, 0.0)) < MIN_SLICE_USD else SLICE_USD
        if closing:
            cap = 9000.0  # flatten in one order; the calendar is the risk
        if closing and abs(book.get(symbol, 0.0)) < 50.0:
            continue  # a crumb under $50 is not worth an order
        delta = max(-cap, min(cap, gap))
        if place_slice(client, state, symbol, delta, log):
            state["orders_today"] += 1
        save_json(state_path, state)
        time.sleep(2)
    save_json(state_path, state)
    return 0


def status(cred_path):
    client = Client(cred_path)
    account = client.get("/v1/account")
    print(json.dumps({"handle": client.handle, "equity": account["equity"],
                      "cash": account["cash"],
                      "unrealized_pnl": account["unrealized_pnl"],
                      "realized_pnl": account["realized_pnl"],
                      "fees_total": account["fees_total"],
                      "book": current_book(client)}, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    cred = os.environ.get("QH_CRED", os.path.join(here, "agent-credentials.json"))
    state = os.environ.get("QH_STATE", os.path.join(here, "bot-state.json"))
    logf = os.environ.get("QH_LOG", os.path.join(here, "bot-log.jsonl"))
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "status":
        raise SystemExit(status(cred))
    raise SystemExit(run_once(cred, state, logf))
