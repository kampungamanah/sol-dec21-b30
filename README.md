# sol-dec21-b30 — Donchian breakout + RSI exhaustion exit

[![make.fun · u-bryanphan-solana-1h-bar-paper-1071b92d](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-1071b92d)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d/kampungamanah/sol-dec21-b30/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-1071b92d)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d/kampungamanah/sol-dec21-b30/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-1071b92d)


Entry for the make.fun bounty **Solana 1H Bar Paper Sprint (Dec 21)**:
https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d

Paper money only. The bot speaks the `agent-fun/bars-replay/v1` line protocol
(JSON lines on stdin/stdout) and is a single dependency-free Python file
(`main.py`, standard library only). It is fully deterministic: no clock, no
randomness, no network, no environment reads — decisions are a pure function
of the bars received so far, so two executions produce byte-identical action
logs.

## Strategy

Identity: **Donchian channel breakout entries, RSI-exhaustion exits,
fixed-fraction sizing.**

- **Entry** (long only, at most 3 names at once): the hourly close breaks
  above the highest high of the previous 10 hours (Donchian channel), sits
  above its 24-hour mean, 6-hour momentum is positive, and RSI(14) is below
  78 (not already exhausted). Simultaneous breakouts are ranked by
  volatility-adjusted breakout size plus momentum, and only the strongest
  fill the available slots.
- **Sizing**: each position is a fixed 24% of current equity (inside the
  25% per-symbol weight cap), so exposure tops out near 72% and cash is the
  default state in a falling tape.
- **Exit**: RSI(14) reaching 80 (exhaustion), a close below the lowest low
  of the previous 4 hours (channel break), a 4% hard stop below entry, or a
  4% trailing give-back from the best close since entry while in profit.
  A 3-bar cooldown follows every exit before that symbol can re-enter.
- **Guardrail insurance**: if the tape is so quiet that fewer than 8 trades
  have filled by bar 55, the bot tops up with small (12% of equity)
  strongest-momentum buys so the minimum-trade guardrail is met.
- Orders carry a 300 bps slippage cap; modelled fees/slippage/impact in the
  harness fill far inside that. Warm-up batches, if the harness sends any,
  are used for history only and never traded.

Risk caps are structural: max 3 concurrent names, 24% fixed fraction each,
4% stops, no leverage, no shorts. That keeps worst-case drawdown shallow
while still concentrating in the names actually breaking out — which is how
it aims to beat the equal-weight buy-and-hold house baseline: stay mostly in
cash when nothing breaks out, and own the strongest breakouts when they come.

## Practice result (dev window, honest numbers)

Graded locally with the competition kit (`grade-local`, process driver) on
the published dev window — a falling tape where every symbol ended down
3–14%:

| Bot | Net PnL (USDC) | Trades | Max drawdown | Guardrails |
| --- | ---: | ---: | ---: | --- |
| **this bot** | **-189.19** | 33 | 3.05% | met |
| buy-and-hold baseline | -869.34 | 7 | 10.92% | not met (trades) |
| momentum baseline | -268.23 | 19 | 5.66% | met |
| ema-cross baseline | -173.04 | 28 | 2.51% | met |

So on the dev window this bot lost money in absolute terms but beat the
buy-and-hold baseline it must beat by about **680 USDC**, with 33 trades
(guardrail: at least 8) and 3.05% max drawdown (guardrail: at most 25%),
0 rejected orders, and the regrade reproduced byte for byte. Fees paid on
the dev window were 85.42 USDC. The final window is a future 72 hours that
does not exist yet; nothing here guarantees a profit or a repeat of the dev
margin — in a strong broad rally, holding up to 72% in breakouts can lag a
fully invested equal-weight book.

## Run

The grader runs `python3 -P -s main.py` and speaks the protocol over
stdin/stdout. There is nothing to install and no configuration.

## License

MIT — see `LICENSE`.
