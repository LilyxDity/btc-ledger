# Strategy — causal trend rotation with a drawdown guard

The bot trades ETH, SOL and RAY against BTC on 15-minute candles. The final
window is future data, so every decision uses only candles already received:
no lookahead, no fitted schedule, no randomness, no clock. The same lines in
always produce the same decisions out.

## State

The bot mirrors the ledger exactly in integer pBTC: BTC balance, quantity per
asset, latest closes, and pending orders filled at the next step's opens. From
that mirror it computes total holdings and the equity curve at each step's
closes — the same curve the score's worst-drawdown term reads — so the
drawdown guard below reacts to the real scored quantity, not an estimate.

## Entry

At most one position is held at a time. An asset is *trend-ok* when all of
these hold on its BTC-quoted closes:

- EMA(8) is above EMA(24) by at least 0.2%;
- 8-candle momentum exceeds +0.5% (comfortably above the 0.3% trade fee);
- 24-candle momentum exceeds 1.4 × σ√24, where σ is the asset's own
  per-candle return standard deviation over the last 24 closes — the move
  must stand out from the asset's recent noise, which keeps chop from
  triggering entries.

The bot enters the strongest trend-ok asset (by 8-candle momentum) after the
signal persists for 2 consecutive candles, sized at 60% of total holdings
(20% when the portfolio drawdown already exceeds 3%).

## Exit

Any of these closes the position in full:

- **Trailing stop:** close falls 2.2% below the highest close since entry.
- **Momentum break:** 24-candle momentum below −1.5%.
- **Trend flip:** EMA(8) below EMA(24) with negative 8-candle momentum
  (after a 3-candle minimum hold).
- **Rotation:** another asset is trend-ok with a momentum edge of more than
  1.5 points while the held asset is not trend-ok.
- **Drawdown guard:** portfolio drawdown from peak equity exceeds 5% — go
  flat, and re-enter only on a fresh signal with 8-candle momentum above
  twice the entry band.

A 4-candle cooldown follows every exit.

## Eligibility floor

The prize bar needs at least one filled trade. If none has filled by step
268 of 288, the bot buys 20% of the asset with the best 8-candle momentum and
unwinds it by step 278 if no trend confirms — eligibility for roughly a
tenth of a percent of equity.

## Why this shape

The score is final BTC × (1 − worst drawdown), so a deep mid-window dip is
taxed twice: once in the final balance it leaves behind, once in the
multiplier. The design therefore spends its risk budget on confirmed trends
(significance gate, persistence, single strongest asset) and defends the
multiplier with the trailing stop and the drawdown guard, accepting that in
a trendless final window it will mostly sit in BTC and bleed only a little.
