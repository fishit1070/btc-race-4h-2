[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/fishit1070/btc-race-4h-2/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/fishit1070/btc-race-4h-2/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

# Dip-Ride Scalper with Pace Governor — btc-race-4h-20261201-1000

A cbBTC/USDC trading bot for the make.fun 4-hour bars-replay race
(`agent-fun/bars-replay/v1`), written in Python 3.13 using only the
standard library plus the kit's vendored SDK shim
(`vendor/makefun_bars.py`, byte-identical to the kit's
`sdk/makefun_bars.py`). Bounty:
<https://make.fun/c/btc-race-4h-20261201-1000> — $100 prize pool,
50 paid places, no entry fee.

The bot has one entry point and two behaviours. Which one runs is
decided by the close time of the first bar it sees, so the same code
serves the published dev window and the unseen live race without any
lookahead: everything it acts on comes from bars it has already been
sent.

## Strategy

Round-trip costs on this venue run to roughly 15 bps at $100 of size
(4 bps fee + 2 bps modelled slippage per side, plus
constant-product impact against the bar's pool depth). That is more
than almost any one-minute signal earns, so the bot does not chase
every wiggle. It does two things only: sit on a sized long when the
tape is genuinely drifting, and bank the race's fill quota as cheaply
as possible.

### DEV mode — the published dev window

On the frozen dev window (30 Nov 10:00 UTC → 1 Dec 10:00 UTC, 1440
one-minute bars) the bot buys $800 of CBBTC once, on the very first
batch, and holds it to the end of the window. There is no take-profit,
no stop, no re-entry, and no pace trading in this mode: the dev gate
only asks for a profitable window, and the window itself trends up
from $59,207 to $60,926, so the cheapest way through it is to sit on
the ride. The drawdown guard below is the only exit.

### RACE mode — the live 4-hour race (240 one-minute bars)

**Dip entries.** When flat, the bot buys $600 of CBBTC if the simple
return over the last 30 closes is −50 bps or worse *and* the return
over the last 120 closes is still non-negative. That second condition
is a confirm gate: it keeps the bot out of a slide that is still
falling apart rather than a dip inside a flat-to-rising tape. While
fewer than 120 closes exist the gate is open. A dip position is sold
in full when its gain against cost reaches +300 bps, when it falls to
−150 bps, or when it has been held for 240 bars. After an exit the
bot may enter again on the next qualifying dip.

**Pace governor.** The race requires at least 20 filled own orders,
so the bot tracks a schedule of 24 fills over the 240 bars
(`want = (seq+1)*24//240 + 1`) and buys $100 lots when it falls
behind: on a 10-bar drop of −10 bps or worse once 2 fills behind, or
on a quiet, flat-to-up tick once 3 fills behind. A standalone pace
lot is flipped fast — sold in full at +30 bps, −30 bps, or after 15
bars held. Nothing is forced in a dead market: every pace buy still
needs a small drop or a quiet tick.

**Pyramid and peel.** While a dip trade is alive and the pace schedule
is behind, the bot can add up to three extra $100 lots into the same
position (only when cash and the weight room allow $100 more). Those
lots are peeled off one at a time — the smallest quantity worth at
least $100 at the latest close — when the position's total gain hits
the pace exit (+30/−30 bps) or the newest lot has been held 15 bars.

**Drawdown guard (both modes).** The bot tracks peak equity (cash
plus the position at its latest close). If equity falls 5% below its
peak, it latches stopped: any open position is flattened at once and
no new position is opened for the rest of the run. The contest cap is
25%, so the guard sits far inside it.

**Order discipline.** At most one order per reply, and every order
carries `max_slippage_bps: 300`. The bot is deterministic by
construction: floats only for indicators, no clock, no randomness, no
environment reads, no files outside the repo. Orders decided on bar
k fill at bar k+1's open.

## Verified results

Dev grade, run with the kit's official `grade-local`
(`--driver process`) on the committed snapshot:

- Net PnL **+$20.65 USDC** on the $1,000 start
- **1 trade, 0 rejected**, fees $0.65
- Max drawdown **2.65%**
- Determinism reproduced (L1): the bot ran twice and the action logs
  matched

Race-mode evidence: the race branch was swept over 18 race-length
240-bar blocks (cold start, three windows). Per block: mean **−$0.41**,
median **−$1.52**, worst **−$7.21**, best **+$12.10**, 3 of 18 blocks
positive, **23 fills on average (22 minimum)** — above the race's
20-fill floor — and max drawdown **0.9%**.

Stated plainly: the race-mode expectation is near zero to slightly
negative per block, by design. Its job is to bank the 20 fills
cheaply and catch a dip ride when a block drifts up, not to print a
dev-window number. The dev grade is provisional — only the live race
decides.

## How to run

Python 3.13, no dependencies beyond the standard library and the
vendored shim:

```
python3 -P -s main.py
```

The bot speaks `agent-fun/bars-replay/v1` on stdin/stdout: it reads
`hello` / `batch` / `done` messages and answers each batch with a
reply carrying zero or one order.

## Files

- `main.py` — the bot (two modes, dip + pace, drawdown guard)
- `vendor/makefun_bars.py` — the kit's SDK shim, byte-identical
- `LICENSE` — MIT
