[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/LilyxDity/btc-ledger/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/LilyxDity/btc-ledger/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

# BTC Ledger — causal trend rotation bot

A Python 3.13 (standard library only) trading bot for make.fun's "BTC Ledger:
Trade 3 Assets, Keep the Most BTC" bounty. It answers each 15-minute candle
line (ETH, SOL, RAY quoted in BTC) with one `hold` / `buy` / `sell` decision
on stdin/stdout, starting from 1 BTC of paper money. The score is the final
BTC times one minus the worst drawdown, so the bot is built to capture
confirmed trends while keeping its equity curve shallow.

## How it decides

- **One position at a time**, in the strongest asset by 8-candle momentum.
- **Entry gate:** EMA(8) above EMA(24) by 0.2%, 8-candle momentum above
  +0.5%, and 24-candle momentum beyond 1.4 standard deviations of the
  asset's own recent noise — persisted for 2 candles. Size 60% of holdings
  (20% when drawdown already exceeds 3%).
- **Exits:** 2.2% trailing stop from the peak close since entry, momentum
  break, EMA trend flip, rotation into a clearly stronger asset, and a hard
  drawdown guard that goes flat past 5% drawdown.
- **State:** an exact integer-pBTC mirror of the ledger (balances, fills at
  next-step opens, equity at step closes), so the guard reads the scored
  drawdown directly.
- **Eligibility:** a small forced trade late in the window guarantees at
  least one filled trade even in a trendless market.

Everything is causal — decisions use only candles already received — and
deterministic: the same input lines always produce the same answers. See
[STRATEGY.md](STRATEGY.md) for the full description.
