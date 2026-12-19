# BTC history study

Fake-money replay of the bot's own signals on BTC/USD history. Entry = next bar's open, fee 0.045% + slippage 0.03% per side,
stop first if stop and target are touched in the same bar, no leverage. **History, not a promise.**

Stops: `channel` = beyond the channel line (target = channel middle), `rr1` = 1:1, `pct1..pct5` = +1%..+5% target with a fixed 0.5% stop.

## Data coverage
- 5m: 2015-01-01 -> 2026-12-19, 1258721 candles, 100.0% of bars replayed
- 15m: 2015-01-01 -> 2026-12-19, 419574 candles, 100.0% of bars replayed
- 30m: 2015-01-01 -> 2026-12-19, 209787 candles, 100.0% of bars replayed
- 1h: 2011-08-18 -> 2026-12-19, 134450 candles, 100.0% of bars replayed
- 2h: 2011-08-18 -> 2026-12-19, 67225 candles, 100.0% of bars replayed
- 4h: 2011-08-18 -> 2026-12-19, 33613 candles, 100.0% of bars replayed
- 1d: 2011-08-18 -> 2026-12-19, 5603 candles, 100.0% of bars replayed

## 5m

**Plain near-line setups (no candle needed) - the yardstick**
- all trades (ANY): channel: n=6535 win 21% avg -0.155% PF 0.56 | pct2: n=6628 win 22% avg -0.154% PF 0.69 | pct5: n=6628 win 18% avg -0.107% PF 0.79

**Candle pattern at a channel line - the normal alert**
- all trades (ANY): channel: n=24507 win 20% avg -0.143% PF 0.59 | pct2: n=24974 win 22% avg -0.154% PF 0.69 | pct5: n=24974 win 18% avg -0.102% PF 0.81
- all trades (counter/range): channel: n=16929 win 21% avg -0.149% PF 0.52 | pct2: n=17320 win 23% avg -0.156% PF 0.68 | pct5: n=17320 win 20% avg -0.116% PF 0.77
- all trades (with-trend): channel: n=7578 win 19% avg -0.130% PF 0.70 | pct2: n=7654 win 21% avg -0.150% PF 0.71 | pct5: n=7654 win 15% avg -0.070% PF 0.87

Per pattern / side (target = channel middle), best first - needs n>=60:
- Three White Soldiers LONG: n=299 win 19% avg -0.108% PF 0.73 | last 3y: n=94 win 26% avg +0.006% PF 1.02
- Gravestone Doji SHORT: n=695 win 20% avg -0.111% PF 0.61 | last 3y: n=128 win 17% avg -0.152% PF 0.39
- Bearish Engulfing SHORT: n=2002 win 21% avg -0.117% PF 0.63 | last 3y: n=490 win 22% avg -0.095% PF 0.64
- Bearish Harami SHORT: n=2000 win 22% avg -0.123% PF 0.61 | last 3y: n=542 win 20% avg -0.130% PF 0.52
- Shooting Star SHORT: n=1836 win 20% avg -0.127% PF 0.59 | last 3y: n=409 win 20% avg -0.137% PF 0.49
- Tweezer Top SHORT: n=3894 win 22% avg -0.127% PF 0.60 | last 3y: n=915 win 19% avg -0.121% PF 0.54
- Hanging Man SHORT: n=2847 win 26% avg -0.130% PF 0.58 | last 3y: n=527 win 20% avg -0.121% PF 0.53
- Bullish Engulfing LONG: n=2260 win 19% avg -0.135% PF 0.65 | last 3y: n=654 win 21% avg -0.101% PF 0.65
- Bearish Harami Cross SHORT: n=744 win 24% avg -0.139% PF 0.53 | last 3y: n=107 win 25% avg -0.094% PF 0.62
- Dragonfly Doji LONG: n=913 win 20% avg -0.141% PF 0.60 | last 3y: n=125 win 22% avg -0.072% PF 0.74
- Dark Cloud Cover SHORT: n=761 win 20% avg -0.141% PF 0.57 | last 3y: n=206 win 23% avg -0.105% PF 0.56
- Hammer LONG: n=2270 win 19% avg -0.142% PF 0.62 | last 3y: n=514 win 21% avg -0.122% PF 0.59
- Evening Star SHORT: n=912 win 20% avg -0.142% PF 0.56 | last 3y: n=205 win 20% avg -0.136% PF 0.50
- Bullish Harami LONG: n=2017 win 19% avg -0.153% PF 0.60 | last 3y: n=543 win 20% avg -0.103% PF 0.64

## 15m

**Plain near-line setups (no candle needed) - the yardstick**
- all trades (ANY): channel: n=3362 win 22% avg -0.151% PF 0.71 | pct2: n=3377 win 23% avg -0.135% PF 0.72 | pct5: n=3377 win 18% avg -0.112% PF 0.78

**Candle pattern at a channel line - the normal alert**
- all trades (ANY): channel: n=9815 win 20% avg -0.167% PF 0.67 | pct2: n=9891 win 23% avg -0.151% PF 0.69 | pct5: n=9891 win 18% avg -0.117% PF 0.77
- all trades (counter/range): channel: n=5175 win 22% avg -0.166% PF 0.62 | pct2: n=5226 win 24% avg -0.136% PF 0.72 | pct5: n=5226 win 21% avg -0.099% PF 0.80
- all trades (with-trend): channel: n=4640 win 19% avg -0.168% PF 0.71 | pct2: n=4665 win 21% avg -0.167% PF 0.67 | pct5: n=4665 win 15% avg -0.137% PF 0.75

Per pattern / side (target = channel middle), best first - needs n>=60:
- Gravestone Doji SHORT: n=212 win 22% avg -0.033% PF 0.91 | last 3y: n=26 win 19% avg -0.215% PF 0.46
- Piercing Line LONG: n=292 win 20% avg -0.122% PF 0.76 | last 3y: n=83 win 25% avg +0.044% PF 1.12
- Bullish Engulfing LONG: n=970 win 20% avg -0.129% PF 0.76 | last 3y: n=285 win 19% avg -0.163% PF 0.62
- Tweezer Bottom LONG: n=1395 win 22% avg -0.131% PF 0.77 | last 3y: n=359 win 18% avg -0.205% PF 0.53
- Dragonfly Doji LONG: n=233 win 19% avg -0.131% PF 0.70 | last 3y: n=31 win 6% avg -0.391% PF 0.12
- Tweezer Top SHORT: n=1750 win 22% avg -0.132% PF 0.71 | last 3y: n=367 win 19% avg -0.165% PF 0.59
- Three Black Crows SHORT: n=84 win 20% avg -0.152% PF 0.71 | last 3y: n=15 win 7% avg -0.340% PF 0.18
- Bearish Engulfing SHORT: n=995 win 20% avg -0.162% PF 0.65 | last 3y: n=239 win 17% avg -0.167% PF 0.58
- Hanging Man SHORT: n=1203 win 24% avg -0.166% PF 0.63 | last 3y: n=187 win 22% avg -0.062% PF 0.83
- Morning Star LONG: n=325 win 19% avg -0.173% PF 0.69 | last 3y: n=79 win 25% avg -0.029% PF 0.93
- Inverted Hammer LONG: n=715 win 21% avg -0.174% PF 0.68 | last 3y: n=161 win 21% avg -0.169% PF 0.57
- Hammer LONG: n=892 win 19% avg -0.178% PF 0.68 | last 3y: n=197 win 16% avg -0.237% PF 0.49
- Bearish Harami SHORT: n=837 win 20% avg -0.183% PF 0.61 | last 3y: n=206 win 20% avg -0.132% PF 0.64
- Bearish Harami Cross SHORT: n=296 win 25% avg -0.185% PF 0.57 | last 3y: n=37 win 22% avg -0.093% PF 0.75

## 30m

**Plain near-line setups (no candle needed) - the yardstick**
- all trades (ANY): channel: n=1950 win 24% avg -0.165% PF 0.74 | pct2: n=1955 win 22% avg -0.182% PF 0.64 | pct5: n=1955 win 18% avg -0.168% PF 0.68

**Candle pattern at a channel line - the normal alert**
- all trades (ANY): channel: n=5105 win 24% avg -0.127% PF 0.80 | pct2: n=5127 win 22% avg -0.167% PF 0.66 | pct5: n=5127 win 18% avg -0.129% PF 0.75
- all trades (with-trend): channel: n=2894 win 23% avg -0.119% PF 0.82 | pct2: n=2902 win 22% avg -0.145% PF 0.71 | pct5: n=2902 win 19% avg -0.083% PF 0.84
- all trades (counter/range): channel: n=2211 win 25% avg -0.137% PF 0.76 | pct2: n=2225 win 22% avg -0.195% PF 0.61 | pct5: n=2225 win 18% avg -0.190% PF 0.64

Per pattern / side (target = channel middle), best first - needs n>=60:
- Bearish Harami Cross SHORT: n=151 win 30% avg +0.098% PF 1.19 | last 3y: n=23 win 17% avg -0.313% PF 0.46
- Gravestone Doji SHORT: n=62 win 29% avg +0.072% PF 1.17 | last 3y: n=12 win 25% avg -0.074% PF 0.82
- Morning Star LONG: n=172 win 30% avg -0.012% PF 0.98 | last 3y: n=42 win 29% avg -0.025% PF 0.95
- Bearish Engulfing SHORT: n=523 win 24% avg -0.026% PF 0.95 | last 3y: n=107 win 22% avg -0.280% PF 0.47
- Shooting Star SHORT: n=370 win 27% avg -0.034% PF 0.94 | last 3y: n=73 win 25% avg -0.179% PF 0.62
- Bullish Harami LONG: n=387 win 25% avg -0.061% PF 0.90 | last 3y: n=101 win 27% avg -0.058% PF 0.88
- Hanging Man SHORT: n=594 win 26% avg -0.073% PF 0.87 | last 3y: n=85 win 26% avg -0.179% PF 0.66
- Bullish Harami Cross LONG: n=115 win 27% avg -0.077% PF 0.88 | last 3y: n=23 win 22% avg -0.339% PF 0.46
- Evening Star SHORT: n=213 win 25% avg -0.097% PF 0.85 | last 3y: n=31 win 26% avg -0.256% PF 0.54
- Bullish Engulfing LONG: n=518 win 24% avg -0.132% PF 0.80 | last 3y: n=130 win 25% avg -0.054% PF 0.89
- Tweezer Top SHORT: n=941 win 23% avg -0.138% PF 0.78 | last 3y: n=179 win 17% avg -0.330% PF 0.39
- Tweezer Bottom LONG: n=784 win 24% avg -0.154% PF 0.76 | last 3y: n=190 win 29% avg -0.013% PF 0.97
- Inverted Hammer LONG: n=340 win 26% avg -0.179% PF 0.73 | last 3y: n=91 win 25% avg -0.117% PF 0.77
- Dark Cloud Cover SHORT: n=207 win 18% avg -0.191% PF 0.70 | last 3y: n=47 win 19% avg -0.319% PF 0.38

## 1h

**Plain near-line setups (no candle needed) - the yardstick**
- all trades (ANY): channel: n=1560 win 25% avg -0.076% PF 0.91 | pct2: n=1569 win 21% avg -0.166% PF 0.68 | pct5: n=1569 win 15% avg -0.095% PF 0.83

**Candle pattern at a channel line - the normal alert**
- all trades (ANY): channel: n=2897 win 25% avg -0.109% PF 0.88 | pct2: n=2911 win 21% avg -0.145% PF 0.72 | pct5: n=2911 win 15% avg -0.095% PF 0.83
- all trades (counter/range): channel: n=1176 win 23% avg -0.285% PF 0.68 | pct2: n=1180 win 20% avg -0.177% PF 0.66 | pct5: n=1180 win 14% avg -0.201% PF 0.64
- all trades (with-trend): channel: n=1721 win 26% avg +0.011% PF 1.01 | pct2: n=1731 win 22% avg -0.123% PF 0.76 | pct5: n=1731 win 16% avg -0.022% PF 0.96

**Reversal chart patterns**
- all trades (ANY): channel: n=805 win 33% avg -0.011% PF 0.98 | pct2: n=805 win 28% avg +0.001% PF 1.00 | pct5: n=805 win 22% avg +0.141% PF 1.28

Per pattern / side (target = channel middle), best first - needs n>=60:
- Inverse Head and Shoulders (forming) LONG: n=145 win 37% avg +0.290% PF 1.43 | last 3y: n=34 win 44% avg +0.499% PF 1.96
- Bullish Engulfing LONG: n=290 win 27% avg +0.253% PF 1.24 | last 3y: n=72 win 28% avg -0.248% PF 0.65
- Triple Top (forming) SHORT: n=85 win 39% avg +0.145% PF 1.22 | last 3y: n=13 win 8% avg -0.450% PF 0.50
- Morning Star LONG: n=91 win 23% avg +0.125% PF 1.12 | last 3y: n=25 win 16% avg -0.333% PF 0.48
- Evening Star SHORT: n=106 win 32% avg +0.035% PF 1.05 | last 3y: n=14 win 43% avg +0.335% PF 1.70
- Tweezer Bottom LONG: n=417 win 25% avg +0.011% PF 1.01 | last 3y: n=91 win 23% avg -0.152% PF 0.79
- Bearish Harami Cross SHORT: n=70 win 23% avg +0.009% PF 1.01 | last 3y: n=9 win 11% avg -0.575% PF 0.22
- Hammer LONG: n=312 win 24% avg -0.020% PF 0.98 | last 3y: n=67 win 16% avg -0.407% PF 0.43
- Dark Cloud Cover SHORT: n=87 win 29% avg -0.041% PF 0.94 | last 3y: n=14 win 29% avg +0.001% PF 1.00
- Bearish Harami SHORT: n=231 win 27% avg -0.060% PF 0.93 | last 3y: n=40 win 25% avg -0.199% PF 0.74
- Inverted Hammer LONG: n=193 win 26% avg -0.081% PF 0.91 | last 3y: n=48 win 21% avg -0.265% PF 0.59
- Double Bottom (forming) LONG: n=106 win 31% avg -0.114% PF 0.86 | last 3y: n=41 win 20% avg -0.570% PF 0.35
- Double Top (forming) SHORT: n=126 win 28% avg -0.122% PF 0.84 | last 3y: n=21 win 19% avg -0.425% PF 0.44
- Shooting Star SHORT: n=222 win 24% avg -0.131% PF 0.84 | last 3y: n=39 win 18% avg -0.269% PF 0.60

## 2h

**Plain near-line setups (no candle needed) - the yardstick**
- all trades (ANY): channel: n=925 win 27% avg -0.110% PF 0.91 | pct2: n=930 win 21% avg -0.133% PF 0.74 | pct5: n=930 win 13% avg -0.123% PF 0.78

**Candle pattern at a channel line - the normal alert**
- all trades (ANY): channel: n=1487 win 26% avg +0.041% PF 1.03 | pct2: n=1495 win 20% avg -0.173% PF 0.67 | pct5: n=1495 win 12% avg -0.179% PF 0.69
- all trades (counter/range): channel: n=512 win 19% avg -0.609% PF 0.53 | pct2: n=518 win 14% avg -0.294% PF 0.47 | pct5: n=518 win 7% avg -0.365% PF 0.39
- all trades (with-trend): channel: n=975 win 30% avg +0.382% PF 1.34 | pct2: n=977 win 22% avg -0.109% PF 0.78 | pct5: n=977 win 14% avg -0.081% PF 0.86

**Reversal chart patterns**
- all trades (ANY): channel: n=364 win 30% avg -0.153% PF 0.83 | pct2: n=364 win 20% avg -0.181% PF 0.65 | pct5: n=364 win 13% avg -0.164% PF 0.71

Per pattern / side (target = channel middle), best first - needs n>=60:
- Inverted Hammer LONG: n=100 win 29% avg +1.232% PF 2.01 | last 3y: n=24 win 21% avg -0.368% PF 0.65
- Bullish Harami LONG: n=128 win 27% avg +1.123% PF 2.00 | last 3y: n=32 win 22% avg +0.173% PF 1.21
- Bullish Engulfing LONG: n=151 win 30% avg +0.690% PF 1.58 | last 3y: n=37 win 22% avg -0.116% PF 0.86
- Tweezer Bottom LONG: n=213 win 32% avg +0.458% PF 1.36 | last 3y: n=56 win 23% avg -0.191% PF 0.80
- Hammer LONG: n=144 win 31% avg +0.379% PF 1.31 | last 3y: n=42 win 24% avg -0.321% PF 0.63
- Double Top (forming) SHORT: n=69 win 30% avg +0.103% PF 1.12 | last 3y: n=14 win 21% avg -0.362% PF 0.63
- Head and Shoulders (forming) SHORT: n=130 win 34% avg -0.203% PF 0.74 | last 3y: n=29 win 10% avg -0.367% PF 0.59
- Bearish Engulfing SHORT: n=173 win 27% avg -0.267% PF 0.74 | last 3y: n=39 win 26% avg -0.107% PF 0.86
- Hanging Man SHORT: n=180 win 27% avg -0.361% PF 0.67 | last 3y: n=22 win 14% avg -0.419% PF 0.47
- Tweezer Top SHORT: n=304 win 23% avg -0.423% PF 0.64 | last 3y: n=49 win 20% avg -0.292% PF 0.64
- Bearish Harami SHORT: n=120 win 20% avg -0.434% PF 0.62 | last 3y: n=25 win 4% avg -0.719% PF 0.17
- Inverse Head and Shoulders (forming) LONG: n=83 win 19% avg -0.483% PF 0.56 | last 3y: n=32 win 22% avg -0.386% PF 0.54
- Shooting Star SHORT: n=94 win 22% avg -0.487% PF 0.59 | last 3y: n=25 win 16% avg -0.557% PF 0.42

## 4h

**Plain near-line setups (no candle needed) - the yardstick**
- all trades (ANY): channel: n=471 win 23% avg -0.563% PF 0.65 | pct2: n=473 win 14% avg -0.295% PF 0.47 | pct5: n=473 win 7% avg -0.320% PF 0.47

**Candle pattern at a channel line - the normal alert**
- all trades (ANY): channel: n=667 win 22% avg -0.684% PF 0.60 | pct2: n=668 win 15% avg -0.278% PF 0.50 | pct5: n=668 win 8% avg -0.301% PF 0.50
- all trades (with-trend): channel: n=420 win 26% avg -0.330% PF 0.79 | pct2: n=420 win 15% avg -0.278% PF 0.49 | pct5: n=420 win 9% avg -0.240% PF 0.59
- all trades (counter/range): channel: n=247 win 16% avg -1.287% PF 0.31 | pct2: n=248 win 15% avg -0.277% PF 0.50 | pct5: n=248 win 5% avg -0.405% PF 0.34

**Reversal chart patterns**
- all trades (ANY): channel: n=99 win 26% avg -0.557% PF 0.48 | pct2: n=99 win 14% avg -0.327% PF 0.41 | pct5: n=99 win 9% avg -0.315% PF 0.47

Per pattern / side (target = channel middle), best first - needs n>=60:
- Hammer LONG: n=69 win 22% avg -0.541% PF 0.70 | last 3y: n=16 win 0% avg -1.679% PF 0.00
- Hanging Man SHORT: n=85 win 22% avg -0.759% PF 0.50 | last 3y: n=12 win 33% avg -0.402% PF 0.65
- Tweezer Bottom LONG: n=91 win 23% avg -0.809% PF 0.58 | last 3y: n=23 win 22% avg -0.411% PF 0.70
- Bullish Engulfing LONG: n=70 win 20% avg -0.830% PF 0.56 | last 3y: n=18 win 22% avg +0.049% PF 1.04
- Tweezer Top SHORT: n=127 win 17% avg -0.962% PF 0.41 | last 3y: n=23 win 26% avg -0.059% PF 0.94
- Bearish Engulfing SHORT: n=90 win 9% avg -1.499% PF 0.15 | last 3y: n=17 win 12% avg -1.124% PF 0.13

## 1d

**Plain near-line setups (no candle needed) - the yardstick**
- all trades (ANY): channel: n=133 win 32% avg -0.045% PF 0.99 | pct2: n=133 win 12% avg -0.349% PF 0.39 | pct5: n=133 win 7% avg -0.278% PF 0.54

**Candle pattern at a channel line - the normal alert**
- all trades (ANY): channel: n=98 win 36% avg +0.321% PF 1.08 | pct2: n=98 win 11% avg -0.369% PF 0.36 | pct5: n=98 win 7% avg -0.257% PF 0.57
- all trades (counter/range): channel: n=45 win 22% avg -2.006% PF 0.57 | pct2: n=45 win 9% avg -0.428% PF 0.28 | pct5: n=45 win 4% avg -0.406% PF 0.35
- all trades (with-trend): channel: n=53 win 47% avg +2.296% PF 1.74 | pct2: n=53 win 13% avg -0.320% PF 0.43 | pct5: n=53 win 9% avg -0.131% PF 0.78

## Anything that held up everywhere?
(positive average in the whole history, the last 3 years and both halves, with enough trades)

- Nothing. No pattern/timeframe/target combination was profitable in every period after costs.

1750 timeframe/pattern/target combinations were tested, so a few look good by luck alone even with the t-stat filter - treat the list above as candidates, not proof.