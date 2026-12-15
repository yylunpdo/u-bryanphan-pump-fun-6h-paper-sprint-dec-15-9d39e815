"""Paper-only bot for the make.fun Pump.fun 6-hour replay sprint.

No wallet, no network, no real funds: this answers hello/batch
messages with orders for the replay harness, nothing else. Pure
Python standard library plus the vendored kit shim
(vendor/makefun_bot.py) speaking agent-fun/replay/v2.

How the parameters were picked: a batch-level simulator over the
kit's dev dataset (24h of pump.fun bonding-curve events, split into
four 6-hour chunks), with 2-slot delayed fills, 1.25% curve fees
per side and the harness tx fee. That simulator first reproduced
the previous edition's published chunk numbers exactly, then ran
a grid over reserve band, stake, take-profit, stop, trailing stop,
time stop and entry filters.

What the grid said, honestly: every variant loses on most dev
chunks; the least-bad region is early, small and picky.

- Entry only while a coin is young (<=60 slots since creation),
  has <=6 trades, 2-3 distinct buyers, zero sell volume so far,
  and real reserves between 1.0 and 2.9 SOL. The 1.0 SOL floor is
  forced: the order cap is 1% of real reserves and the guardrail
  round trip is >=0.01 SOL, so nothing below 1.0 SOL can qualify.
  A wider band (3.0+ SOL) scored best on the four aligned chunks
  but worse on half-shifted chunks, so 2.9 SOL is the compromise
  with the shallower worst chunk.
- Stake min(1% cap, 0.03 SOL), never under the 0.01 SOL
  guardrail minimum. Five positions max on 10 SOL paper capital
  keeps drawdown far under the 50% guardrail.
- Exits: take-profit +15%, stop-loss -40%, trailing stop armed
  at +5% keeping 97% of peak, 250-slot time stop. A tight trail
  beat the wider one: early-curve pumps that stall usually dump.
- Guardrail pacing: the bar is >=20 round trips of >=0.01 SOL.
  The strict band reached 24-45 round trips per dev chunk, but
  if a quiet final window falls behind pace (done+open under
  10/17/22 at 30k/60k/85k slots), filters relax in tiers so the
  bot still qualifies instead of ranking below every qualifier.

Deterministic: no clock, no randomness, no environment reads.
Coins are considered in batch event order, positions in insertion
order, so two runs of the same window agree byte for byte.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

LAMPORTS = makefun_bot.LAMPORTS_PER_SOL
STAKE_LAMPORTS = LAMPORTS * 30 // 1000          # 0.03 SOL
MIN_BUY_LAMPORTS = LAMPORTS // 100              # 0.01 SOL guardrail minimum
RESERVE_LO_LAMPORTS = LAMPORTS                  # 1.0 SOL
BUY_SLIPPAGE_BPS = 3000
SELL_SLIPPAGE_BPS = 10_000

TAKE_PROFIT = 1.15
STOP_LOSS = 0.60
TRAIL_ARM = 1.05
TRAIL_KEEP = 0.97
TIME_STOP_SLOTS = 250

# (elapsed slots, min round trips done+open, reserve cap SOL,
#  max distinct buyers, max trades, max age slots)
TIERS = (
    (85_000, 22, 8.0, 4, 14, 300),
    (60_000, 17, 4.0, 3, 10, 150),
    (30_000, 10, 2.9, 3, 8, 90),
    (0, 0, 2.9, 3, 6, 60),
)


class Coin:
    __slots__ = ("created_slot", "buyers", "buy_volume", "sell_volume", "trades")

    def __init__(self, slot):
        self.created_slot = slot
        self.buyers = set()
        self.buy_volume = 0
        self.sell_volume = 0
        self.trades = 0


class Bot:
    def __init__(self):
        self.start_slot = None
        self.coins = {}
        self.entered = set()
        self.sold_mints = set()
        self.entry_slot = {}
        self.peak_ratio = {}
        self.sell_pending = set()

    def _tier(self, state):
        elapsed = state.slot - self.start_slot
        done = len(self.sold_mints) + state.committed_position_count()
        for min_elapsed, min_done, reserve_cap, buyers, trades, age in TIERS:
            if elapsed > min_elapsed and done < min_done:
                return reserve_cap, buyers, trades, age
            if min_elapsed == 0:
                return reserve_cap, buyers, trades, age
        return TIERS[-1][2:]

    def on_batch(self, state, batch):
        if self.start_slot is None:
            self.start_slot = batch["slot"]
        caps = state.hello["caps"]
        orders = []

        for fill in batch["fills"]:
            if fill.get("side") == "sell" and fill.get("status") == "filled":
                if not str(fill.get("client_id", "")).startswith("_"):
                    self.sold_mints.add(fill["mint"])
                self.sell_pending.discard(fill["mint"])
                self.entry_slot.pop(fill["mint"], None)
                self.peak_ratio.pop(fill["mint"], None)
            elif fill.get("side") == "buy" and fill.get("status") == "filled":
                self.entry_slot.setdefault(fill["mint"], batch["slot"])

        # Exits first: a position that hit its stop should not wait
        # behind new entries for the per-batch order budget.
        for mint, holding in list(state.positions.items()):
            if mint in self.sell_pending or len(orders) >= caps["max_orders_per_batch"]:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete or not curve.virtual_token_reserves:
                continue
            price = curve.virtual_quote_reserves / curve.virtual_token_reserves
            ratio = holding.token_amount * price / max(holding.cost_lamports, 1)
            peak = max(self.peak_ratio.get(mint, ratio), ratio)
            self.peak_ratio[mint] = peak
            held = batch["slot"] - self.entry_slot.get(mint, batch["slot"])
            if (
                ratio >= TAKE_PROFIT
                or ratio <= STOP_LOSS
                or held >= TIME_STOP_SLOTS
                or (peak >= TRAIL_ARM and ratio <= peak * TRAIL_KEEP)
            ):
                orders.append(
                    {
                        "side": "sell",
                        "mint": mint,
                        "token_amount": holding.token_amount,
                        "max_slippage_bps": SELL_SLIPPAGE_BPS,
                    }
                )
                self.sell_pending.add(mint)

        reserve_cap, max_buyers, max_trades, max_age = self._tier(state)
        tx = state.tx_fee_lamports()
        free = state.free_cash_lamports()
        slots = caps["max_open_positions"] - state.committed_position_count()

        # Fold the whole batch into coin stats before judging any
        # entry: the shim has already applied every event to
        # state.curves, so filters must see the same end-of-batch
        # picture the reserves show, not a mid-batch snapshot.
        traded = []
        for event in batch["events"]:
            mint = event["mint"]
            kind = event["event"]
            if kind == "CreateEvent":
                self.coins[mint] = Coin(event["slot"])
                continue
            if kind == "CompleteEvent":
                # Curve graduated: no more orders on it, and its
                # stats will never be judged again. Drop them so a
                # long window does not accumulate dead coins.
                self.coins.pop(mint, None)
                continue
            if kind != "TradeEvent":
                continue
            coin = self.coins.get(mint)
            if coin is None:
                coin = self.coins[mint] = Coin(event["slot"])
            coin.trades += 1
            amount = int(event.get("sol_amount") or event.get("quote_amount") or 0)
            if event.get("is_buy"):
                coin.buyers.add(event.get("user"))
                coin.buy_volume += amount
            else:
                coin.sell_volume += amount
            if mint not in traded:
                traded.append(mint)

        for mint in traded:
            coin = self.coins.get(mint)
            if coin is None:
                continue
            if (
                mint in self.entered
                or mint in state.positions
                or slots <= 0
                or len(orders) >= caps["max_orders_per_batch"]
            ):
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            real = curve.real_quote_reserves
            if not (RESERVE_LO_LAMPORTS <= real <= int(reserve_cap * LAMPORTS)):
                continue
            if batch["slot"] - coin.created_slot > max_age:
                continue
            if coin.trades > max_trades or not (2 <= len(coin.buyers) <= max_buyers):
                continue
            if coin.sell_volume > 0:
                continue
            amount_buy = min(state.max_buy_lamports(mint), STAKE_LAMPORTS)
            if amount_buy < MIN_BUY_LAMPORTS or free < amount_buy + tx:
                continue
            orders.append(
                {
                    "side": "buy",
                    "mint": mint,
                    "quote_lamports": amount_buy,
                    "max_slippage_bps": BUY_SLIPPAGE_BPS,
                }
            )
            self.entered.add(mint)
            free -= amount_buy + tx
            slots -= 1
        return orders


bot = Bot()

if __name__ == "__main__":
    makefun_bot.run(bot.on_batch)
