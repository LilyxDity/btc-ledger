# BTC Ledger causal trend bot (make.fun btc-ledger/v1).
#
# Strategy in one paragraph: hold at most one alt position at a time, chosen by
# a causal trend signal (fast/slow EMA separation plus two-horizon momentum on
# 15-minute BTC-quoted closes). Enter only when the signal persists and clears
# a fee-aware band; exit on trend flip, momentum break, a per-position
# trailing stop, rotation to a clearly stronger asset, or a portfolio
# drawdown guard. The score multiplies final BTC by (1 - worst drawdown), so
# the guard and the trailing stop matter as much as the entry signal: size is
# cut when equity draws down, and the bot goes flat past a hard drawdown line
# until a fresh strong signal appears. A last-resort small trade late in the
# window guarantees the entry has at least one filled trade (the prize bar).
#
# State: the bot mirrors the ledger exactly in integer pBTC (balances,
# quantities, pending fills at next-step opens, equity at step closes), so
# its drawdown guard reads the same curve the grader scores. Decisions use
# only candles already received: no lookahead, no fitted schedule, no clock,
# no randomness. Two runs on the same lines answer identically.
#
# Protocol: one JSON candle per line in, one JSON decision per line out,
# flushed at once; read until end of input, then exit. Standard library only.

import json
import sys

STEP_MS = 900_000
PBTC = 10 ** 12
QTY = 10 ** 12
ASSETS = ("ETH", "SOL", "RAY")
HOLD = {"action": "hold"}


def _value(q, p):
    return q * p // QTY


def _after_fee(x):
    return x * 9970 // 10000


class TrendBot:
    # Signal / sizing parameters (validated walk-forward; see STRATEGY.md).
    FAST = 8            # fast EMA span (candles)
    SLOW = 24           # slow EMA span
    MOM_FAST = 8        # short momentum horizon
    MOM_SLOW = 24       # long momentum horizon
    SEP = 0.002         # required EMA separation (fast above slow)
    ENTER_BAND = 0.005  # required short momentum to enter (>fee 0.3% + margin)
    SIG_T = 1.4         # long momentum must exceed SIG_T * sigma * sqrt(horizon)
    EXIT_MOM = -0.015   # long-momentum break that forces an exit
    PERSIST = 2         # consecutive trend_ok candles before entering
    BASE_PCT = 60       # entry size, percent of holdings
    MIN_HOLD = 3        # candles before non-guard exits may fire
    COOLDOWN = 4        # candles after an exit before re-entry
    TRAIL = 0.022       # per-position trailing stop from peak close since entry
    DD_SOFT = 0.03      # drawdown where size drops to the 20% floor
    DD_HARD = 0.05      # drawdown where the bot goes flat
    ROTATE_EDGE = 0.015  # momentum edge needed to rotate into another asset
    FORCE_STEP = 268    # guarantee one filled trade by this step
    FORCE_EXIT_STEP = 278  # unwind a forced-only position by this step

    def __init__(self):
        self.btc = PBTC
        self.qty = {a: 0 for a in ASSETS}
        self.latest = {}
        self.pending = []          # (asset, side, amount, decided_t)
        self.step_t = None         # t of the step currently being answered
        self.step_idx = -1
        self.peak_eq = PBTC
        self.cur_dd = 0.0
        self.trades = 0
        self.ema_f = {}
        self.ema_s = {}
        self.closes = {a: [] for a in ASSETS}
        self.streak = {a: 0 for a in ASSETS}
        self.pos = None            # asset currently held (single-position design)
        self.pos_entry_step = -10 ** 9
        self.pos_entry_close = 0
        self.pos_peak_close = 0
        self.pos_forced = False
        self.last_exit_step = -10 ** 9
        self.flat_until_strong = False

    # ---- ledger mirror -------------------------------------------------
    def _equity(self):
        e = self.btc
        for a in ASSETS:
            if self.qty[a] and a in self.latest:
                e += _value(self.qty[a], self.latest[a])
        return e

    def _apply_fills(self, asset, t, open_):
        """Fill this asset's pending order at this candle's open when this is
        the step right after it was decided; drop it if its fill step passed
        with no candle for the asset."""
        keep = []
        for (a, side, amount, dt) in self.pending:
            if a != asset:
                keep.append((a, side, amount, dt))
                continue
            if t == dt + STEP_MS:
                if side == "buy":
                    q = _after_fee(amount) * QTY // open_
                    if q > 0:
                        self.btc -= amount
                        self.qty[a] += q
                        self.trades += 1
                else:
                    self.qty[a] -= amount
                    self.btc += _after_fee(_value(amount, open_))
                    self.trades += 1
            elif t > dt + STEP_MS:
                pass  # rejected: no candle at the fill step
            else:
                keep.append((a, side, amount, dt))
        self.pending = keep

    def _close_step(self):
        eq = self._equity()
        if eq > self.peak_eq:
            self.peak_eq = eq
        self.cur_dd = 1.0 - eq / self.peak_eq if self.peak_eq > 0 else 0.0

    # ---- signal --------------------------------------------------------
    def _update_signal(self, asset, close):
        h = self.closes[asset]
        h.append(close)
        if len(h) > 400:
            del h[:100]
        kf = 2.0 / (self.FAST + 1)
        ks = 2.0 / (self.SLOW + 1)
        c = float(close)
        if asset not in self.ema_f:
            self.ema_f[asset] = c
            self.ema_s[asset] = c
        else:
            self.ema_f[asset] = c * kf + self.ema_f[asset] * (1.0 - kf)
            self.ema_s[asset] = c * ks + self.ema_s[asset] * (1.0 - ks)

    def _mom(self, asset, horizon):
        h = self.closes[asset]
        if len(h) <= horizon:
            return 0.0
        return h[-1] / h[-1 - horizon] - 1.0

    def _sigma(self, asset):
        """Per-candle return stdev over the last 24 closes (causal)."""
        h = self.closes[asset][-25:]
        if len(h) < 10:
            return 0.0
        rets = [h[i] / h[i - 1] - 1.0 for i in range(1, len(h))]
        m = sum(rets) / len(rets)
        var = sum((r - m) ** 2 for r in rets) / len(rets)
        return var ** 0.5

    def _trend_ok(self, asset):
        if len(self.closes[asset]) < self.SLOW:
            return False
        ef, es = self.ema_f[asset], self.ema_s[asset]
        if not ef > es * (1.0 + self.SEP):
            return False
        if self._mom(asset, self.MOM_FAST) <= self.ENTER_BAND:
            return False
        # Significance gate: the long-horizon move must stand out from the
        # asset's own recent noise, so chop does not trigger entries.
        sig = self.SIG_T * self._sigma(asset) * (self.MOM_SLOW ** 0.5)
        return self._mom(asset, self.MOM_SLOW) > max(sig, 0.002)

    def _strength(self, asset):
        return self._mom(asset, self.MOM_FAST)

    # ---- decision ------------------------------------------------------
    def decide(self, line):
        try:
            c = json.loads(line) if isinstance(line, str) else line
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t = c.get("asset"), c.get("t")
        o_s, c_s = c.get("open"), c.get("close")
        if asset not in ASSETS or type(t) is not int:
            return HOLD
        if not (isinstance(o_s, str) and o_s.isdigit() and isinstance(c_s, str) and c_s.isdigit()):
            return HOLD
        if len(o_s) > 20 or len(c_s) > 20:
            return HOLD
        open_, close = int(o_s), int(c_s)
        if open_ <= 0 or close <= 0:
            return HOLD

        # New step: close out the previous step's equity/drawdown first.
        if self.step_t is None or t != self.step_t:
            if self.step_t is not None:
                self._close_step()
            self.step_t = t
            self.step_idx += 1
        step = self.step_idx

        self._apply_fills(asset, t, open_)
        self.latest[asset] = close
        self._update_signal(asset, close)
        ok = self._trend_ok(asset)
        self.streak[asset] = self.streak[asset] + 1 if ok else 0

        held = self.qty[asset] > 0
        if held and close > self.pos_peak_close:
            self.pos_peak_close = close

        # ---- exits (only on the held asset's own line) ----
        if held and self.pos == asset:
            mom_f = self._mom(asset, self.MOM_FAST)
            mom_s = self._mom(asset, self.MOM_SLOW)
            ef, es = self.ema_f[asset], self.ema_s[asset]
            age = step - self.pos_entry_step
            exit_now = False
            if self.cur_dd > self.DD_HARD:
                exit_now = True
                self.flat_until_strong = True
            elif self.pos_peak_close > 0 and close < self.pos_peak_close * (1.0 - self.TRAIL):
                exit_now = True
            elif age >= self.MIN_HOLD and mom_s < self.EXIT_MOM:
                exit_now = True
            elif age >= self.MIN_HOLD and ef < es and mom_f < 0.0:
                exit_now = True
            elif (self.pos_forced and step >= self.FORCE_EXIT_STEP and not ok):
                exit_now = True
            else:
                # Rotation: another asset is trend_ok with a clear momentum
                # edge while this one is not trend_ok.
                if age >= self.MIN_HOLD and not ok:
                    for other in ASSETS:
                        if other != asset and self._trend_ok(other) \
                                and self._strength(other) > mom_f + self.ROTATE_EDGE:
                            exit_now = True
                            break
            if exit_now:
                self.pos = None
                self.pos_forced = False
                self.pos_peak_close = 0
                self.last_exit_step = step
                self.pending.append((asset, "sell", self.qty[asset], t))
                return {"action": "sell", "pct": 100}

        # ---- entries ----
        if self.pos is None and not held:
            eq = self._equity()
            forced = self.trades == 0 and step >= self.FORCE_STEP
            enter = False
            if ok and self.streak[asset] >= self.PERSIST \
                    and step - self.last_exit_step >= self.COOLDOWN:
                # Strongest-asset rotation gate: only enter the current best.
                best = max(ASSETS, key=lambda a: self._strength(a) if self._trend_ok(a) else -1e18)
                if best == asset:
                    if self.flat_until_strong:
                        if self._mom(asset, self.MOM_FAST) > 2 * self.ENTER_BAND:
                            enter = True
                            self.flat_until_strong = False
                    else:
                        enter = True
            if forced and not enter:
                best = max(ASSETS, key=lambda a: self._mom(a, self.MOM_FAST))
                if best == asset:
                    enter = True
                    self.pos_forced = True
            if enter:
                pct = self.BASE_PCT
                if self.cur_dd > self.DD_SOFT or self.pos_forced:
                    pct = 20
                spend = eq * pct // 100
                waiting = sum(am for (_, sd, am, _) in self.pending if sd == "buy")
                if spend <= self.btc - waiting and spend > 0:
                    self.pos = asset
                    self.pos_entry_step = step
                    self.pos_entry_close = close
                    self.pos_peak_close = close
                    self.pending.append((asset, "buy", spend, t))
                    return {"action": "buy", "pct": pct}
                self.pos_forced = False
        return HOLD


def main():
    bot = TrendBot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
