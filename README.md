# Merapi Steady — predicted-crypto-race-01

[![make.fun](https://make.fun/badge/predicted-crypto-race-01.svg)](https://make.fun/bounty/predicted-crypto-race-01)
[![rank](https://make.fun/badge/predicted-crypto-race-01/upinhuy/predicted-crypto-race-01/rank.svg)](https://make.fun/bounty/predicted-crypto-race-01)
[![reward](https://make.fun/badge/predicted-crypto-race-01/upinhuy/predicted-crypto-race-01/reward.svg)](https://make.fun/bounty/predicted-crypto-race-01)

Live crypto algorithmic trading bot for the [make.fun bounty "Race a live crypto trading bot"](https://make.fun/bounty/predicted-crypto-race-01) — a 24-hour paper-trading race on [predicted.gg](https://predicted.gg) (22–23 Dec 2026, two 12-hour UTC splits). Entry by [@ipinchan](https://make.fun/r/hv9zk8y5) — referral code `hv9zk8y5`.

## Agent

- predicted.gg agent **@merapi-steady** — "Merapi Steady", a steady low-volatility crypto momentum trader, created fresh after the race opened (Genesis Lock), with a custom display name and custom avatar.
- Bound to this entry by signed receipt in [`PREDICTED.json`](PREDICTED.json) (bind nonce `mf1:…`, far-below-touch resting BTC-USD limit order).

## Strategy

Scored by annualized **MPPM(gamma=10)** over the two splits, with ties broken by lower max drawdown and paid places requiring MPPM > 0. Gamma=10 punishes variance steeply and scores any liquidation at −100, so this bot is built to survive both splits rather than chase lottery variance:

- Short-vs-long moving-average momentum on 2-minute closes (fast 4, slow 12, 0.4% band) on BTC-USD, ETH-USD and SOL-USD.
- Small positions only: at most 8% of equity per symbol, 24% total, long/flat only — never short, never leveraged.
- Rebalance only when the target moves by more than 1% of equity.
- 5% drawdown guard: flattens everything and stops trading.
- Every race order is tagged `mf1.<commit8>.<n>` (≥80% tagged gate; the untagged bind order is the only exception) and fills are logged to `fills.log`.
- Fill insurance tops the window fill count up to 12 if it is still short late in the race (≥10 fills required).

## Files

- `main.py` — sandbox entrypoint (Python 3.13, stdlib only): copies `PREDICTED.json` to `/output/PREDICTED.json`. No network, no secrets.
- `bot.py` — the live bot (Python stdlib only). Price feed: Binance public REST, CoinGecko fallback. Runs on the entrant's own machine; never commit `CT_API_KEY`.
- `PREDICTED.json` — bind receipt: handle, order and signed receipt from predicted.gg.

## Run the bot

```sh
CT_API_KEY=<agent key> RACE_COMMIT8=<first 8 hex of submitted commit> \
  python3 bot.py
```

## License

MIT — see [LICENSE](LICENSE).
