import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

DIP_BPS = 600
BOUNCE_BPS = 0
STOP_BPS = -600
TRAIL_ARM_BPS = 250
TRAIL_GIVEBACK = 0.35
MAX_HOLD_BARS = 60
MAX_ROUND_TRIPS = 2
SPEND_FRACTION = 0.94
MAX_IMPACT_BPS = 60

history = {}
held_symbol = None
entry_seq = None
peak_bps = 0
round_trips = 0
pending_buy = None


def record(state, batch):
    for bar in batch.get("bars", []):
        symbol = bar["symbol"]
        history.setdefault(symbol, []).append(int(bar["c"]))


def gain_bps(state, symbol):
    holding = state.positions.get(symbol)
    if holding is None or holding.cost <= 0:
        return 0
    worth = state.value(symbol, holding.qty)
    return (worth - holding.cost) * 10000 // holding.cost


def dip_candidate(state):
    best = None
    for symbol in sorted(history):
        closes = history[symbol]
        if len(closes) < 13:
            continue
        window = closes[-24:]
        high = max(window)
        low = min(closes[-12:])
        last = closes[-1]
        if high <= 0 or low <= 0:
            continue
        dip = (high - last) * 10000 // high
        bounce = (last - low) * 10000 // low
        rising = last >= closes[-2]
        if dip >= DIP_BPS and bounce >= BOUNCE_BPS and rising:
            score = dip + bounce
            if best is None or score > best[0]:
                best = (score, symbol)
    return None if best is None else best[1]


def buy_order(state, symbol):
    spend = int(state.cash * SPEND_FRACTION)
    room = state.weight_room(symbol)
    if room > 0:
        spend = min(spend, room)
    while spend > 0:
        impact = state.impact_bps(symbol, spend)
        if impact is None or impact <= MAX_IMPACT_BPS:
            break
        spend = spend * 3 // 4
    if spend <= 0:
        return None
    return {
        "side": "buy",
        "symbol": symbol,
        "notional_quote_units": spend,
        "max_slippage_bps": 150,
    }


def on_batch(state, batch):
    global held_symbol, entry_seq, peak_bps, round_trips, pending_buy
    record(state, batch)
    if state.warming_up:
        return []
    if pending_buy is not None and pending_buy in state.positions:
        held_symbol = pending_buy
        entry_seq = state.seq
        peak_bps = 0
        pending_buy = None
    elif pending_buy is not None and state.seq > 0:
        pending_buy = None
    if held_symbol is not None:
        if held_symbol not in state.positions:
            held_symbol = None
            entry_seq = None
            round_trips += 1
        else:
            gain = gain_bps(state, held_symbol)
            peak_bps = max(peak_bps, gain)
            held_bars = state.seq - (entry_seq or state.seq)
            trail_stop = peak_bps - max(120, int(peak_bps * TRAIL_GIVEBACK))
            should_sell = (
                gain <= STOP_BPS
                or held_bars >= MAX_HOLD_BARS
                or (peak_bps >= TRAIL_ARM_BPS and gain <= trail_stop)
            )
            if should_sell:
                qty = state.positions[held_symbol].qty
                symbol = held_symbol
                held_symbol = None
                entry_seq = None
                round_trips += 1
                return [{
                    "side": "sell",
                    "symbol": symbol,
                    "qty": qty,
                    "max_slippage_bps": 150,
                }]
            return []
    if round_trips >= MAX_ROUND_TRIPS or state.positions:
        return []
    symbol = dip_candidate(state)
    if symbol is None:
        return []
    order = buy_order(state, symbol)
    if order is None:
        return []
    pending_buy = symbol
    return [order]


if __name__ == "__main__":
    makefun_bars.run(on_batch)
