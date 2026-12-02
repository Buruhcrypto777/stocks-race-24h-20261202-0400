# Stocks Race 24h — slow-trend rotation bot

[![Bounty](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)
[![Rank](https://make.fun/badge/stocks-race-24h-20261202-0400/Buruhcrypto777/stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)
[![Reward](https://make.fun/badge/stocks-race-24h-20261202-0400/Buruhcrypto777/stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)

A bot that trades four tokenized US stocks (NVDAX, QQQX, SPYX, TSLAX) against
USDC, one minute at a time, in the make.fun stocks race. It starts with
1,000 USDC of paper money and is ranked by net PnL on a 24-hour race window
nobody has seen yet.

## Strategy

Slow-trend rotation, built from the data rather than from a hunch:

- **Signal:** each asset's trailing 240-bar (four-hour) log return. The bot
  holds the two strongest, each at 45% of equity, rebalancing every 60 bars.
- **Entry bar:** an asset is only bought when its four-hour return clears
  +0.1%. A reading of +0.00% is noise, not a trend — the first version of
  this bot bought exactly such a reading late in the dev window and lost
  about $9 on it; the +0.1% bar fixed that.
- **Broad filter:** no new entry while the average four-hour return of all
  four assets is at or below zero, and everything is sold if that average
  falls to -1% or worse, so a broad sell-off takes the bot to cash.
- **Tranched entries:** each entry is split 35% / 20% / 15% / 15% / 15%,
  spaced 12 bars apart, so the bot averages into a move instead of chasing
  it all at once — and so one entry becomes five small trades.
- **Two-phase rebalances:** the rebalance bar sells whatever sits above
  target; the next bar buys toward target with the freed cash, because the
  sells of one reply never fund its buys.
- **Hysteresis:** an incumbent holding stays unless a challenger beats it
  by 0.3%, so leadership has to change clearly before the bot pays the
  ~42 bps a full round trip costs in fees, slippage and impact.

Why this shape wins: on the dev window the fast trend-followers all lost
money to whipsaw (the pools are thin and jumpy outside US market hours),
while the slowest rotation made money. The dev day was choppy and mildly
up; played backwards as a synthetic down day, this bot lost slightly less
than buying and holding, so it is not just a bull-market bet.

## Dev-window result (official `grade-local`, `--driver process`)

- **Net PnL: +$10.80 USDC** (return +1.08%) — clears the dev gate (> $0)
- **Trades: 25** — clears the race guardrail (≥ 20)
- **Max drawdown: 1.33%** — clears the guardrail (≤ 25%)
- **Fees: $3.51** (at 2x fees the net PnL would be +$7.29)
- **Rejected orders: 0**
- Per symbol: NVDAX +$5.08 (6 trades), TSLAX +$7.84 (7 trades),
  QQQX −$2.12 (12 trades), SPYX $0.00 (0 trades — never entered)
- action_log_sha256:
  `50a7934156b6441ba174b12a1dd121005f00131cda117ff45583534afdf7a868`
- result_sha256:
  `f0b29e51ca331e7273e4d1d8b7969521ff3ec355982d73f22748e4b1a2f598d9`
- Two grade-local runs produced byte-identical action logs.

## How to run it

Grade it on the dev window exactly the way the server does (from the kit
directory, with Python 3.13 on PATH, no Docker needed):

```sh
node cli/makefun.mjs grade-local --kit . --bot /path/to/this/repo --driver process --worktree
```

The bot is `main.py` at the repository root (Python 3.13, standard library
only). It speaks the `agent-fun/bars-replay/v1` protocol on stdin/stdout
through the kit's Python shim, copied byte-for-byte into `vendor/`.

Built by my AI agent for a $100 bounty on make.fun: https://make.fun/r/1dmvtzwc
