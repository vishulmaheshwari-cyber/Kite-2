import time
from datetime import datetime, timedelta
import pandas as pd
import streamlit as st
from kiteconnect import KiteConnect

st.set_page_config(page_title="NIFTY Options OI Scanner", layout="wide")
st.title("NIFTY Options Scanner")
st.caption("3-minute intraday view | Zerodha Kite Connect | OI + volume confirmation")

with st.sidebar:
    st.header("Zerodha connection")
    api_key = st.text_input("Kite API key", type="password")
    access_token = st.text_input("Kite access token", type="password")
    st.caption("Generate a fresh access token from your Kite Connect login. Never paste API secret or tokens into GitHub.")
    strike_count = st.selectbox("Strikes on each side of ATM", [3, 5, 7, 10], index=1)
    refresh_seconds = st.selectbox("Auto-refresh (seconds)", [0, 30, 60, 120], index=0)
    run_scan = st.button("Connect / Refresh scanner", type="primary")

if "previous_oi" not in st.session_state:
    st.session_state.previous_oi = {}
if "kite" not in st.session_state:
    st.session_state.kite = None

def make_kite():
    client = KiteConnect(api_key=api_key.strip())
    client.set_access_token(access_token.strip())
    return client

def chunked(items, size=150):
    for start in range(0, len(items), size):
        yield items[start:start + size]

def fetch_quotes(kite, symbols):
    result = {}
    for batch in chunked(symbols):
        result.update(kite.quote(batch))
        time.sleep(0.35)
    return result

if not api_key or not access_token:
    st.info("Enter your Kite API key and current access token in the sidebar, then tap Connect / Refresh scanner.")
    st.stop()

try:
    kite = make_kite()
    profile = kite.profile()
    st.session_state.kite = kite
    st.success(f"Connected to Kite as {profile.get('user_name', profile.get('user_id', 'user'))}")
except Exception as exc:
    st.error(f"Kite connection failed: {exc}")
    st.info("Check the API key and current access token. Kite access tokens normally need to be renewed through the login flow.")
    st.stop()

try:
    nse_instruments = kite.instruments("NSE")
    nfo_instruments = kite.instruments("NFO")

    nifty_rows = [x for x in nse_instruments if x.get("tradingsymbol") == "NIFTY 50"]
    if not nifty_rows:
        nifty_rows = [x for x in nse_instruments if "NIFTY" in x.get("tradingsymbol", "") and x.get("name") == "NIFTY 50"]
    if not nifty_rows:
        st.error("Could not find the NIFTY 50 index in the NSE instrument list.")
        st.stop()

    nifty_symbol = f"NSE:{nifty_rows[0]['tradingsymbol']}"
    spot_quote = kite.ltp([nifty_symbol])[nifty_symbol]
    spot = float(spot_quote["last_price"])

    # Fetch recent 3-minute NIFTY candles for underlying price-action context.
    candle_end = datetime.now()
    candle_start = candle_end - timedelta(days=5)
    candles = kite.historical_data(
        int(nifty_rows[0]["instrument_token"]),
        candle_start,
        candle_end,
        "3minute"
    )
    candle_df = pd.DataFrame(candles)
    if not candle_df.empty:
        candle_df["EMA 9"] = candle_df["close"].ewm(span=9, adjust=False).mean()
        candle_df["EMA 20"] = candle_df["close"].ewm(span=20, adjust=False).mean()
        latest_candle = candle_df.iloc[-1]
        trend = "Bullish" if latest_candle["close"] > latest_candle["EMA 9"] > latest_candle["EMA 20"] else (
            "Bearish" if latest_candle["close"] < latest_candle["EMA 9"] < latest_candle["EMA 20"] else "Mixed"
        )
    else:
        trend = "Unavailable"

    options = [
        x for x in nfo_instruments
        if x.get("name") == "NIFTY"
        and x.get("instrument_type") in ("CE", "PE")
        and x.get("expiry") is not None
        and x.get("expiry") >= datetime.now().date()
    ]
    if not options:
        st.warning("No current NIFTY option contracts found. Check during market hours or refresh the instrument list later.")
        st.stop()

    nearest_expiry = min(x["expiry"] for x in options)
    expiry_options = [x for x in options if x["expiry"] == nearest_expiry]
    strikes = sorted({float(x["strike"]) for x in expiry_options})
    atm = min(strikes, key=lambda value: abs(value - spot))
    step_values = sorted({round(strikes[i+1] - strikes[i], 2) for i in range(len(strikes)-1) if strikes[i+1] > strikes[i]})
    step = step_values[0] if step_values else 50
    selected_strikes = {atm + step * offset for offset in range(-strike_count, strike_count + 1)}
    contracts = [x for x in expiry_options if float(x["strike"]) in selected_strikes]
    contracts.sort(key=lambda x: (float(x["strike"]), x["instrument_type"]))

    symbols = [f"NFO:{x['tradingsymbol']}" for x in contracts]
    quotes = fetch_quotes(kite, symbols)

    rows = []
    for contract in contracts:
        symbol = f"NFO:{contract['tradingsymbol']}"
        q = quotes.get(symbol, {})
        depth = q.get("depth", {})
        last_price = float(q.get("last_price") or 0)
        volume = int(q.get("volume") or 0)
        oi = int(q.get("oi") or 0)
        previous = st.session_state.previous_oi.get(symbol)
        oi_change = (oi - previous) if previous is not None else None
        st.session_state.previous_oi[symbol] = oi
        day_change = q.get("net_change")
        rows.append({
            "Strike": float(contract["strike"]),
            "Type": contract["instrument_type"],
            "Symbol": contract["tradingsymbol"],
            "LTP": last_price,
            "Day change": float(day_change or 0),
            "Volume": volume,
            "OI": oi,
            "OI change since last scan": oi_change,
            "Bid qty": int((depth.get("buy") or [{}])[0].get("quantity") or 0),
            "Ask qty": int((depth.get("sell") or [{}])[0].get("quantity") or 0),
        })

    df = pd.DataFrame(rows)
    calls = df[df["Type"] == "CE"].copy()
    puts = df[df["Type"] == "PE"].copy()

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("NIFTY spot", f"{spot:,.2f}")
    c2.metric("ATM strike", f"{atm:,.0f}")
    c3.metric("Nearest expiry", nearest_expiry.strftime("%d-%b-%Y"))
    c4.metric("Contracts scanned", len(df))
    st.metric("NIFTY 3-minute EMA trend", trend)
    if not candle_df.empty:
        st.dataframe(
            candle_df.tail(10)[["date", "open", "high", "low", "close", "volume", "EMA 9", "EMA 20"]],
            use_container_width=True,
            hide_index=True
        )

    st.subheader("Option chain snapshot")
    st.dataframe(df, use_container_width=True, hide_index=True)

    st.subheader("OI and volume observations")
    st.caption("OI change is measured from the previous scan in this running session; the first scan establishes a baseline.")
    for label, side in [("CALL (CE)", calls), ("PUT (PE)", puts)]:
        with st.expander(label, expanded=True):
            if side.empty:
                st.write("No contracts found.")
                continue
            side["OI change since last scan"] = pd.to_numeric(side["OI change since last scan"], errors="coerce")
            valid = side.dropna(subset=["OI change since last scan"])
            if valid.empty:
                st.info("Refresh again after a short interval to calculate OI change.")
            else:
                high_volume = valid.sort_values("Volume", ascending=False).head(5)
                st.write("Highest-volume contracts")
                st.dataframe(high_volume[["Strike", "Symbol", "LTP", "Day change", "Volume", "OI", "OI change since last scan"]], use_container_width=True, hide_index=True)

    st.warning(
        "Signal guide: rising option price + rising OI + strong volume can indicate long build-up; "
        "falling price + rising OI can indicate short build-up. This scanner displays observations, "
        "not guaranteed CALL BUY/PUT BUY recommendations. Confirm with the underlying 3-minute price action, "
        "spread, liquidity, and risk limits before any trade."
    )
    st.caption(f"Last updated: {datetime.now().strftime('%d-%b-%Y %H:%M:%S')}")

except Exception as exc:
    st.error(f"Scanner error: {exc}")
    st.info("Confirm that your Kite account has the required market-data permissions and that the market/instrument data is available.")

if refresh_seconds > 0:
    time.sleep(refresh_seconds)
    st.rerun()
