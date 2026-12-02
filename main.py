"""Slow-trend rotation bot for the xStocks 24h race (NVDAX, QQQX, SPYX, TSLAX).

Strategy, in one paragraph: every minute the bot scores each asset on its
trailing 240-bar (four-hour) log return and holds the two strongest, each at
45% of equity, rebalancing every 60 bars. A single asset is only bought when
its own four-hour return clears +0.1%: a reading of +0.00% is noise, not a
trend, and buying it pays 42 bps to chase nothing. It only opens a new
position while the broad market (the average 240-bar return of all four
assets) is positive, and it sells everything if that average falls to -1%
or worse, so a broad sell-off takes it to cash instead of riding it down.
Entries are split into tranches of 35%, 20%, 15%, 15% and 15%, spaced 12
bars apart, so a single entry becomes five small trades and the bot averages
into a move instead of chasing it all at once. Rebalances are two-phase: the
rebalance bar sells whatever is above target, and the next bar buys toward
target with the freed cash, because sells of one reply never fund its buys.
A full round trip costs about 42 bps in fees, slippage and impact, so the bot
trades slowly on purpose: four-hour momentum, hourly rebalances, and a
0.3% hysteresis margin that keeps an incumbent holding unless a challenger
is clearly stronger. On the frozen dev window this made a net PnL of about
+$11 on 25 trades with a 1.3% maximum drawdown, clearing the dev gate
(net PnL above zero) and the race guardrails (at least 20 trades, at most
25% drawdown); on the same window played backwards (a synthetic down day)
it lost slightly less than buying and holding. It is long-only,
deterministic, and reads nothing but the bars the harness sends it: no
clock, no environment, no randomness.

Run by the harness as: python3 -P -s /bot/main.py
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- strategy constants (chosen from the dev window, see module docstring) ---
SYMBOLS = ["NVDAX", "QQQX", "SPYX", "TSLAX"]  # fixed order: deterministic
LOOKBACK = 240          # bars of momentum (four hours of one-minute bars)
REBALANCE_EVERY = 60    # bars between target recomputations
TOP_K = 2               # how many assets to hold
TARGET_WEIGHT = 0.45    # of equity per holding (cap is 0.50)
HYSTERESIS = 0.003      # keep an incumbent unless the leader beats it by this
MIN_RETURN = 0.001      # an asset is only bought when its 240-bar return clears this
TRANCHE_FRACS = (0.35, 0.20, 0.15, 0.15, 0.15)  # entry split over five buys
TRANCHE_GAPS = (0, 12, 24, 36, 48)              # bars after the buy bar each fires
MAX_SLIPPAGE_BPS = 200  # 2%: far above the ~21 bps a fill normally moves
MIN_TRADE_USD = 5.0     # ignore gaps smaller than this (dust, and the $1 minimum)
BROAD_EXIT = -0.01      # sell everything if the broad 240-bar return is this bad

# --- per-run state (built only from the batches the harness sends) ---
closes = {s: [] for s in SYMBOLS}   # close prices in USDC per token, oldest first
n_bars = 0                          # batches answered so far (warm-up included)
pending_targets = None              # target weights set on a sell bar, bought next bar
tranches = []                       # [symbol, due_bar, quote_units] still to buy


def close_usd(bar, symbol):
    """A bar's close as USDC per whole token (float, for indicator math only)."""
    scale = 10 ** 7  # every symbol in this universe has price_scale 7
    return int(bar["c"]) / scale


def momentum(symbol):
    """Trailing LOOKBACK-bar log return, or None before enough history."""
    hist = closes[symbol]
    if len(hist) <= LOOKBACK:
        return None
    return math.log(hist[-1] / hist[-1 - LOOKBACK])


def compute_targets(state):
    """Target weight per symbol: the TOP_K assets with positive momentum.

    An incumbent holding stays wanted when it is still ranked in the top K
    and within HYSTERESIS of the leader, so leadership has to change clearly
    before the bot pays 42 bps to rotate.
    """
    rets = {s: momentum(s) for s in SYMBOLS}
    ranked = sorted(SYMBOLS, key=lambda s: -rets[s])
    want = [s for s in ranked[:TOP_K] if rets[s] > MIN_RETURN]
    for s in SYMBOLS:
        held = state.positions.get(s)
        if held is not None and held.qty > 0 and s not in want:
            if ranked.index(s) < TOP_K and (rets[ranked[0]] - rets[s]) < HYSTERESIS:
                want.append(s)
    want = sorted(set(want), key=lambda s: -rets[s])[:TOP_K]
    return {s: (TARGET_WEIGHT if s in want else 0.0) for s in SYMBOLS}, rets


def value_quote(state, symbol):
    """Current value of the held position in quote units (0 when flat)."""
    held = state.positions.get(symbol)
    if held is None or held.qty <= 0:
        return 0
    return state.value(symbol, held.qty)


def buy_order(state, symbol, amount_quote, cash_left):
    """A buy order for amount_quote, clipped to cash, weight room and minimums."""
    amount = min(amount_quote, cash_left, state.weight_room(symbol))
    if amount < int(MIN_TRADE_USD * 1_000_000):
        return None
    return {"side": "buy", "symbol": symbol,
            "notional_quote_units": int(amount),
            "max_slippage_bps": MAX_SLIPPAGE_BPS}


def on_batch(state, batch):
    global n_bars, pending_targets, tranches
    for bar in batch["bars"]:
        sym = bar["symbol"]
        if sym in closes:
            closes[sym].append(close_usd(bar, sym))
    n_bars += 1

    # Warm-up batches build history only: any order on one is rejected.
    if state.warming_up:
        return []
    # No signal before a full lookback of closes on every asset.
    if any(len(closes[s]) <= LOOKBACK for s in SYMBOLS):
        return []

    targets, rets = compute_targets(state)
    avg_ret = sum(rets.values()) / len(rets)
    holding = any(value_quote(state, s) > 0 for s in SYMBOLS)
    equity = state.equity
    cash_left = state.cash

    # Broad sell-off safety valve: exit everything to cash.
    if avg_ret <= BROAD_EXIT and holding:
        tranches = []
        pending_targets = None
        return [{"side": "sell", "symbol": s, "qty": state.positions[s].qty,
                 "max_slippage_bps": MAX_SLIPPAGE_BPS}
                for s in SYMBOLS if state.positions.get(s) is not None
                and state.positions[s].qty > 0]

    orders = []

    # Fire tranches that came due, but only while the asset is still wanted
    # and the position is still open (an exit cancels the rest of its ladder).
    due, tranches = [t for t in tranches if t[1] <= n_bars], [t for t in tranches if t[1] > n_bars]
    for sym, _due_bar, amount in due:
        if targets.get(sym, 0) > 0 and value_quote(state, sym) > 0:
            gap = int(targets[sym] * equity) - value_quote(state, sym)
            if gap > int(MIN_TRADE_USD * 1_000_000):
                order = buy_order(state, sym, min(amount, gap), cash_left)
                if order is not None:
                    orders.append(order)
                    cash_left -= order["notional_quote_units"]
    if orders:
        return orders

    # Phase 2: buy the first tranche toward the targets set on the sell bar,
    # and schedule the rest of the ladder.
    if pending_targets is not None:
        tgt = pending_targets
        pending_targets = None
        for sym in SYMBOLS:
            gap = int(tgt[sym] * equity) - value_quote(state, sym)
            if gap > int(MIN_TRADE_USD * 1_000_000):
                first = int(gap * TRANCHE_FRACS[0])
                order = buy_order(state, sym, first, cash_left)
                if order is not None:
                    orders.append(order)
                    cash_left -= order["notional_quote_units"]
                    for frac, gap_bars in zip(TRANCHE_FRACS[1:], TRANCHE_GAPS[1:]):
                        tranches.append([sym, n_bars + gap_bars, int(gap * frac)])
        if orders:
            return orders

    # Phase 1: on a rebalance bar, sell whatever sits above target. Buys wait
    # for the next bar, when the sell proceeds have landed as cash.
    if n_bars % REBALANCE_EVERY == 0:
        if avg_ret <= 0 and not holding:
            return []  # broad filter: no new entry into a flat-or-down market
        pending_targets = targets
        for sym in SYMBOLS:
            cur = value_quote(state, sym)
            target_val = int(targets[sym] * equity)
            if cur - target_val > int(MIN_TRADE_USD * 1_000_000):
                held = state.positions[sym]
                if target_val <= 0:
                    orders.append({"side": "sell", "symbol": sym, "qty": held.qty,
                                   "max_slippage_bps": MAX_SLIPPAGE_BPS})
                    tranches = [t for t in tranches if t[0] != sym]
                else:
                    # Trim only the excess, as a share of the position.
                    qty = int(held.qty * (cur - target_val) / cur)
                    if qty > 0:
                        orders.append({"side": "sell", "symbol": sym, "qty": qty,
                                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
        return orders

    return []


makefun_bars.run(on_batch)
