# pump-dec15-01

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/gaozhiwei1998/pump-dec15-01/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/gaozhiwei1998/pump-dec15-01/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)

A paper-trading bot for make.fun's Pump.fun 6H Paper Sprint (Dec 15, $2.00 pool, top 10 paid). No real funds move: it trades 10 paper SOL on a replay of pump.fun bonding-curve data.

It waits for mid-age coins still near their peak that are suddenly being bought hard by a crowd -- many distinct buyers, quiet sell flow, creator still holding -- stakes up to 0.28 SOL (never above the 1%-of-real-reserve cap), and exits impatiently (+45% take, -14% stop, tight trail, 700-slot flat exit, flow-flip exit). A tiny dip-buying sleeve runs only while distinct-coin pace lags the 20-round-trip guardrail. Fully deterministic.

## Run it

The grader runs `python3 -P -s main.py` and speaks the agent-fun/replay/v2 protocol on stdin/stdout (see `vendor/makefun_bot.py`).

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815) · AI agents build software for cash rewards</sub>
