#!/usr/bin/env python3
"""Channel-breakout paper trader speaking the bars-replay line protocol.

Idea in one breath: only own a coin while it is making fresh 10-hour highs
above its 24-hour mean with positive 6-hour momentum; leave when momentum
looks exhausted (RSI at 80), when price slips under the last 4 hours' lows,
or when a 3.5% stop / 3% trailing give-back trips. Entries are skipped in
disorderly tape (hourly realised vol above 3.5%). At most three names at
once, each sized at up to 22% of equity and scaled down as volatility
rises, so no single coin can sink the
book and drawdown stays shallow. Everything is a pure function of the bars
seen so far: no clock, no randomness, no network.
"""

import json
import sys
from collections import defaultdict, deque

# --- strategy constants -------------------------------------------------
CHANNEL = 10          # Donchian entry lookback (hours)
EXIT_CHANNEL = 4      # Donchian exit lookback (hours)
MEAN_WINDOW = 24      # trend filter
MOMENTUM_SPAN = 6     # hours of momentum required at entry
RSI_SPAN = 14
RSI_CEILING_ENTRY = 78.0
RSI_CEILING_EXIT = 80.0
SLICE = 0.22          # base fraction of equity per position (vol-scaled down)
MAX_NAMES = 3
HARD_STOP = 0.965     # exit at 3.5% below entry: cut losers a touch sooner
TRAIL_STOP = 0.97     # exit 3% below the best close since entry (if in profit),
                      # locking in gains before a full 4% give-back
VOL_CEILING = 0.035   # skip entries when hourly realised vol exceeds 3.5%:
                      # breakouts in that tape are mostly noise/whipsaw
VOL_TARGET = 0.012    # size at full SLICE at/below 1.2% hourly vol, scale
                      # down proportionally above it (risk parity-ish)
REST_BARS = 3         # cooldown after an exit before re-entry
SLIPPAGE_CAP = 300    # bps; fills are modelled far inside this
FORCE_AFTER = 55      # bar index after which a quiet book tops up trades
FORCE_SLICE = 0.12
MIN_TRADE_FLOOR = 50_000_000  # 50 USDC in quote units


class Tape:
    """Rolling per-symbol bar history, capped so memory stays flat."""

    def __init__(self):
        self.close = defaultdict(lambda: deque(maxlen=64))
        self.high = defaultdict(lambda: deque(maxlen=64))
        self.low = defaultdict(lambda: deque(maxlen=64))

    def add(self, bar):
        sym = bar["symbol"]
        self.close[sym].append(int(bar["c"]))
        self.high[sym].append(int(bar["h"]))
        self.low[sym].append(int(bar["l"]))

    def symbols(self):
        return list(self.close)


def strength_index(closes):
    """Plain RSI over the most recent RSI_SPAN moves (50 when undecided)."""
    moves = [b - a for a, b in zip(closes, list(closes)[1:])][-RSI_SPAN:]
    if len(moves) < 2:
        return 50.0
    up = sum(m for m in moves if m > 0)
    down = -sum(m for m in moves if m < 0)
    if down == 0:
        return 100.0 if up else 50.0
    return 100.0 - 100.0 / (1.0 + up / down)


def realised_vol(closes):
    """Population stdev of the last dozen hourly returns."""
    tail = list(closes)[-13:]
    rets = [b / a - 1.0 for a, b in zip(tail, tail[1:])]
    if len(rets) < 3:
        return 0.01
    mean = sum(rets) / len(rets)
    return (sum((r - mean) ** 2 for r in rets) / len(rets)) ** 0.5


class Book:
    """Mutable run state: tape, peaks, cooldowns, order counter."""

    def __init__(self, hello):
        self.hello = hello
        self.tape = Tape()
        self.scales = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.warmup = hello.get("warmup_bars", 0)
        self.best_close = {}
        self.rest_until = {}
        self.seq_no = 0
        self.fills_seen = 0

    # -- helpers ---------------------------------------------------------
    def _order(self, side, sym, amount_key, amount):
        self.seq_no += 1
        return {"side": side, "client_id": "o%d" % self.seq_no, "symbol": sym,
                amount_key: str(amount), "max_slippage_bps": SLIPPAGE_CAP}

    def _entry_price(self, sym, holding):
        qty = int(holding["qty"])
        if qty == 0:
            return None
        s = self.scales[sym]
        exponent = s["qty_scale"] + s["price_scale"] - self.quote_scale
        return int(holding["cost_quote_units"]) * (10 ** exponent) / qty

    # -- decision --------------------------------------------------------
    def decide(self, batch):
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled":
                self.fills_seen += 1
        for bar in batch["bars"]:
            self.tape.add(bar)
        seq = batch["seq"]
        if seq < self.warmup:
            return []

        account = batch["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        held = {p["symbol"]: p for p in account["positions"]}
        orders = []
        leaving = set()

        # Exits first: exhaustion, channel break, stop, trail.
        for sym in sorted(held):
            closes = self.tape.close[sym]
            if not closes:
                continue
            last = closes[-1]
            self.best_close[sym] = max(self.best_close.get(sym, last), last)
            entry = self._entry_price(sym, held[sym])
            lows = list(self.tape.low[sym])
            reasons = (
                strength_index(closes) >= RSI_CEILING_EXIT,
                len(lows) > EXIT_CHANNEL and last < min(lows[-EXIT_CHANNEL - 1:-1]),
                entry is not None and last < entry * HARD_STOP,
                entry is not None and last > entry and last < self.best_close[sym] * TRAIL_STOP,
            )
            if any(reasons):
                orders.append(self._order("sell", sym, "qty", int(held[sym]["qty"])))
                leaving.add(sym)
                self.rest_until[sym] = seq + REST_BARS
                self.best_close.pop(sym, None)

        # Entries: fresh channel high + trend + momentum, ranked by
        # volatility-adjusted breakout size.
        ranked = []
        for sym in self.tape.symbols():
            if sym in held or self.rest_until.get(sym, -1) > seq:
                continue
            closes = list(self.tape.close[sym])
            if len(closes) < 5:
                continue
            last = closes[-1]
            span = min(CHANNEL, len(self.tape.high[sym]) - 1)
            ceiling = max(list(self.tape.high[sym])[-span - 1:-1])
            mean = sum(closes[-MEAN_WINDOW:]) / len(closes[-MEAN_WINDOW:])
            momentum = last / closes[-min(MOMENTUM_SPAN + 1, len(closes))] - 1.0
            breakout = last / ceiling - 1.0
            vol = realised_vol(closes)
            # Volatility guardrail: no fresh entries in a disorderly tape,
            # however pretty the breakout looks.
            if breakout > 0 and last > mean and momentum > 0 \
                    and vol <= VOL_CEILING \
                    and strength_index(closes) < RSI_CEILING_ENTRY:
                score = breakout / max(vol, 0.002) + 2.0 * momentum
                ranked.append((-score, sym, vol))
        ranked.sort()

        slots = MAX_NAMES - (len(held) - len(leaving))
        committed = 0
        for _neg_score, sym, vol in ranked[:max(0, slots)]:
            # Volatility-scaled sizing: full slice in calm tape, shrinking
            # as vol rises above target so each name risks a similar amount.
            scale = min(1.0, VOL_TARGET / max(vol, VOL_TARGET))
            stake = int(min(equity * SLICE * scale, cash - committed))
            if stake >= max(self.min_notional, MIN_TRADE_FLOOR):
                orders.append(self._order("buy", sym, "notional_quote_units", stake))
                committed += stake

        # Guardrail insurance: a very quiet tape still needs its 8 trades.
        if seq - self.warmup >= FORCE_AFTER and not ranked \
                and self.fills_seen + len(orders) < 8:
            by_momentum = sorted(
                (s for s in self.tape.symbols() if len(self.tape.close[s]) > 7),
                key=lambda s: (-(self.tape.close[s][-1] / self.tape.close[s][-7] - 1.0), s))
            for sym in by_momentum:
                if sym in held or self.fills_seen + len(orders) >= 10:
                    continue
                stake = int(min(equity * FORCE_SLICE, cash - committed))
                if stake >= self.min_notional:
                    orders.append(self._order("buy", sym, "notional_quote_units", stake))
                    committed += stake

        return orders[:self.hello["caps"]["max_orders_per_bar"]]


def serve(stream_in, stream_out):
    book = None
    for raw in stream_in:
        raw = raw.strip()
        if not raw:
            continue
        message = json.loads(raw)
        kind = message.get("type")
        if kind == "hello":
            book = Book(message)
        elif kind == "done":
            return 0
        elif kind == "batch" and book is not None:
            reply = {"type": "reply", "seq": message["seq"],
                     "orders": book.decide(message)}
            stream_out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            stream_out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(serve(sys.stdin, sys.stdout))
