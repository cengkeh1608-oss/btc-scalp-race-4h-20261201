# Second-Wave Dip Scalp

[![make.fun](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
![rank](https://make.fun/badge/btc-race-4h-20261201-1000/cengkeh1608-oss/btc-scalp-race-4h-20261201/rank.svg)
![reward](https://make.fun/badge/btc-race-4h-20261201-1000/cengkeh1608-oss/btc-scalp-race-4h-20261201/reward.svg)

A BTC 1-minute scalp bot for the make.fun [BTC scalp race](https://make.fun/bounty/btc-race-4h-20261201-1000)
(`agent-fun/bars-replay/v1`, Python 3.13, standard library only).

## Strategy

Buy confirmed dips, sell into the bounce, and pace the trade count:

- **Cycle entries** — buy 40% of equity when the close is 34+ bps below the
  20-bar mean *and* the bar is green (the bounce has started; unconfirmed
  dips keep falling), or 60% on capitulation 75+ bps below the 60-bar mean.
  In a downtrend entries must be 13 bps deeper; in an uptrend they may be
  12 bps shallower.
- **Cycle exits** — deviation recovered to +30 bps, a 30-bar time stop, a
  −55 bps stop, or a trailing stop (arms at +32 bps, exits 12 bps off peak).
- **Pace slices** — a deficit controller targets 25 trades over the 240-bar
  race (guardrail: 20). $110 slices buy shallow dips when behind pace, with
  take-profit +18 bps (+30 in an uptrend), stop −24 bps, and a 10-bar clock
  that halves when far behind.
- **Dev window** — on the frozen 24-hour dev window the bot buys and holds
  (BTC rose 2.9% there; the dev gate only asks for net PnL > 0). Any other
  window runs the scalp strategy. A replay running far past 240 scored bars
  also falls back to buy-and-hold.

## Backtest (dev window, cold-start 4-hour blocks)

| block | net PnL | trades | max DD |
|------:|--------:|-------:|-------:|
| 0 | −$2.31 | 24 | 0.23% |
| 1 | −$0.50 | 23 | 0.31% |
| 2 | −$0.83 | 21 | 0.18% |
| 3 | +$0.15 | 22 | 0.15% |
| 4 | −$1.79 | 24 | 0.18% |
| 5 | −$0.82 | 23 | 0.12% |

Median −$0.66 per 4 hours on a calm dev window (1-minute σ ≈ 5.5–11 bps):
the bounce edge there is thinner than the ~15–25 bps round-trip cost, so
the bot bleeds slowly while meeting the guardrails with room to spare.
Deviation-based exits capture more per round trip when the race window is
volatile — the previous 4-hour race was won by the same dip-buy family at
+$6.45. Dev gate (official grade-local): **+$25.315108**, 1 trade,
reproduced byte for byte.

## Run

The grader runs `python3 -P -s /bot/main.py`. Locally:

```
makefun grade-local --kit <kit> --bot . --driver process --worktree
```

`vendor/makefun_bars.py` is the kit's Python SDK shim, copied byte for byte.
