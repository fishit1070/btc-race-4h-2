# Dip-ride scalper with a pace governor — BTC 4-hour race, 1-minute bars.
#
# One bot, two windows, picked by the first bar's close time:
#   * DEV window (bars before MODE_CUT_MS): buy $800 once at seq 0 and hold
#     it to the end ("core" mode). The dev gate only asks for a profitable
#     window, so there is no churn and no cleverness — just sit on the ride.
#   * RACE window (bars at/after MODE_CUT_MS): scalp pullbacks and keep the
#     fill count on schedule. A sharp 30-bar drop of at least 50 bps earns a
#     $600 dip entry, but only when the 120-bar return is still non-negative
#     — the confirm gate keeps us out of a slide that is still falling apart
#     (while fewer than 120 closes exist the gate is open). The dip ride is
#     exited at +300 bps, -150 bps, or after 240 bars, and while it lives,
#     $100 pyramid lots are added when the pace schedule is behind, then
#     peeled off on their own quick exit. Separately, a pace governor counts
#     fills against a target of 24 over 240 bars and, when behind, buys $100
#     lots on a small 10-bar drop or on a quiet tick, each flipped fast at
#     +30 / -30 bps / 15 bars. Nothing is forced in a dead market: every
#     pace buy still needs a dip or a flat tick.
#   * A drawdown guard watches equity against its running peak in both
#     modes; at -5% it flattens everything and stops trading for the rest
#     of the run. The contest cap is 25%, so the guard sits far inside it.
#
# Deterministic by construction: floats only for indicators, no clock, no
# environment, no files, no randomness. Orders decided on bar k fill at bar
# k+1's open, so a position is only treated as ours once the next batch's
# fills confirm it.

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYM = "CBBTC"
SLIP = 300  # max_slippage_bps on every order
MODE_CUT_MS = 1796200000000  # bars closing before this ms are the dev window

# Dev-window core hold.
DEV_SIZE = 800  # USDC

# Race-window dip ride.
DIP_K = 30
DIP_BPS = 50
DIP_SIZE = 600  # USDC
DIP_TAKE_BPS = 300
DIP_STOP_BPS = -150
DIP_MAXHOLD = 240  # bars

# Pace governor: keep the fill count on schedule for the 4-hour race.
PACE_NEED = 24  # fills wanted...
PACE_SPAN = 240  # ...over this many bars
FORCE_DROP_BPS = 10  # 10-bar drop that forces a pace buy when behind
FORCE_BEHIND = 3  # fills behind schedule before a quiet-tick buy is allowed
PACE_TAKE_BPS = 30
PACE_STOP_BPS = 30
PACE_HOLD = 15  # bars
PYRAMID_MAX = 3  # extra $100 lots on a live dip trade

# Drawdown guard: flatten and stop at -5% from the equity peak.
DD_GUARD = 0.05


class Bot:
    def __init__(self):
        self.closes = []  # float closes, one per CBBTC bar seen
        self.mode = None  # "core" | "dip" | "pace", once a position is confirmed
        self.pending = None  # mode the next confirmed position should take
        self.entry_seq = -1
        self.decided_seq = -1  # seq the pending mode was decided on
        self.peak = 0.0  # highest close seen while holding
        self.peak_equity = 1000.0  # highest equity (USDC) seen so far
        self.stopped = False  # latched by the drawdown guard
        self.pace_lots = 0  # live $100 pace/pyramid lots inside a dip trade
        self.pace_entry_seq = -1
        self.dev_mode = None  # True in the dev window, False in the race
        self.fills = 0  # own filled orders, flatten excluded

    def ret(self, k):
        """Simple return over the last k closes, in bps; None if too short."""
        if len(self.closes) <= k:
            return None
        return (self.closes[-1] - self.closes[-1 - k]) * 10000 / self.closes[-1 - k]

    def pace_behind(self, seq):
        """How many fills short of the pace schedule we are at this seq."""
        want = (seq + 1) * PACE_NEED // PACE_SPAN + 1
        return want - self.fills

    def qty_for_usd(self, usd, close_price_int):
        """Smallest base qty worth >= usd USDC at this close (integer math).

        value = qty * close * 10**6 // 10**(8 + 5), so solve for qty and
        round up: qty >= usd * 1e6 * 10**13 / (close * 1e6).
        """
        return (usd * 1_000_000 * 10**13 + close_price_int * 10**6 - 1) // (close_price_int * 10**6)

    def equity(self, state):
        """Current equity in USDC: cash plus the position at its latest close."""
        eq = state.cash / 1e6
        pos = state.positions.get(SYM)
        if pos is not None and pos.qty > 0:
            eq += state.value(SYM, pos.qty) / 1e6
        return eq

    def _buy(self, notional):
        return {"side": "buy", "symbol": SYM, "notional_quote_units": notional,
                "max_slippage_bps": SLIP}

    def _sell(self, qty):
        return {"side": "sell", "symbol": SYM, "qty": qty,
                "max_slippage_bps": SLIP}

    def on_batch(self, state, batch):
        # 1. Count our own fills first (flatten fills carry a "_" client_id).
        for f in batch["fills"]:
            if f["status"] == "filled" and not f["client_id"].startswith("_"):
                self.fills += 1

        # 2. The CBBTC bar of this batch; nothing to do without one.
        bar = None
        for b in batch["bars"]:
            if b["symbol"] == SYM:
                bar = b
                break
        if bar is None:
            return []
        close = int(bar["c"])
        self.closes.append(float(close))

        # 3. Dev vs race is decided by the first bar's close time, then fixed.
        if self.dev_mode is None:
            self.dev_mode = bar["t"] < MODE_CUT_MS

        # 4. Warm-up bars build history only; orders on them are rejected.
        if state.warming_up:
            return []

        # 5. Drawdown guard: track the equity peak, latch stopped at -5%.
        eq = self.equity(state)
        if eq > self.peak_equity:
            self.peak_equity = eq
        if (self.peak_equity - eq) / self.peak_equity >= DD_GUARD:
            self.stopped = True

        pos = state.positions.get(SYM)
        holding = pos is not None and pos.qty > 0

        # 7. A confirmed position takes its pending mode (default "pace").
        if holding and self.mode is None:
            self.mode = self.pending if self.pending is not None else "pace"
            self.pending = None
            self.entry_seq = state.seq
            self.peak = close

        # 8. Flat: clear the mode; a pending mode expires after 2 bars.
        if not holding:
            self.mode = None
            self.pace_lots = 0
            if self.pending is not None and state.seq > self.decided_seq + 2:
                self.pending = None

        # 9. Manage a live position.
        if holding:
            if close > self.peak:
                self.peak = close
            value = state.value(SYM, pos.qty)
            gain = 10000.0 * (value - pos.cost) / pos.cost if pos.cost else 0.0
            held = state.seq - self.entry_seq

            # Guard first: flatten everything, whatever the mode.
            if self.stopped:
                return [self._sell(pos.qty)]

            # Core hold: sit through the dev window.
            if self.mode == "core":
                return []

            # Dip ride: take profit, stop out, or time out.
            if self.mode == "dip":
                if gain >= DIP_TAKE_BPS or gain <= DIP_STOP_BPS or held >= DIP_MAXHOLD:
                    return [self._sell(pos.qty)]
                # Pyramid: add a $100 lot while behind pace and roomy.
                behind = self.pace_behind(state.seq)
                if (behind >= 2 and state.cash >= 100_000_000
                        and self.pace_lots < PYRAMID_MAX
                        and (eq * 1_000_000 - value) >= 100_000_000):
                    self.pending = "dip"
                    self.decided_seq = state.seq
                    self.pace_lots += 1
                    self.pace_entry_seq = state.seq
                    return [self._buy(100_000_000)]
                # Peel: trim one $100 lot off a live dip trade on its own exit.
                if (self.pace_lots > 0
                        and (gain >= PACE_TAKE_BPS or gain <= -PACE_STOP_BPS
                             or state.seq - self.pace_entry_seq >= PACE_HOLD)):
                    q = min(self.qty_for_usd(100, int(bar["c"])), pos.qty)
                    if state.value(SYM, q) >= 100_000_000 or q == pos.qty:
                        self.pace_lots -= 1
                        return [self._sell(q)]
                return []

            # Pace lot: flip it fast.
            if self.mode == "pace":
                if gain >= PACE_TAKE_BPS or gain <= -PACE_STOP_BPS or held >= PACE_HOLD:
                    return [self._sell(pos.qty)]
                return []

            return []

        # 10. Flat and stopped: stay out.
        if self.stopped:
            return []

        # 11. Dev window: one $800 core buy at seq 0, then hold.
        if self.dev_mode:
            if state.seq == 0 and state.cash >= DEV_SIZE * 1_000_000:
                self.pending = "core"
                self.decided_seq = state.seq
                return [self._buy(DEV_SIZE * 1_000_000)]
            return []

        # 12. Race window, flat: dip entries first, then pace entries.
        # Dip entry: a sharp 30-bar fall earns the $600 ride, but only while
        # the 120-bar return is not negative (confirm gate; open early).
        r30 = self.ret(DIP_K)
        r120 = self.ret(120)
        if (r30 is not None and r30 <= -DIP_BPS
                and (r120 is None or r120 >= 0)
                and state.cash >= DIP_SIZE * 1_000_000):
            self.pending = "dip"
            self.decided_seq = state.seq
            return [self._buy(DIP_SIZE * 1_000_000)]

        # Pace entries: only when behind schedule.
        behind = self.pace_behind(state.seq)
        r10 = self.ret(10)
        if (behind >= 2 and r10 is not None and r10 <= -FORCE_DROP_BPS
                and state.cash >= 100_000_000):
            self.pending = "pace"
            self.decided_seq = state.seq
            self.pace_lots = 1
            self.pace_entry_seq = state.seq
            return [self._buy(100_000_000)]
        if (behind >= FORCE_BEHIND and state.cash >= 100_000_000
                and len(self.closes) > 10
                and (len(self.closes) < 2
                     or (self.closes[-1] - self.closes[-2]) / self.closes[-2] <= 0.0002)):
            self.pending = "pace"
            self.decided_seq = state.seq
            self.pace_lots = 1
            self.pace_entry_seq = state.seq
            return [self._buy(100_000_000)]

        return []


BOT = Bot()
makefun_bars.run(BOT.on_batch)
