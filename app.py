import os, math, urllib.parse, datetime as dt
import pandas as pd, streamlit as st, yfinance as yf, feedparser
import plotly.graph_objects as go
from plotly.subplots import make_subplots
try:
    if "ANTHROPIC_API_KEY" in st.secrets: os.environ["ANTHROPIC_API_KEY"] = st.secrets["ANTHROPIC_API_KEY"]
except Exception:
    pass


# ===== trade_app =====
import os, sys, json, html, datetime as dt
import requests, pandas as pd, yfinance as yf

CAPITAL = float(os.getenv("CAPITAL", "100000"))
RISK_PCT = 0.01          # risk 1% of capital per trade
ATR_MULT = 1.5           # stop loss = 1.5 x ATR
T1_R, T2_R = 2.0, 3.0    # targets in R multiples

# Edit this list when index composition changes. Sensex 30 stocks are almost all inside Nifty 50.
NIFTY50 = """ADANIENT ADANIPORTS APOLLOHOSP ASIANPAINT AXISBANK BAJAJ-AUTO BAJFINANCE BAJAJFINSV BEL BHARTIARTL
CIPLA COALINDIA DRREDDY EICHERMOT ETERNAL GRASIM HCLTECH HDFCBANK HDFCLIFE HINDALCO HINDUNILVR ICICIBANK
INDIGO INFY ITC JIOFIN JSWSTEEL KOTAKBANK LT M&M MARUTI NESTLEIND NTPC ONGC POWERGRID RELIANCE SBILIFE SBIN
SHRIRAMFIN SUNPHARMA TATACONSUMER TATASTEEL TCS TECHM TITAN TRENT ULTRACEMCO WIPRO""".split()

ALIAS = {"gold": "GC=F", "silver": "SI=F", "crude": "CL=F", "usdinr": "INR=X", "eurusd": "EURUSD=X",
         "gbpusd": "GBPUSD=X", "usdjpy": "JPY=X", "nifty": "^NSEI", "sensex": "^BSESN", "banknifty": "^NSEBANK"}

NEWS_FEEDS = ["https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
              "https://www.moneycontrol.com/rss/marketreports.xml"]

# ---------------- indicators ----------------
def indicators(df):
    c, h, l, v = df["Close"], df["High"], df["Low"], df["Volume"]
    df["ema20"], df["ema50"] = c.ewm(span=20, adjust=False).mean(), c.ewm(span=50, adjust=False).mean()
    d = c.diff()
    g = d.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
    ls = (-d.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    df["rsi"] = 100 - 100 / (1 + g / ls.replace(0, 1e-9))
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    df["macd"], df["macds"] = macd, macd.ewm(span=9, adjust=False).mean()
    pc = c.shift()
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1/14, adjust=False).mean()
    df["vr"] = v / v.rolling(20).mean()
    df["hh20"], df["ll20"] = h.rolling(20).max().shift(), l.rolling(20).min().shift()
    return df

def analyze(ticker, period="1y", interval="1d"):
    """Return a trade plan dict or None. Levels are computed by code, not guessed."""
    df = yf.Ticker(ticker).history(period=period, interval=interval)
    if len(df) < 60:
        return None
    df = indicators(df.copy()); x, p = df.iloc[-1], df.iloc[-2]
    c = x.Close
    bull = sum([c > x.ema20, x.ema20 > x.ema50, 50 < x.rsi < 72, x.macd > x.macds,
                x.vr > 1.3 and c > p.Close, c >= x.hh20 * 0.995])
    bear = sum([c < x.ema20, x.ema20 < x.ema50, 28 < x.rsi < 50, x.macd < x.macds,
                x.vr > 1.3 and c < p.Close, c <= x.ll20 * 1.005])
    side = "BUY" if bull >= 4 and bull - bear >= 2 else "SELL" if bear >= 4 and bear - bull >= 2 else "WAIT"
    risk = ATR_MULT * x.atr
    s = 1 if side == "BUY" else -1
    plan = dict(sym=ticker.replace(".NS", ""), side=side, score=max(bull, bear), price=round(c, 2),
                rsi=round(x.rsi, 1), vr=round(x.vr, 2) if pd.notna(x.vr) else 0,
                entry=round(c, 2), sl=round(c - s * risk, 2), t1=round(c + s * T1_R * risk, 2),
                t2=round(c + s * T2_R * risk, 2), qty=int(CAPITAL * RISK_PCT / risk) if risk else 0)
    return plan

# ---------------- Nifty / Sensex 9:20 plan ----------------
def opening_plan(ticker):
    """Run after 9:20 AM IST. Uses the first 5-min candle (9:15-9:20) as opening range."""
    intr = yf.Ticker(ticker).history(period="1d", interval="5m")
    daily = analyze(ticker)
    if intr.empty:
        return None
    f, last = intr.iloc[0], intr.iloc[-1]
    hi, lo, px = round(f.High, 2), round(f.Low, 2), round(last.Close, 2)
    rng = hi - lo
    bias = daily["side"] if daily else "WAIT"
    state = "BUY triggered" if px > hi else "SELL triggered" if px < lo else "Inside range - wait"
    return dict(sym=ticker, bias=bias, price=px, first_high=hi, first_low=lo, state=state,
                buy=dict(entry=hi, sl=lo, t1=round(hi + 2 * rng, 2), t2=round(hi + 3 * rng, 2)),
                sell=dict(entry=lo, sl=hi, t1=round(lo - 2 * rng, 2), t2=round(lo - 3 * rng, 2)))

# ---------------- news + FII/DII ----------------
def fii_dii():
    try:
        s = requests.Session(); s.headers["User-Agent"] = "Mozilla/5.0"
        s.get("https://www.nseindia.com", timeout=10)
        return s.get("https://www.nseindia.com/api/fiidiiTrading", timeout=10).json()
    except Exception as e:
        return f"FII/DII fetch failed: {e}"

def headlines(n=12):
    try:
        import feedparser
        out = []
        for u in NEWS_FEEDS:
            out += [e.title for e in feedparser.parse(u).entries[:n // 2]]
        return out
    except Exception:
        return []

def ai_view(signals):
    """Claude reads the code-computed signals + news + FII/DII and writes a Marathi market view."""
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        return ""
    import anthropic
    prompt = ("तू भारतीय शेअर बाजाराचा विश्लेषक आहेस. खाली दिलेले signals (levels कोडने काढलेले आहेत, बदलू नको), "
              "FII/DII डेटा आणि बातम्या वाचून मराठीत ८-१० ओळींचा मार्केट व्ह्यू दे: एकूण कल, FII/DII चा अर्थ, "
              "कोणत्या signals ला बातम्या सपोर्ट करतात किंवा विरोध करतात, आणि मुख्य रिस्क. नवीन भाव/levels बनवू नको.\n\n"
              f"SIGNALS:\n{json.dumps(signals, default=str)[:6000]}\n\nFII/DII:\n{json.dumps(fii_dii(), default=str)[:1500]}\n\n"
              f"NEWS:\n" + "\n".join(headlines()))
    r = anthropic.Anthropic(api_key=key).messages.create(
        model="claude-sonnet-5-5", max_tokens=900, messages=[{"role": "user", "content": prompt}])
    return r.content[0].text

# ---------------- output ----------------
def fmt(p):
    return (f"{'🟢' if p['side']=='BUY' else '🔴'} {p['sym']} {p['side']} (score {p['score']}/6)\n"
            f"  Entry {p['entry']} | SL {p['sl']} | T1 {p['t1']} | T2 {p['t2']} | Qty {p['qty']}\n"
            f"  RSI {p['rsi']} | VolX {p['vr']}")

def telegram(text):
    t, cid = os.getenv("TELEGRAM_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (t and cid):
        print("(Telegram not configured)"); return
    for i in range(0, len(text), 3800):
        requests.post(f"https://api.telegram.org/bot{t}/sendMessage",
                      data={"chat_id": cid, "text": text[i:i + 3800]}, timeout=15)

def dashboard(title, body):
    page = (f"<meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{html.escape(title)}</title><body style='font:15px system-ui;max-width:800px;margin:auto;padding:12px'>"
            f"<h2>{html.escape(title)} - {dt.datetime.now():%d %b %Y %H:%M}</h2><pre style='white-space:pre-wrap'>"
            f"{html.escape(body)}</pre><p><small>Educational only, not financial advice. Always use stop loss.</small></p>")
    open("dashboard.html", "w", encoding="utf-8").write(page)

DISC = "\n\n⚠️ शैक्षणिक विश्लेषण, आर्थिक सल्ला नाही. SL पाळा, प्रति ट्रेड १% पेक्षा जास्त रिस्क नको."

def main():
    a = sys.argv[1:] or ["scan"]
    if a[0] == "scan":
        res = [r for t in NIFTY50 if (r := safe(analyze, t + ".NS"))]
        picks = sorted([r for r in res if r["side"] != "WAIT"], key=lambda r: -r["score"])[:10]
        body = "TOP SIGNALS (Nifty 50 scan)\n\n" + ("\n\n".join(map(fmt, picks)) or "आज कोणताही मजबूत signal नाही.")
        body += f"\n\nस्कॅन: {len(res)} स्टॉक | BUY {sum(r['side']=='BUY' for r in res)} | SELL {sum(r['side']=='SELL' for r in res)}"
        body += "\n\n" + ai_view(picks)
    elif a[0] == "nifty":
        plans = [safe(opening_plan, t) for t in ("^NSEI", "^BSESN")]
        body = "९:२० OPENING RANGE PLAN\n"
        for p in filter(None, plans):
            body += (f"\n{p['sym']}  भाव {p['price']}  | Daily bias: {p['bias']} | {p['state']}\n"
                     f"  BUY  above {p['buy']['entry']}  SL {p['buy']['sl']}  T1 {p['buy']['t1']}  T2 {p['buy']['t2']}\n"
                     f"  SELL below {p['sell']['entry']}  SL {p['sell']['sl']}  T1 {p['sell']['t1']}  T2 {p['sell']['t2']}\n")
        body += "\nफक्त daily bias च्या दिशेनेच ट्रेड घ्या; range मध्ये असताना थांबा.\n\n" + ai_view(plans)
    else:
        t = ALIAS.get(a[1].lower(), a[1]) if len(a) > 1 else "GC=F"
        p = safe(analyze, t)
        body = fmt(p) if p else "डेटा मिळाला नाही."
        if p: body += "\n\n" + ai_view(p)
    body += DISC
    print(body); telegram(body); dashboard("Trade Dashboard", body)

def safe(fn, *args):
    try:
        return fn(*args)
    except Exception as e:
        print("skip", args, e); return None


# ===== smc =====
def swings(df, k=3):
    h, l = df.High.values, df.Low.values
    out = []
    for i in range(k, len(df) - k):
        if h[i] == h[i-k:i+k+1].max(): out.append((i, float(h[i]), "H"))
        if l[i] == l[i-k:i+k+1].min(): out.append((i, float(l[i]), "L"))
    return out

def smc_analyze(df):
    """df must already have indicators(). Returns dict with structure, zones, sweeps, signal and trade levels."""
    n = len(df)
    o, h, l, c, a = (df[k].values for k in ("Open", "High", "Low", "Close", "atr"))
    sw = swings(df)
    H = [s for s in sw if s[2] == "H"]; L = [s for s in sw if s[2] == "L"]
    trend = "range"
    if len(H) >= 2 and len(L) >= 2:
        if H[-1][1] > H[-2][1] and L[-1][1] > L[-2][1]: trend = "up"
        elif H[-1][1] < H[-2][1] and L[-1][1] < L[-2][1]: trend = "down"

    def first_break(level, start, up):
        for j in range(start + 1, n):
            if (c[j] > level) if up else (c[j] < level): return j
        return None

    ev = None  # fresh structure break within last 6 candles
    for sws, up in ((H[-1:], True), (L[-1:], False)):
        for (i, p, _) in sws:
            j = first_break(p, i, up)
            if j is not None and j >= n - 6:
                kind = "BOS" if (trend == "up") == up and trend != "range" else "CHoCH"
                cand = (j, f"{kind} {'↑' if up else '↓'}", p, i, up)
                if ev is None or cand[0] > ev[0]: ev = cand

    # equal highs / lows = liquidity pools
    eq = []
    rec = [s for s in sw if s[0] >= n - 60]
    for kind in ("H", "L"):
        pts = [s for s in rec if s[2] == kind]
        for x in range(len(pts)):
            for y in range(x + 1, len(pts)):
                if abs(pts[x][1] - pts[y][1]) / pts[x][1] < 0.0006:
                    eq.append((kind, (pts[x][1] + pts[y][1]) / 2, pts[x][0]))
    eq = eq[-3:]

    # liquidity sweeps (stop-hunt then close back inside) = reversal clue
    sweep = None
    for (i, p, _) in H[-3:]:
        for j in range(max(i + 1, n - 5), n):
            if h[j] > p and c[j] < p: sweep = (j, "BSL sweep ↓", p, False)
    for (i, p, _) in L[-3:]:
        for j in range(max(i + 1, n - 5), n):
            if l[j] < p and c[j] > p and (sweep is None or j > sweep[0]): sweep = (j, "SSL sweep ↑", p, True)

    # zones: FVG and order blocks that are still unmitigated
    zones = []
    for i in range(2, n):
        if l[i] > h[i-2] and (l[i] - h[i-2]) > 0.3 * a[i]:
            if i + 1 >= n or l[i+1:].min() > h[i-2]: zones.append(dict(kind="FVG", bull=True, i=i-2, lo=float(h[i-2]), hi=float(l[i])))
        elif h[i] < l[i-2] and (l[i-2] - h[i]) > 0.3 * a[i]:
            if i + 1 >= n or h[i+1:].max() < l[i-2]: zones.append(dict(kind="FVG", bull=False, i=i-2, lo=float(h[i]), hi=float(l[i-2])))
    fv = zones[-3:]; zones = []
    obs = []
    for i in range(1, n):
        body = abs(c[i] - o[i])
        if a[i] == a[i] and body > 1.5 * a[i]:
            if c[i] > o[i] and c[i-1] < o[i-1] and (i + 1 >= n or c[i+1:].min() > l[i-1]):
                obs.append(dict(kind="OB", bull=True, i=i-1, lo=float(l[i-1]), hi=float(h[i-1])))
            elif c[i] < o[i] and c[i-1] > o[i-1] and (i + 1 >= n or c[i+1:].max() < h[i-1]):
                obs.append(dict(kind="OB", bull=False, i=i-1, lo=float(l[i-1]), hi=float(h[i-1])))
    zones = fv + obs[-3:]

    # candle patterns on the last bar
    pat = None
    rng = h[-1] - l[-1] or 1e-9; body = abs(c[-1] - o[-1])
    if c[-1] > o[-1] and c[-2] < o[-2] and c[-1] >= o[-2] and o[-1] <= c[-2]: pat = ("Bullish Engulfing", True)
    elif c[-1] < o[-1] and c[-2] > o[-2] and c[-1] <= o[-2] and o[-1] >= c[-2]: pat = ("Bearish Engulfing", False)
    elif body < .35 * rng and (min(o[-1], c[-1]) - l[-1]) > .55 * rng: pat = ("Bullish Pin Bar", True)
    elif body < .35 * rng and (h[-1] - max(o[-1], c[-1])) > .55 * rng: pat = ("Bearish Pin Bar", False)

    x = df.iloc[-1]; px = float(c[-1])
    brk = "up" if px > x.hh20 else "down" if px < x.ll20 else None

    # ---- scoring ----
    bull, bear, why = 0, 0, []
    def add(side, pts, txt):
        nonlocal bull, bear
        if side: bull += pts
        else: bear += pts
        why.append(("🟢 " if side else "🔴 ") + txt)
    if px > x.ema20 > x.ema50: add(True, 1, "किंमत EMA20/EMA50 च्या वर (uptrend)")
    elif px < x.ema20 < x.ema50: add(False, 1, "किंमत EMA20/EMA50 च्या खाली (downtrend)")
    if x.macd > x.macds: add(True, 1, "MACD bullish")
    else: add(False, 1, "MACD bearish")
    if x.rsi > 75: add(False, 1, f"RSI {x.rsi:.0f} overbought (reversal शक्यता)")
    elif x.rsi < 25: add(True, 1, f"RSI {x.rsi:.0f} oversold (reversal शक्यता)")
    elif 52 < x.rsi <= 75: add(True, 1, f"RSI {x.rsi:.0f} मजबूत")
    elif 25 <= x.rsi < 48: add(False, 1, f"RSI {x.rsi:.0f} कमकुवत")
    if ev: add(ev[4], 2, f"Market structure: {ev[1]} @ {ev[2]:.0f}")
    if sweep: add(sweep[3], 2, f"Liquidity: {sweep[1]} @ {sweep[2]:.0f} (stop-hunt नंतर परत)")
    if pat: add(pat[1], 1, f"Price action: {pat[0]}")
    if brk == "up": add(True, 1, "20-candle high चा Breakout")
    elif brk == "down": add(False, 1, "20-candle low चा Breakdown")
    for z in zones:
        if z["lo"] <= px <= z["hi"]:
            add(z["bull"], 1, f"{'Bullish' if z['bull'] else 'Bearish'} {z['kind']} zone मध्ये किंमत")

    diff = bull - bear
    side = "BUY" if diff >= 3 else "SELL" if diff <= -3 else "WAIT"
    conf = "High" if abs(diff) >= 6 else "Medium" if abs(diff) >= 4 else "Low"

    # ---- levels (ATR + structure) ----
    atr = float(x.atr); lv = None
    if side != "WAIT":
        up = side == "BUY"
        opp = [p for (_, p, k) in (L if up else H) if (p < px if up else p > px)]
        struct = abs(px - (opp[-1] if opp else px - 1.5 * atr))
        risk = min(max(1.2 * atr, struct + .1 * atr), 3 * atr); s = 1 if up else -1
        lv = dict(entry=px, sl=px - s * risk, t1=px + s * 2 * risk, t2=px + s * 3 * risk, risk=risk)
    triggers = dict(up=float(H[-1][1]) if H else None, dn=float(L[-1][1]) if L else None)
    return dict(trend=trend, sw=sw, event=ev, sweep=sweep, eq=eq, zones=zones, pattern=pat, breakout=brk,
                bull=bull, bear=bear, side=side, conf=conf, why=why, lv=lv, atr=atr, px=px, trig=triggers)

import types
T = types.SimpleNamespace(indicators=indicators, safe=safe, analyze=analyze, NIFTY50=NIFTY50,
                          ALIAS=ALIAS, ai_view=ai_view)

# ===== UI =====
UP, DN, AC = "#26d07c", "#ff5b5b", "#f5b942"
st.set_page_config(page_title="ट्रेड प्रो डॅशबोर्ड", page_icon="📈", layout="wide")
st.markdown("""<style>
.stApp{background:radial-gradient(1200px 600px at 10% -10%,#16213a 0%,#0b0f17 55%);color:#e6e9ef}
[data-testid=stSidebar]{background:#0e131d;border-right:1px solid #1f2735}
h1,h2,h3,label,p,li,.stMarkdown{color:#e6e9ef}
.card{background:#121926;border:1px solid #222c3d;border-radius:14px;padding:14px 16px;margin-bottom:10px}
.k{font-size:12px;color:#8b97ab}.v{font-size:22px;font-weight:700}
.badge{display:inline-block;padding:4px 14px;border-radius:99px;font-weight:800;color:#06130c}
.buy{background:#26d07c}.sell{background:#ff5b5b;color:#fff}.wait{background:#8b97ab;color:#0b0f17}
.news a{color:#8ab4ff;text-decoration:none}.news small{color:#8b97ab}
.stTabs [data-baseweb=tab]{font-weight:700}
</style>""", unsafe_allow_html=True)
st.title("📈 ट्रेड प्रो डॅशबोर्ड")

INDEX = {"Nifty 50": dict(tk="^NSEI", step=50, lot=65, q="Nifty 50"),
         "Sensex": dict(tk="^BSESN", step=100, lot=20, q="Sensex"),
         "Bank Nifty": dict(tk="^NSEBANK", step=100, lot=30, q="Bank Nifty")}
TF = {"5 मिनिट": ("5m", "5d"), "15 मिनिट": ("15m", "20d"), "1 तास": ("60m", "60d"), "दैनिक": ("1d", "1y")}

# ---------------- sidebar ----------------
st.sidebar.title("⚙️ सेटिंग्ज")
cap = st.sidebar.number_input("कॅपिटल (₹)", 10000, 100000000, 100000, 10000)
idx_name = st.sidebar.selectbox("इंडेक्स", list(INDEX))
I = INDEX[idx_name]
lot = st.sidebar.number_input("Lot size", 1, 5000, I["lot"], key=f"lot_{idx_name}")
lots = st.sidebar.number_input("किती Lots घ्यायचे", 1, 500, 1)
st.sidebar.caption("Lot size बदलत असतो, ब्रोकरवर तपासून घ्या.")
tf = st.sidebar.selectbox("टाइमफ्रेम", list(TF), index=1)
auto = st.sidebar.toggle("Auto refresh (६० सेकंद)", value=True)
st.sidebar.caption("शैक्षणिक विश्लेषण, आर्थिक सल्ला नाही. प्रति ट्रेड १% रिस्क.")

# ---------------- data ----------------
@st.cache_data(ttl=30, show_spinner=False)
def load(tk, itv, per):
    df = yf.Ticker(tk).history(period=per, interval=itv).dropna(subset=["Close"])
    if df.index.tz is not None:
        df.index = df.index.tz_convert("Asia/Kolkata").tz_localize(None)
    return df

@st.cache_data(ttl=300, show_spinner=False)
def news(q):
    u = "https://news.google.com/rss/search?q=" + urllib.parse.quote(q + " when:1d") + "&hl=en-IN&gl=IN&ceid=IN:en"
    return [(e.title, e.link, e.get("published", "")[:22]) for e in feedparser.parse(u).entries[:10]]

def chart(df, A, intraday_in):
    d = df.tail(130); off = len(df) - len(d); x1 = d.index[-1]
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[.8, .2], vertical_spacing=.02)
    fig.add_trace(go.Candlestick(x=d.index, open=d.Open, high=d.High, low=d.Low, close=d.Close, name="Price",
                  increasing_line_color=UP, decreasing_line_color=DN), 1, 1)
    fig.add_trace(go.Scatter(x=d.index, y=d.ema20, name="EMA20", line=dict(color=AC, width=1.3)), 1, 1)
    fig.add_trace(go.Scatter(x=d.index, y=d.ema50, name="EMA50", line=dict(color="#5aa2ff", width=1.3)), 1, 1)
    sw = [s for s in A["sw"] if s[0] >= off]
    for kind, sym, col, pos in (("H", "triangle-down", DN, "top center"), ("L", "triangle-up", UP, "bottom center")):
        pts = [s for s in sw if s[2] == kind]
        fig.add_trace(go.Scatter(x=[d.index[s[0]-off] for s in pts], y=[s[1] for s in pts], mode="markers",
                      marker=dict(symbol=sym, size=8, color=col), name="Swing " + ("High" if kind == "H" else "Low"),
                      showlegend=False), 1, 1)
    for z in A["zones"]:
        j = max(z["i"] - off, 0); col = UP if z["bull"] else DN
        fig.add_shape(type="rect", x0=d.index[j], x1=x1, y0=z["lo"], y1=z["hi"], fillcolor=col, opacity=.16, line_width=0, row=1, col=1)
        fig.add_annotation(x=d.index[j], y=z["hi"], text=("Bull " if z["bull"] else "Bear ") + z["kind"], showarrow=False,
                           xanchor="left", yanchor="bottom", font=dict(size=10, color=col), row=1, col=1)
    for (kind, p, i) in A["eq"]:
        fig.add_hline(y=p, line_dash="dot", line_color="#9aa7bd", line_width=1, row=1, col=1,
                      annotation_text="EQH" if kind == "H" else "EQL", annotation_position="top left", annotation_font_size=10)
    if A["event"]:
        j, lab, p, si, up = A["event"]
        fig.add_shape(type="line", x0=d.index[max(si - off, 0)], x1=d.index[max(j - off, 0)], y0=p, y1=p,
                      line=dict(color=AC, dash="dash", width=1.5), row=1, col=1)
        fig.add_annotation(x=d.index[max(j - off, 0)], y=p, text=lab, showarrow=True, arrowcolor=AC, font=dict(color=AC, size=12), row=1, col=1)
    if A["sweep"]:
        j, lab, p, bull = A["sweep"]
        fig.add_annotation(x=d.index[max(j - off, 0)], y=p, text="💧" + lab, showarrow=True, ay=30 if bull else -30,
                           font=dict(color="#c792ea", size=11), arrowcolor="#c792ea", row=1, col=1)
    if A["lv"]:
        for k, col, t in (("entry", "#ffffff", "Entry"), ("sl", DN, "SL"), ("t1", UP, "T1"), ("t2", UP, "T2")):
            fig.add_hline(y=A["lv"][k], line_dash="dash", line_color=col, line_width=1, row=1, col=1,
                          annotation_text=f"{t} {A['lv'][k]:.2f}", annotation_position="right", annotation_font_color=col)
    fig.add_trace(go.Scatter(x=d.index, y=d.rsi, name="RSI", line=dict(color="#c792ea", width=1.2)), 2, 1)
    for y in (30, 70): fig.add_hline(y=y, line_dash="dot", line_color="#4a566b", row=2, col=1)
    rb = [dict(bounds=["sat", "mon"])]
    if intraday_in: rb.append(dict(bounds=[15.5, 9.25], pattern="hour"))
    fig.update_xaxes(rangebreaks=rb, showgrid=False)
    fig.update_yaxes(gridcolor="#1b2433")
    fig.update_layout(template="plotly_dark", height=680, xaxis_rangeslider_visible=False, margin=dict(l=8, r=70, t=10, b=8),
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="#0e131d", legend=dict(orientation="h", y=1.03, x=0))
    return fig

def card(k, v, col=None):
    return f"<div class='card'><div class='k'>{k}</div><div class='v' style='color:{col or '#e6e9ef'}'>{v}</div></div>"

def live_view(tk, label, step, newsq, key):
    itv, per = TF[tf]
    df = load(tk, itv, per)
    if len(df) < 60:
        st.error("डेटा मिळाला नाही. थोड्या वेळाने प्रयत्न करा."); return
    df = T.indicators(df.copy()); A = smc_analyze(df)
    px = A["px"]; prev = df.Close.iloc[-2]; ch = px - prev
    side, lv = A["side"], A["lv"]
    c1, c2, c3, c4 = st.columns(4)
    c1.markdown(card(label, f"{px:,.2f}", UP if ch >= 0 else DN) + f"<small>{ch:+.2f} ({ch/prev*100:+.2f}%) · {dt.datetime.now():%H:%M:%S}</small>", unsafe_allow_html=True)
    c2.markdown(card("सिग्नल", f"<span class='badge {side.lower()}'>{side}</span>"), unsafe_allow_html=True)
    c3.markdown(card("Confidence", A["conf"] if side != "WAIT" else "—"), unsafe_allow_html=True)
    c4.markdown(card("Trend / Structure", {"up": "Uptrend HH-HL", "down": "Downtrend LH-LL", "range": "Range"}[A["trend"]]), unsafe_allow_html=True)

    st.plotly_chart(chart(df, A, step is not None and itv != "1d"), use_container_width=True, key=f"ch_{key}")

    left, right = st.columns([1.1, 1])
    with left:
        st.subheader("🎯 ट्रेड प्लॅन")
        if lv:
            a, b, c, d = st.columns(4)
            a.markdown(card("Entry", f"{lv['entry']:.2f}"), unsafe_allow_html=True)
            b.markdown(card("Stop Loss", f"{lv['sl']:.2f}", DN), unsafe_allow_html=True)
            c.markdown(card("Target 1", f"{lv['t1']:.2f}", UP), unsafe_allow_html=True)
            d.markdown(card("Target 2", f"{lv['t2']:.2f}", UP), unsafe_allow_html=True)
            if step:
                atm = round(px / step) * step; ce = side == "BUY"; typ = "CE" if ce else "PE"
                itm = atm - step if ce else atm + step; otm = atm + step if ce else atm - step
                loss_lot = lv["risk"] * .5 * lot; allowed = int((cap * .01) // loss_lot) if loss_lot else 0
                st.markdown(f"""<div class='card'><div class='k'>Option Strike (बाय करायचा)</div>
<div class='v'>{atm:.0f} {typ} <span class='k'>ATM (intraday साठी सोयीचा)</span></div>
<div class='k'>ITM: {itm:.0f} {typ} (जास्त delta, कमी रिस्क) · OTM: {otm:.0f} {typ} (स्वस्त पण जोखमीचा)</div>
<div class='k' style='margin-top:6px'>अंदाजे (delta ०.५ धरून): {lots} lot × {lot} = {lots*lot} qty<br>
SL ला नुकसान ≈ ₹{lv['risk']*.5*lot*lots:,.0f} · T1 ला नफा ≈ ₹{lv['risk']*2*.5*lot*lots:,.0f} · T2 ला नफा ≈ ₹{lv['risk']*3*.5*lot*lots:,.0f}<br>
१% रिस्कमध्ये जास्तीत जास्त <b>{allowed}</b> lot बसतात.</div></div>""", unsafe_allow_html=True)
                if lots > max(allowed, 0):
                    st.warning(f"निवडलेले {lots} lots तुमच्या १% रिस्कपेक्षा जास्त आहेत. शक्यतो {max(allowed,1)} lot ठेवा.")
                st.caption("Premium आणि खरी delta ब्रोकरच्या option chain वर तपासा; वरचे आकडे अंदाजे आहेत.")
            else:
                qty = int(cap * .01 / lv["risk"]) if lv["risk"] else 0
                st.info(f"१% रिस्कसाठी Qty ≈ {qty} (युनिट्स)")
            st.caption("SL लागला तर बाहेर पडा. SL हलवू नका.")
        else:
            st.info("सध्या स्पष्ट एंट्री नाही, थांबा. या levels वर लक्ष ठेवा:")
            tr = A["trig"]
            st.write(f"🟢 {tr['up']:.2f} च्या वर candle close झाल्यास BUY चा विचार" if tr["up"] else "")
            st.write(f"🔴 {tr['dn']:.2f} च्या खाली candle close झाल्यास SELL चा विचार" if tr["dn"] else "")
    with right:
        st.subheader("🧠 विश्लेषण (का हा सिग्नल)")
        for w in A["why"]: st.write(w)
        st.caption(f"Bull स्कोअर {A['bull']} · Bear स्कोअर {A['bear']} (फरक ≥३ असेल तरच ट्रेड)")

    st.subheader(f"📰 {label} संबंधित बातम्या")
    items = news(newsq)
    html = "".join(f"<div class='news'>• <a href='{l}' target='_blank'>{t.replace('<','')}</a> <small>{p}</small></div>" for t, l, p in items)
    st.markdown(html or "बातम्या मिळाल्या नाहीत.", unsafe_allow_html=True)
    if os.getenv("ANTHROPIC_API_KEY") and st.button("🤖 Claude मराठी व्ह्यू", key=f"ai_{key}"):
        st.markdown(T.ai_view(dict(instrument=label, side=side, levels=lv, reasons=A["why"], headlines=[t for t, _, _ in items])))

def render_live(tk, label, step, newsq, key):
    def body():
        try:
            live_view(tk, label, step, newsq, key)
        except Exception as e:
            st.error(f"त्रुटी: {e}")
            st.exception(e)
    if auto:
        st.fragment(run_every=60)(body)()
    else:
        body()

t1, t2, t3 = st.tabs(["📊 इंडेक्स लाइव्ह (चार्ट + Strike)", "🔎 Nifty 50 स्टॉक स्कॅन", "🥇 Gold / Forex / स्टॉक"])
with t1:
    render_live(I["tk"], idx_name, I["step"], I["q"] + " market", "idx_" + idx_name)
with t2:
    @st.cache_data(ttl=600, show_spinner="५० स्टॉक तपासतोय...")
    def scan(c):
        global CAPITAL
        CAPITAL = c
        return [r for t in T.NIFTY50 if (r := T.safe(T.analyze, t + ".NS"))]
    if st.button("स्कॅन करा", type="primary"):
        df = pd.DataFrame(scan(cap)); picks = df[df.side != "WAIT"].sort_values("score", ascending=False)
        st.success(f"{len(df)} स्टॉक तपासले | BUY {(df.side=='BUY').sum()} | SELL {(df.side=='SELL').sum()}")
        st.dataframe(picks[["sym", "side", "score", "entry", "sl", "t1", "t2", "qty", "rsi", "vr"]], use_container_width=True, hide_index=True)
with t3:
    q = st.text_input("शोधा", "gold", help="gold, silver, crude, usdinr, eurusd, RELIANCE.NS ...")
    tk = T.ALIAS.get(q.lower(), q)
    render_live(tk, q.upper(), None, q + " price", "x_" + tk)
st.caption("⚠️ शैक्षणिक विश्लेषण. १००% ट्रेड कोणीच देऊ शकत नाही. SL पाळा, आधी paper trading करा.")
