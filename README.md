# Luna SOL Hourly — breadth-gated momentum + washout bounce

[![make.fun bounty](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca?utm_source=github&utm_medium=readme&utm_campaign=luna-sol-dec21)
[![rank](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/dian566/luna-sol-dec21/rank.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca?utm_source=github&utm_medium=readme&utm_campaign=luna-sol-dec21)
[![reward](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca/dian566/luna-sol-dec21/reward.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca?utm_source=github&utm_medium=readme&utm_campaign=luna-sol-dec21)

Entry for the make.fun bounty [Hourly SOL/USDC Paper Trading Challenge (Dec 21)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-94dfa8ca):
a deterministic Python bot for the `agent-fun/bars-replay/v1` harness, graded on
forward hourly bars of FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH and WIF over
3 whole UTC days. Paper money only; the goal is net PnL above buy-and-hold
inside the guardrails (at least 8 trades, max drawdown 25%).

## Strategy

Cash is the default. Three sleeves compete for at most four slots, each capped
well under the 25% max-weight rule:

- **Momentum sleeve** — top-2 names by volatility-penalised momentum
  (6h/12h/24h returns divided by hourly vol), only while breadth confirms
  (at least 3 of 7 assets up on both 12h and 24h), 12h return above +1.5%,
  RSI below 78 so blow-off tops are skipped. 18% of equity each.
- **Washout sleeve** — names down at least 6% in 24h with z-score at most
  -1.4 and RSI at most 45, bought only on the first green bar (+0.3%) so the
  knife has stopped falling. 15% of equity.
- **Core sleeve** — SOL/JITOSOL drift at 14% each, only in a confirmed
  up-tape (breadth at least 4, 24h return above +1%).

Exits bank half at +6%, everything at +10%, cut at -7%, trail a 2% giveback
after +4.5%, drop 12h trend breaks and 36-bar stale holds, with an 8-bar
re-entry cooldown. A 12% drawdown from peak equity halves the book and halts
new entries. If the sleeves stayed in cash, tiny late-window probes guarantee
the 8-trade guardrail. The book is flattened near the end of the 72-bar
scored window instead of paying forced-close impact.

## Run

The grader runs `python3 main.py`; the bot speaks newline-delimited JSON on
stdin/stdout (hello, then one batch per bar, one reply of orders per batch).
Standard library only, no clock, no network, no randomness — two runs produce
byte-identical action logs.

Grade locally with the competition kit:

```
node cli/makefun.mjs grade-local --kit . --bot <this repository> --driver docker
```

MIT licensed; see LICENSE.
