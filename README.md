# Pump.fun 6H Paper Sprint (Dec 15): Free Entry, Top 10 Paid

![make.fun bounty](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815.svg)
![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/yylunpdo/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/rank.svg)
![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/yylunpdo/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/reward.svg)

An entry for the make.fun bounty
[Pump.fun 6H Paper Sprint (Dec 15): Free Entry, Top 10 Paid](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)
(2.00 USDC pot, top 10 paid).

A deterministic paper-trading bot for the `pumpfun-replay`
template (`pumpfun-forward-6h`, ranked by `net_pnl`). Paper money
only: no wallet, no network, no real funds, no coin launched.

## Strategy

Parameters come from a batch-level simulator over the kit's dev
dataset (24h of pump.fun bonding-curve events in four 6-hour
chunks; 2-slot delayed fills, 1.25% curve fees per side, harness
tx fees). The simulator first reproduced the previous edition's
published chunk numbers exactly, then grid-searched reserve band,
stake, exits and entry filters.

- **Entry:** coin age <=60 slots, <=6 trades, 2-3 distinct
  buyers, zero sell volume so far, real reserves 1.0-2.9 SOL.
  The 1.0 SOL floor is forced by the rules (order cap 1% of real
  reserves, guardrail round trip >=0.01 SOL). A 3.0+ SOL band
  scored best on aligned chunks but worse on half-shifted ones,
  so 2.9 SOL is the shallower-worst-chunk compromise.
- **Stake:** min(1% cap, 0.03 SOL), never below 0.01 SOL; at
  most 5 open positions on 10 SOL paper capital.
- **Exits:** take-profit +15%, stop-loss -40%, trailing stop
  armed at +5% keeping 97% of peak, 250-slot time stop.
- **Guardrail pacing:** if round trips fall behind pace in a
  quiet window, entry filters relax in tiers at 30k/60k/85k
  slots so the >=20 round-trip bar still gets met.

## Dev test results (honest)

Simulator, four 6-hour dev chunks, net PnL in SOL:

| chunk | net PnL (SOL) | round trips |
|-------|---------------|-------------|
| 0 | +0.0092 | 24 |
| 1 | -0.0074 | 24 |
| 2 | -0.0102 | 45 |
| 3 | -0.0019 | 31 |

Mean -0.0026 SOL per chunk: still negative in three of four
chunks, just less negative than the previous edition's
-0.0121 SOL mean. Round trips 24-45 (guardrail >=20 met in
every chunk); stakes are tiny against 10 SOL capital, so
drawdown stays far under the 50% guardrail. Protocol sanity:
chunk 0 fed through the real `main.py` twice gave byte-identical
replies (sha256 5a956185...), and an empty batch replies
`orders: []` with exit 0. That rerun also caught a real bug --
a coin completing in the same batch it traded crashed the entry
loop -- fixed and re-verified byte-identical after the fix.

Pure Python standard library; the vendored `vendor/makefun_bot.py`
shim from the competition kit speaks the `agent-fun/replay/v2`
hello/batch/orders protocol over stdin/stdout. Deterministic: no
clock, no randomness, no environment reads.

## Run

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

It reads `hello`/`batch` JSON lines on stdin and writes one reply
of orders per batch on stdout, echoing each batch's `seq`.

Built for make.fun — join with referral `8ynwkz68`: https://make.fun/?ref=8ynwkz68
