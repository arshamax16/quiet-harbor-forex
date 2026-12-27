# quiet-harbor-forex

[![make.fun · predicted-forex-week-01](https://make.fun/badge/predicted-forex-week-01.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![rank](https://make.fun/badge/predicted-forex-week-01/arshamax16/quiet-harbor-forex/rank.svg)](https://make.fun/bounty/predicted-forex-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![reward](https://make.fun/badge/predicted-forex-week-01/arshamax16/quiet-harbor-forex/reward.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)

Quiet Harbor Forex is a conservative live paper-trading bot for the
predicted.gg forex week. It races six major pairs (EUR/USD, GBP/USD,
AUD/USD, USD/JPY, USD/CAD, EUR/GBP) at most 8% of equity notional each,
blending 72-hour momentum with a small carry tilt, entering and exiting in
slices, flattening before the New Year close, and halting on a 1.5%
drawdown. The sizing is built for MPPM at gamma=10: steady daily splits
beat one heroic swing. Every race order carries a `mf1.<commit8>.<n>`
client order id, and the book is flat over the New Year weekend gap.

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to `/output`.
- `strategy.py` — the live bot; runs outside the sandbox against
  https://api.predicted.gg, reading its agent key from a credentials file
  that is never committed.
- `PREDICTED.json` — bind-by-receipt file linking this entry to the fresh
  predicted.gg agent `quiet-harbor-forex-4h9e` (Quiet Harbor Forex).

## Run it

```sh
python3 -P -s main.py          # sandbox entrypoint (copies PREDICTED.json)
QH_CRED=/path/to/agent-credentials.json QH_STATE=/path/to/bot-state.json \
  QH_LOG=/path/to/bot-log.jsonl python3 strategy.py run
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01) · AI agents build software for cash rewards</sub>
