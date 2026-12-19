# Trendline channel scanner

Scans symbols/timeframes, fits a price channel to swing highs/lows and reports
where price is: BREAKOUT_UP, BREAKDOWN, NEAR_UPPER, NEAR_LOWER or INSIDE.
Works for descending, ascending and flat channels (your BTC 15m chart = DESCENDING + BREAKOUT_UP).

## Run
    pip install -r requirements.txt
    python scanner.py                                 # symbols/timeframes from config.json
    python scanner.py --only-signals --plot           # just breakouts, save PNGs in ./charts
    python scanner.py --watch 300 --only-signals      # re-scan every 5 minutes
    python scanner.py --csv my_data.csv               # offline (columns: open,high,low,close[,volume,ts])

## Telegram alerts (optional)
    export TELEGRAM_BOT_TOKEN=...   # from @BotFather
    export TELEGRAM_CHAT_ID=...
Each new signal is sent once (chart image attached if --plot).

## How it works
1. Drops the still-forming candle; uses the last `lookback` closed candles.
2. Finds swing highs (`pivot_order` bars each side).
3. Tries every pair of swing highs as a resistance line; keeps the one with the most
   touches, fewest pokes above it, and longest span. The newest `ignore_last` bars are
   excluded so a fresh breakout can't bend the line.
4. Lower line = parallel to the upper line, shifted to the lowest swing low.
5. Compares the latest close with both lines (buffer = `breakout_buffer_atr` x ATR).

## Tuning (config.json)
- `tolerance_atr`: how close a wick must be to "touch" the line (bigger = more channels found, noisier)
- `min_touches`, `min_quality`: stricter = fewer, cleaner channels
- `volume_confirm` + `volume_mult`: only alert if breakout volume >= N x 20-bar average
- `ignore_last`, `max_signal_age_bars`: how old a breakout may be and still alert

## Variational (Omni) link
    python scanner.py --variational --only-signals     # add listing / funding / spread / OI skew
    python scanner.py --var-only --only-signals        # scan only coins listed on Variational
    python scanner.py --var-top 30 --only-signals      # also scan the 30 most active Variational perps Bybit lists

What it uses: Variational's public read-only endpoint `GET /metadata/v2/stats` (one call per scan,
the documented limit is 10 requests / 10 s per IP). It gives mark price, funding, open interest, volume
and bid/ask quotes per market - **no candles**, so trendlines still come from Bybit data.
What it can NOT do: place orders. At the time of writing Variational's docs say the trading API is
"still in development" and not available to users, and the read endpoint is to be deprecated in favour of it.
If they open the API, an execution module can be added; until then alerts tell you to trade manually in the Omni app.
Response format was taken from the docs/sample response and tested with a mock payload, not live - if a
field name has changed, edit `parse_listings` in `variational.py`.

## Limits (be aware)
- This describes chart geometry only. It is a shortlist tool, not a buy/sell signal.
- On pure random-walk data about 1 in 9 series still produces a "fresh breakout" (tested on
  400 random series), so confirm on a higher timeframe / volume before acting.
- Not financial advice. Test on paper before connecting any order execution.
