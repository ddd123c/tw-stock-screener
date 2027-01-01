"""台股 200MA 突破選股:抓盤後資料、計算指標,輸出 site/data/screen.json。

資料來源
  證交所 / 櫃買中心 OpenAPI(政府開放資料):當日收盤、公司產業別、處置股
  FinMind(免費會員,限非商業用途):歷史股價、除權息、三大法人、融資
  還原股價由程式用除權息、減資、分割的參考價自行計算
只用 Python 標準函式庫,不需要安裝套件。
"""
import datetime as dt
import http.client
import json
import math
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent
CACHE = ROOT / "cache" / "prices.json"
CHIPS = ROOT / "cache" / "chips.json"
REV = ROOT / "cache" / "revenue.json"
PER = REV.with_name("per.json")   # 估值備份,來源連不上時沿用
TWSE_DAY = ROOT / "cache" / "twse_day.json"
OUT = ROOT / "site" / "data" / "screen.json"
MARKET = ROOT / "site" / "data" / "market.json"
BASE = ROOT / "site" / "data" / "base.json"       # 正在打底的股票,給電腦上的盤中提醒程式用
PICKS = ROOT / "site" / "data" / "picks.json"     # 每個回測策略、因子目前符合的股票

TWSE = "https://openapi.twse.com.tw/v1"
TPEX = "https://www.tpex.org.tw/openapi/v1"
FINMIND = "https://api.finmindtrade.com/api/v4/data"

MA = 200
HISTORY_DAYS = 520          # 抓多少日曆天的歷史(約 340 個交易日)
MIN_TODAY_AMOUNT = 10_000_000  # 當日成交金額低於此值且沒有快取的股票不抓,節省額度
MAX_CANDIDATES = 300        # 選股頁最多幾檔(這些股票另外查融資)
STREAK_MAX = 40             # 法人連買天數最多往回算幾天
NEAR_PCT = -3.0             # 低於 200MA 幾 % 以內算「接近突破」
MAX_ABOVE_DAYS = 20         # 站上 200MA 超過幾天就不再列為突破
SPARK = 60

INDUSTRY = {
    "01": "水泥", "02": "食品", "03": "塑膠", "04": "紡織纖維", "05": "電機機械",
    "06": "電器電纜", "08": "玻璃陶瓷", "09": "造紙", "10": "鋼鐵", "11": "橡膠",
    "12": "汽車", "14": "建材營造", "15": "航運", "16": "觀光餐旅", "17": "金融保險",
    "18": "貿易百貨", "20": "其他", "21": "化學", "22": "生技醫療", "23": "油電燃氣",
    "24": "半導體", "25": "電腦及週邊", "26": "光電", "27": "通信網路",
    "28": "電子零組件", "29": "電子通路", "30": "資訊服務", "31": "其他電子",
    "32": "文化創意", "33": "農業科技", "35": "綠能環保", "36": "數位雲端",
    "37": "運動休閒", "38": "居家生活",
}


def log(*a):
    print(*a, flush=True)


# ---------- 網路 ----------
class QuotaError(Exception):
    pass


class NotReady(Exception):
    pass


class Refused(Exception):
    """被資料來源拒絕(權限、token 或 IP 封鎖);不可逐檔重試。"""


def _msg(e):
    try:
        return str(json.loads(e.read().decode("utf-8", "replace")).get("msg", ""))[:200]
    except Exception:
        return ""


def _ssl():
    # 仍完整驗證憑證;只關閉 Python 3.13 新增的嚴格格式檢查,避免部分政府憑證被誤擋
    ctx = ssl.create_default_context()
    ctx.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)
    return ctx


def http_json(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "tw-stock-screener", "Accept": "application/json", **(headers or {})})
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=60, context=_ssl()) as r:
                return json.loads(r.read().decode("utf-8-sig"))
        except urllib.error.HTTPError as e:
            if e.code == 402:
                raise QuotaError() from None
            if 400 <= e.code < 500 and e.code != 429:
                raise Refused(f"HTTP {e.code} {_msg(e)}") from None
            err = e
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError, ValueError) as e:
            err = e
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"連線失敗:{url.split('?')[0]}({err})")


def finmind(dataset, code, start):
    token = os.environ.get("FINMIND_TOKEN", "").strip()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    q = {"dataset": dataset, "start_date": start}
    if code:
        q["data_id"] = code
    url = FINMIND + "?" + urllib.parse.urlencode(q)
    while True:
        try:
            r = http_json(url, headers)
            if r.get("status") == 402:
                raise QuotaError()
            return r.get("data", [])
        except Refused as e:
            raise Refused(f"FinMind 拒絕 {dataset}({code or '全市場'}):{e}") from None
        except QuotaError:
            log("  FinMind 本小時額度用完,10 分鐘後繼續…")
            time.sleep(600)


# ---------- 解析 ----------
def num(x):
    try:
        return float(str(x).replace(",", "").replace("+", "").strip())
    except ValueError:
        return None


def roc_date(s):
    s = str(s).replace("/", "").strip()
    y = int(s[:-4])
    return f"{y + 1911 if y < 1911 else y}-{s[-4:-2]}-{s[-2:]}"


def load_market():
    """回傳 (交易日, {代號: 當日資料}, 上市是否不完整)。只留有公司基本資料的普通股。"""
    comp = {}
    for r in http_json(f"{TWSE}/opendata/t187ap03_L"):
        comp[r["公司代號"].strip()] = ("上市", r["公司簡稱"].strip(), r["產業別"].strip())
    for r in http_json(f"{TPEX}/mopsfin_t187ap03_O"):
        comp[r["SecuritiesCompanyCode"].strip()] = ("上櫃", r["CompanyAbbreviation"].strip(), r["SecuritiesIndustryCode"].strip())

    rows, dates = {}, {}
    specs = [
        ("上市", f"{TWSE}/exchangeReport/STOCK_DAY_ALL", "Code", "ClosingPrice", "TradeVolume", "TradeValue", "OpeningPrice"),
        ("上櫃", f"{TPEX}/tpex_mainboard_daily_close_quotes", "SecuritiesCompanyCode", "Close", "TradingShares", "TransactionAmount", "Open"),
    ]
    for market, url, kc, kp, kv, ka, ko in specs:
        for r in http_json(url):
            code = str(r[kc]).strip()
            if code not in comp or comp[code][0] != market:
                continue
            dates[market] = max(dates.get(market, ""), roc_date(r["Date"]))
            close = num(r[kp])
            if not close:
                continue
            rows[code] = dict(market=market, name=comp[code][1],
                              industry=INDUSTRY.get(comp[code][2].zfill(2), "其他"),
                              close=close, change=num(r["Change"]), open=num(r.get(ko)) or None,
                              vol=num(r[kv]) or 0, amount=num(r[ka]) or 0)
    if len(dates) < 2 or dates["上市"] > dates["上櫃"]:
        raise NotReady(f"上市與上櫃的資料日期不一致:{dates}")
    today = dates["上櫃"]
    if dates["上市"] == today:
        return today, rows, False
    # 證交所 OpenAPI 的收盤行情通常隔天早上才更新;當晚先用 FinMind 逐檔補,清晨再由官方資料補齊
    log(f"證交所開放資料還停在 {dates['上市']},改用 FinMind 補上市股票 {today} 的行情")
    return today, twse_from_finmind(today, rows), True


def twse_from_finmind(today, rows):
    cached = set(json.loads(CACHE.read_text())) if CACHE.exists() else set()
    old = {c: r for c, r in rows.items() if r["market"] == "上市"}
    want = sorted((c for c, r in old.items() if c in cached or r["amount"] >= MIN_TODAY_AMOUNT), key=lambda c: -old[c]["amount"])
    st = json.loads(TWSE_DAY.read_text()) if TWSE_DAY.exists() else {}
    if st.get("date") != today:
        st = dict(date=today, px={})
    todo = [c for c in want if c not in st["px"]]
    log(f"需要補行情:{len(todo)} 檔")
    try:
        for i, c in enumerate(todo, 1):
            r = [x for x in finmind("TaiwanStockPrice", c, today) if x["date"] == today and x["close"] > 0]
            if i == 20 and not st["px"] and not r:
                raise NotReady(f"FinMind 也還沒有 {today} 的上市行情")
            if r:
                st["px"][c] = [r[0]["close"], r[0]["spread"], r[0]["Trading_Volume"], r[0]["Trading_money"], r[0].get("open")]
            if i % 100 == 0:
                log(f"  {i}/{len(todo)}")
    finally:
        TWSE_DAY.parent.mkdir(exist_ok=True)
        TWSE_DAY.write_text(json.dumps(st, separators=(",", ":")))
    out = {c: r for c, r in rows.items() if r["market"] != "上市"}
    for c, (close, chg, vol, amt, *op) in st["px"].items():
        if c in old:
            out[c] = dict(old[c], close=float(close), change=float(chg), vol=float(vol), amount=float(amt),
                          open=(op or [None])[0] or None)
    return out


def wait_market():
    """證交所的開放資料有時比櫃買中心晚幾小時更新,最多等 WAIT_MIN 分鐘。"""
    end = time.time() + 60 * float(os.environ.get("WAIT_MIN", "0"))
    while True:
        try:
            return load_market()
        except NotReady as e:
            if time.time() > end:
                sys.exit(f"{e}。網站保留前一次的結果,下一次排程會再試")
            log(f"{e},15 分鐘後再試")
            time.sleep(900)


def load_disposition(today):
    """處置中的股票代號;任一市場讀不到就回傳 None(網頁會標示未提供)。"""
    out = set()
    try:
        for url in (f"{TWSE}/announcement/punish", f"{TPEX}/tpex_disposal_information"):
            data = http_json(url)
            if data and not any(r.get("Code") or r.get("SecuritiesCompanyCode") for r in data):
                raise RuntimeError("欄位名稱不符")
            for r in data:
                code = str(r.get("Code") or r.get("SecuritiesCompanyCode") or "").strip()
                period = str(r.get("DispositionPeriod") or "")
                ends = [p for p in period.replace("～", "~").split("~") if p.strip()]
                try:
                    if ends and roc_date(ends[-1]) < today:
                        continue
                except ValueError:
                    pass
                if code:
                    out.add(code)
        return out
    except Exception as e:
        log("處置股名單讀取失敗,略過:", e)
        return None


# ---------- 價格快取 ----------
EVENTS = {   # 資料集: (變動前價格欄位, 變動後參考價欄位, 是否同時改變股數)
    "TaiwanStockDividendResult": ("before_price", "after_price", False),
    "TaiwanStockCapitalReductionReferencePrice": ("ClosingPriceonTheLastTradingDay", "PostReductionReferencePrice", True),
    "TaiwanStockSplitPrice": ("before_price", "after_price", True),
    "TaiwanStockParValueChange": ("before_close", "after_ref_close", True),
}


NO_DATA_ID = {"TaiwanStockParValueChange"}   # 這個資料集只能一次抓全市場
_whole = {}


def event_rows(dataset, code, start):
    if dataset not in NO_DATA_ID:
        return finmind(dataset, code, start)
    if dataset not in _whole:
        _whole[dataset] = finmind(dataset, None, start)
    return _whole[dataset]


def jumpy(c):
    """還原後仍有單日超過 25% 的跳動(第一次修正重複還原時,用來找出要重抓的股票)。"""
    return any(abs(b / a - 1) > 0.25 for a, b in zip(c, c[1:]))


def apply_events(dataset, code, start, d, c, v):
    """把事件日之前的股價乘上 參考價/前收盤價,成為還原股價。

    同一次分割可能同時出現在「分割」與「面額變更」,所以減資、分割類事件只在能讓股價更連續時才套用。"""
    kb, ka, shares = EVENTS[dataset]
    for r in event_rows(dataset, code, start):
        if str(r.get("stock_id", code)) != code:
            continue
        before, after = num(r.get(kb)), num(r.get(ka))
        if not before or not after:
            continue
        f = after / before
        n = sum(day < r["date"] for day in d)      # 事件日之前有幾天
        if n == 0:
            continue
        if shares:
            if n == len(d):                        # 今天才分割:由呼叫端用今日參考價對齊
                continue
            gap = math.log(c[n] / c[n - 1])
            if abs(gap - math.log(f)) >= abs(gap):
                continue
        for i in range(n):
            c[i] *= f
            if shares:
                v[i] /= f


def fetch_prices(code, row, today):
    """抓原始股價並還原權值,最後一天以交易所公布的收盤價為準。"""
    start = (dt.date.fromisoformat(today) - dt.timedelta(days=HISTORY_DAYS)).isoformat()
    data = [r for r in finmind("TaiwanStockPrice", code, start) if r["close"] > 0 and r["date"] < today]
    if not data:
        return None
    d = [r["date"] for r in data]
    c = [float(r["close"]) for r in data]
    v = [float(r["Trading_Volume"]) for r in data]
    if len(d) >= MA:             # 太新的股票算不出 200MA,不必花額度查事件
        apply_events("TaiwanStockDividendResult", code, start, d, c, v)
        # 台股單日漲跌幅上限 10%;還有更大的跳動,才去查減資、分割、面額變更
        if any(abs(b / a - 1) > 0.105 for a, b in zip(c[5:], c[6:])):
            for ds in list(EVENTS)[1:]:
                apply_events(ds, code, start, d, c, v)
    if row["change"] is not None:    # 對齊今日參考價(今天剛好除權息時會自動還原)
        k = (row["close"] - row["change"]) / c[-1]
        c = [x * k for x in c]
        if not 0.8 < k < 1.25:       # 今天剛好分割或減資,股數也要換算
            v = [x / k for x in v]
    d.append(today); c.append(row["close"]); v.append(row["vol"])
    return dict(d=d, c=[round(x, 4) for x in c], v=v)


def preflight(today):
    """先用一檔確認每個資料集都能用,避免大量錯誤請求害 IP 被封鎖。"""
    start = (dt.date.fromisoformat(today) - dt.timedelta(days=HISTORY_DAYS)).isoformat()
    for ds in ["TaiwanStockPrice", "TaiwanStockInstitutionalInvestorsBuySell",
               "TaiwanStockMarginPurchaseShortSale", *EVENTS]:
        r = event_rows(ds, "2330", start)
        log(f"  {ds}:可用({len(r)} 筆)")


def update_prices(cache, rows, today):
    days = [r["date"] for r in finmind("TaiwanStockTradingDate", None, "2020-01-01") if r["date"] < today]
    prev = max(days) if days else None
    todo = []
    mark = CACHE.parent / "split_fix"
    fix = not mark.exists()
    for code, row in rows.items():
        s = cache.get(code)
        if fix and s and jumpy(s["c"]):
            todo.append(code)
            continue
        if s is None:
            if row["amount"] >= MIN_TODAY_AMOUNT:
                todo.append(code)
            continue
        if s["d"][-1] == today:
            # 前一晚用 FinMind 補的行情,隔天以官方參考價再核對一次;不符代表當天除權息,重抓還原股價
            if row["change"] is not None and len(s["c"]) > 1 and abs(row["close"] - row["change"] - s["c"][-2]) > 0.011:
                todo.append(code)
            continue
        # 今日收盤 - 漲跌 = 參考價;與昨收不同代表除權息、減資或分割,要重抓還原股價
        ok = (s["d"][-1] == prev and row["change"] is not None
              and abs(row["close"] - row["change"] - s["c"][-1]) < 0.011)
        if ok:
            s["d"].append(today); s["c"].append(row["close"]); s["v"].append(row["vol"])
            for k in "dcv":
                s[k] = s[k][-(HISTORY_DAYS * 7 // 10):]
        else:
            todo.append(code)
    todo.sort(key=lambda x: -rows[x]["amount"])
    log(f"需要重抓股價:{len(todo)} 檔")
    for i, code in enumerate(todo, 1):
        try:
            s = fetch_prices(code, rows[code], today)
            if s:
                cache[code] = s
            else:
                cache.pop(code, None)
        except RuntimeError as e:
            log(f"  {code} 略過:{e}")
            cache.pop(code, None)
        if i % 50 == 0:
            log(f"  {i}/{len(todo)}")
            save_cache(cache)
    save_cache(cache)
    mark.write_text("")


def save_cache(cache):
    CACHE.parent.mkdir(exist_ok=True)
    tmp = CACHE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, separators=(",", ":")))
    tmp.replace(CACHE)


# ---------- 指標 ----------
def tech(s, open_ratio=None):
    c, v = s["c"], s["v"]
    n = len(c)
    if n < MA + SPARK:
        return None
    ma, run = [None] * n, sum(c[:MA])
    ma[MA - 1] = run / MA
    for i in range(MA, n):
        run += c[i] - c[i - MA]
        ma[i] = run / MA
    above = 0
    while above < n - MA and c[n - 1 - above] > ma[n - 1 - above]:
        above += 1

    def vr(i):
        base = sum(v[i - 20:i]) / 20
        return v[i] / base if base else 0

    last = n - 1
    amt20 = sum(c[i] * v[i] for i in range(n - 20, n)) / 20
    r = dict(
        ma200=round(ma[last], 2),
        bias=round((c[last] / ma[last] - 1) * 100, 2),
        slope=round((ma[last] / ma[last - 20] - 1) * 100, 2),
        above=above,
        vr=round(vr(last), 2),
        chg5=round((c[last] / c[last - 5] - 1) * 100, 2),
        amt20=round(amt20),
        spark=[round((c[i] / ma[i] - 1) * 100, 1) for i in range(n - SPARK, n)],
    )
    # 近 5 天內創一年新高(收盤高於之前 240 天的最高收盤)的日子與當天量能倍數
    r["hi"] = [[a, round(vr(last - a), 2)] for a in range(5) if last - a >= 240 and c[last - a] > max(c[last - a - 240:last - a])]
    r["hi_gap"] = round((c[last] / max(c[-240:]) - 1) * 100, 1) if n >= 240 else None
    # 當天是紅 K,而且收盤突破之前 10 / 20 / 40 / 60 天的收盤區間:記下 [天數, 區間高低差 %]
    if open_ratio and 1 / open_ratio - 1 >= .01:
        r["body"] = round((1 / open_ratio - 1) * 100, 1)
        r["box"] = [[k, round((max(w) / min(w) - 1) * 100, 1)] for k in (10, 20, 40, 60) if c[last] > max(w := c[last - k:last])]
        r["b60"] = round((c[last - 1] * 60 / sum(c[last - 60:last]) - 1) * 100, 1)     # 起漲前一天離 60MA 幾 %
    if 0 < above <= MAX_ABOVE_DAYS:
        b = n - above                    # 突破日
        r["break_date"] = s["d"][b]
        r["break_vr"] = round(vr(b), 2)
        r["vrs"] = [round(vr(i), 2) for i in range(last, max(b, last - 5) - 1, -1)]     # 今天往前到突破日(最多 6 天)的量能倍數
        r["bias0"] = round((c[last - 1] / ma[last - 1] - 1) * 100, 1)                     # 前一天離 200MA 幾 %
        j = [i for i in range(max(MA - 1, b - 20), b)]
        r["below20"] = sum(c[i] <= ma[i] for i in j)   # 突破前 20 日有幾天在線下
        r["type"] = "break"
    elif above == 0 and r["bias"] >= NEAR_PCT:
        r["type"] = "near"
    else:
        r["type"] = "other"
        r["above"] = above or 99     # 不是剛突破;99 讓盤中程式不會誤判成近日突破
    return r


def fundamentals():
    """月營收 {代號: {"YYYY-MM": 元}} 與估值 {代號: [本益比, 淨值比, 殖利率]}。歷史營收第一次由研究資料帶入,之後每天用官方開放資料更新。"""
    rev = json.loads(REV.read_text()) if REV.exists() else {}
    if not rev:
        for f in (ROOT / "cache_research" / "rev").glob("*.json"):
            rev[f.stem] = {f"{y}-{m:02d}": v for y, m, v in json.loads(f.read_text())[-30:]}
    same = diff = new = 0
    for url in (f"{TWSE}/opendata/t187ap05_L", f"{TPEX}/mopsfin_t187ap05_O"):
        try:
            for r in http_json(url):
                ym, code = str(r["資料年月"]).strip(), r["公司代號"].strip()
                y, m = int(ym[:-2]) + 1911, ym[-2:]
                h = rev.setdefault(code, {})
                for k, col in ((f"{y}-{m}", "營業收入-當月營收"), (f"{y - 1}-{m}", "營業收入-去年當月營收")):
                    v = num(r[col])
                    if v is None:
                        continue
                    v *= 1000                                    # 官方單位是千元
                    if h.get(k):
                        same, diff = (same + 1, diff) if abs(v / h[k] - 1) < .02 else (same, diff + 1)
                    else:
                        new += 1
                    h[k] = v
        except (Refused, RuntimeError, KeyError, ValueError) as e:
            log(f"月營收讀取失敗,沿用已有資料:{type(e).__name__} {e}")
    log(f"月營收 {len(rev)} 檔;與既有資料相符 {same} 筆、不符 {diff} 筆、新增 {new} 筆")
    if rev:
        REV.parent.mkdir(exist_ok=True)
        REV.write_text(json.dumps({c: dict(sorted(h.items())[-30:]) for c, h in rev.items()}, separators=(",", ":")))
    per = json.loads(PER.read_text()) if PER.exists() else {}
    for url, kc, cols in ((f"{TWSE}/exchangeReport/BWIBBU_ALL", "Code", ("PEratio", "PBratio", "DividendYield")),
                          (f"{TPEX}/tpex_mainboard_peratio_analysis", "SecuritiesCompanyCode", ("PriceEarningRatio", "PriceBookRatio", "YieldRatio"))):
        try:
            for r in http_json(url):
                per[str(r[kc]).strip()] = [num(r[k]) or 0 for k in cols]
        except (Refused, RuntimeError, KeyError) as e:
            log(f"估值讀取失敗,沿用前一次:{type(e).__name__} {e}")
    if per:
        PER.parent.mkdir(exist_ok=True)
        PER.write_text(json.dumps(per, separators=(",", ":")))
    log(f"估值 {len(per)} 檔")
    return rev, per


WHO = {"Foreign_Investor": "f", "Investment_Trust": "t", "Dealer_self": "d", "Dealer_Hedging": "d", "Dealer": "d"}


def revenue_yoy(rev, today):
    """最新可用月營收的年增率 %。和回測相同:次月 11 日起才使用,超過約兩個月沒有更新就不用。"""
    y, m, d = map(int, today.split("-"))
    k = y * 12 + m - 1 - (1 if d >= 11 else 2)
    out = {}
    for c, h in rev.items():
        for j in (k, k - 1):
            now, base = h.get(f"{j // 12}-{j % 12 + 1:02d}"), h.get(f"{j // 12 - 1}-{j % 12 + 1:02d}")
            if now is not None and base and base > 0:
                out[c] = round((now / base - 1) * 100, 1)
                break
    return out


def fetch_chips(all_codes, margin_codes, today):
    """法人:所有有歷史股價的股票;融資:只查候選股。同一天重跑時沿用已抓到的資料。"""
    tpe = dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))
    final = tpe.date().isoformat() > today or tpe.hour >= 21    # 晚上 9 點後法人、融資才都公布
    st = json.loads(CHIPS.read_text()) if CHIPS.exists() else {}
    if st.get("today") != today or not st.get("final"):
        st = dict(today=today, final=final, inst={}, margin={})
    start = (dt.date.fromisoformat(today) - dt.timedelta(days=75)).isoformat()
    # 晚上 9 點前,當天的籌碼可能只公布一部分股票,一律先不用,避免連買天數算錯
    usable = lambda d: d < today or (final and d == today)

    def save():
        CHIPS.parent.mkdir(exist_ok=True)
        tmp = CHIPS.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, separators=(",", ":")))
        tmp.replace(CHIPS)

    jobs = [("inst", c) for c in all_codes if c not in st["inst"]] + [("margin", c) for c in margin_codes if c not in st["margin"]]
    log(f"需要查籌碼:{len(jobs)} 次")
    try:
        for i, (kind, code) in enumerate(jobs, 1):
            try:
                if kind == "inst":
                    net = {}            # 日期: {f 外資, t 投信, d 自營商, x 三大法人合計} 買賣超股數
                    for r in finmind("TaiwanStockInstitutionalInvestorsBuySell", code, start):
                        if not usable(r["date"]):
                            continue
                        n = net.setdefault(r["date"], dict(f=0, t=0, d=0, x=0))
                        v = r["buy"] - r["sell"]
                        n["x"] += v
                        if r["name"] in WHO:
                            n[WHO[r["name"]]] += v
                    st["inst"][code] = net
                else:
                    st["margin"][code] = sorted([r["date"], r["MarginPurchaseTodayBalance"]] for r in
                                                finmind("TaiwanStockMarginPurchaseShortSale", code, start) if usable(r["date"]))[-8:]
            except RuntimeError as e:
                log(f"  {code} 籌碼略過:{e}")
            if i % 50 == 0:
                log(f"  籌碼 {i}/{len(jobs)}")
                save()
    finally:
        save()
    return st["inst"], st["margin"]


def chips(net, margin, s, inst_date, margin_date):
    """法人原始單位為股,輸出為張。法人沒有交易的日子來源不會列出,視為 0。連續天數為負代表連賣。"""
    out = {}
    if net is not None and inst_date:
        days = [d for d in s["d"] if d <= inst_date][-STREAK_MAX:]
        vol = dict(zip(s["d"], s["v"]))
        zero = dict(f=0, t=0, d=0, x=0)
        for k in "ftdx":
            v = [net.get(d, zero)[k] for d in reversed(days)]
            sign = (v[0] > 0) - (v[0] < 0)
            n = 0
            while sign and n < len(v) and v[n] * sign > 0:
                n += 1
            out[k + "_s"] = n * sign
            for w in (5, 10, 20):
                out[f"{k}{w}"] = round(sum(v[:w]) / 1000)
            if k in "ft":
                v5 = sum(vol[d] for d in days[-5:])
                out[k + "5p"] = round(sum(v[:5]) / v5 * 100, 1) if v5 else 0
        out["t_streak"] = max(0, out["t_s"])
    if margin and len(margin) >= 6 and margin[-1][0] == margin_date and margin[-6][1]:
        out["m5"] = round((margin[-1][1] / margin[-6][1] - 1) * 100, 1)
    return out


# ---------- 全市場分析 ----------
COLS = ["code", "name", "market", "industry", "close", "chg", "amount",
        "r5", "r20", "pre5", "bias", "vr", "lag_r20", "lag_r5", "lag_bias", "lag_vr", "f5p", "t5p", "m5", "amt20",
        "f_s", "t_s", "d_s", "x_s"] + [f"{k}{w}" for w in (5, 10, 20) for k in "ftdx"]


def pct(a, b):
    return round((a / b - 1) * 100, 2) if b else None


def factors(c, v, i):
    """第 i 天收盤當下就能知道的因子。"""
    f = dict(r5=pct(c[i], c[i - 5]), r20=pct(c[i], c[i - 20]), bias=None, vr=None)
    if i >= MA - 1:
        f["bias"] = pct(c[i], sum(c[i - MA + 1:i + 1]) / MA)
    base = sum(v[i - 24:i - 4]) / 20
    if base:                        # 近 5 日均量 / 再往前 20 日均量
        f["vr"] = round(sum(v[i - 4:i + 1]) / 5 / base, 2)
    return f


def ranks(x):
    order = sorted(range(len(x)), key=x.__getitem__)
    out, i = [0.0] * len(x), 0
    while i < len(x):
        j = i
        while j + 1 < len(x) and x[order[j + 1]] == x[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2
        i = j + 1
    return out


def spearman(x, y):
    a, b = ranks(x), ranks(y)
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    sab = sum((p - ma) * (q - mb) for p, q in zip(a, b))
    sa, sb = sum((p - ma) ** 2 for p in a), sum((q - mb) ** 2 for q in b)
    return sab / (sa * sb) ** .5 if sa and sb else None


def rank_ic(series, dates, periods=24, step=5):
    """每隔 5 個交易日,計算因子排名與『之後 5 日報酬』排名的相關係數。期間互不重疊。"""
    out = []
    for back in range(step * periods, 0, -step):
        if back + MA > len(dates):
            continue
        day, end = dates[-1 - back], dates[-1 - back + step]
        obs = {k: ([], []) for k in ("r5", "r20", "bias", "vr")}
        for s in series:
            i = s["ix"].get(day)
            j = s["ix"].get(end)
            if i is None or j is None or i < 25:
                continue
            fwd = pct(s["c"][j], s["c"][i])
            for k, x in factors(s["c"], s["v"], i).items():
                if x is not None:
                    obs[k][0].append(x); obs[k][1].append(fwd)
        item = {"date": day}
        for k, (x, y) in obs.items():
            r = spearman(x, y) if len(x) >= 50 else None
            item[k] = round(r, 3) if r is not None else None
        out.append(item)
    return out


def write_market(today, rows, cache, chip, inst_date):
    table, series, count = [], [], {}
    for code, row in rows.items():
        base = row["close"] - row["change"] if row["change"] is not None else None
        r = dict(code=code, name=row["name"], market=row["market"], industry=row["industry"],
                 close=row["close"], chg=pct(row["close"], base), amount=round(row["amount"]))
        s = cache.get(code)
        if s and s["d"][-1] == today and len(s["c"]) >= 32:
            c, v, n = s["c"], s["v"], len(s["c"])
            r.update(factors(c, v, n - 1), pre5=pct(c[-2], c[-7]),
                     amt20=round(sum(a * b for a, b in zip(c[-20:], v[-20:])) / 20))
            r.update({"lag_" + k: x for k, x in factors(c, v, n - 6).items()})
            series.append(dict(c=c, v=v, ix={d: i for i, d in enumerate(s["d"])}))
            for d in s["d"]:
                count[d] = count.get(d, 0) + 1
        for k, x in chip.get(code, {}).items():
            r[k] = x
        table.append([r.get(k) for k in COLS])
    dates = sorted(d for d, n in count.items() if n >= len(series) * .5)
    MARKET.write_text(json.dumps(dict(date=today, inst_date=inst_date, cols=COLS, rows=table, history=len(series), ic=rank_ic(series, dates)),
                                 ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    log(f"全市場分析:{len(table)} 檔,有歷史股價 {len(series)} 檔")


def bases(today, live, rows, cache, chip, yoy, ai, bad):
    """最近 10 天收盤高低差 15% 以內、還沒漲遠(高出 60MA 不到 10%)的股票;top 是隔天要突破的價位。"""
    out = []
    for code in live:
        c, v, r = cache[code]["c"], cache[code]["v"], rows[code]
        if len(c) < 61 or (bad and code in bad):
            continue
        w, m60 = c[-10:], sum(c[-60:]) / 60
        vol20 = sum(v[-20:]) / 20
        if max(w) / min(w) - 1 > .15 or c[-1] / m60 - 1 > .10 or vol20 * c[-1] < 3e6:
            continue
        k, y = chip.get(code, {}), yoy.get(code)
        out.append(dict(code=code, name=r["name"], market=r["market"], industry=r["industry"], close=r["close"], top=max(w), low=min(w),
                        range=round((max(w) / min(w) - 1) * 100, 1), b60=round((c[-1] / m60 - 1) * 100, 1), vol20=round(vol20),
                        yoy=None if y is None else round(y, 1), hi_gap=round((c[-1] / max(c[-240:]) - 1) * 100, 1) if len(c) >= 240 else None,
                        f5=k.get("f5"), t5=k.get("t5"), t_streak=k.get("t_s"), ai=ai.get(code)))
    return out


def main():
    today, rows, partial = wait_market()
    log(f"交易日 {today},普通股 {len(rows)} 檔")
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    preflight(today)
    update_prices(cache, rows, today)

    opens = {c: r["open"] / r["close"] for c, r in rows.items() if r.get("open")}
    log(f"有開盤價 {len(opens)} 檔")
    found = {}
    scanned = 0
    for code, row in rows.items():
        s = cache.get(code)
        if not s or s["d"][-1] != today:
            continue
        scanned += 1
        t = tech(s, opens.get(code))
        if t:
            found[code] = t
    log(f"掃描 {scanned} 檔")
    if scanned < 100:
        raise SystemExit(f"只成功掃描 {scanned} 檔,資料可能不完整,不更新網頁")

    rev, per = fundamentals()
    yoy = revenue_yoy(rev, today)
    for c, t in found.items():
        t["yoy"] = yoy.get(c)
    in_list = lambda t: (t["type"] != "other" or t["hi"] or (t.get("body", 0) >= 2 and any(w <= 25 for _, w in t["box"]))
                         or (t["yoy"] is not None and t["yoy"] >= 10 and t["hi_gap"] is not None and t["hi_gap"] >= -15))
    order = [c for c in found if found[c]["amt20"] >= MIN_TODAY_AMOUNT and in_list(found[c])]
    # 融資每檔要查一次,名額優先給創新高、剛突破的
    order.sort(key=lambda c: (not found[c]["hi"], found[c]["type"] != "break", found[c]["type"] != "near", -found[c]["amt20"]))
    log(f"候選 {len(order)} 檔:一年新高 {sum(bool(found[c]['hi']) for c in order)}、"
        f"突破 200MA {sum(found[c]['type'] == 'break' for c in order)}、接近 200MA {sum(found[c]['type'] == 'near' for c in order)}")

    live = sorted((c for c in rows if c in cache and cache[c]["d"][-1] == today), key=lambda c: -rows[c]["amount"])
    inst, margin = fetch_chips(live, order[:MAX_CANDIDATES], today)
    inst_date = max((d for net in inst.values() for d in net), default=None)
    margin_date = max((m[-1][0] for m in margin.values() if m), default=None)
    chip = {c: chips(inst.get(c), margin.get(c), cache[c], inst_date, margin_date) for c in live}
    bad = load_disposition(today)
    ai, ai_info = {}, None
    match = dict(strategies={}, factors={})
    try:                                             # AI 排名和策略名單是附加資訊,失敗不影響選股
        import score
        full = inst_date == today
        X, F = score.build(today, {c: cache[c] for c in live}, inst, rev, per, ("inst", "rev", "per") if full else ("rev", "per"), opens)
        each = None
        if full:
            try:
                ai, ai_info, each = score.rank(X, F)
                log(f"AI 排名 {len(ai)} 檔,模型資料截至 {ai_info}")
            except Exception as e:
                log(f"AI 排名略過:{type(e).__name__} {e}")
        else:
            log("當天法人資料還沒到齊,略過 AI 排名和法人策略")
        match = score.picks(X, F, json.loads((ROOT / "site" / "data" / "research.json").read_text(encoding="utf-8")), each)
        match["trend"] = score.trends(X)
        for k, v in match["strategies"].items():
            log(f"策略 {k}:{v['n']} 檔", [f"{c}{rows[c]['name']} {x}" for c, x in v["top"][:4]])
    except Exception as e:
        log(f"策略名單略過:{type(e).__name__} {e}")

    stocks = []
    for code in order:
        row = rows[code]
        base = row["close"] - row["change"] if row["change"] is not None else None
        item = dict(code=code, name=row["name"], market=row["market"], industry=row["industry"],
                    close=row["close"], chg=round((row["close"] / base - 1) * 100, 2) if base else None,
                    disposed=None if bad is None else code in bad, **found[code])
        item.update({k: x for k, x in chip.get(code, {}).items() if k in ("t_streak", "t5", "f5", "t5p", "f5p", "m5")})
        item["ai"] = ai.get(code)
        item["tr"] = match.get("trend", {}).get(code)
        stocks.append(item)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    write_market(today, rows, cache, chip, inst_date)
    PICKS.write_text(json.dumps(dict(date=today, inst_date=inst_date, ai=ai, disposed=None if bad is None else sorted(set(bad) & set(rows)), **match),
                                ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    base = bases(today, live, rows, cache, chip, yoy, ai, bad)
    BASE.write_text(json.dumps(dict(date=today, inst_date=inst_date, stocks=base), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    jump = [s for s in stocks if s["type"] == "break" and s["bias"] > 10 and s["bias0"] <= 6]
    log(f"剛突破 200MA 就大漲 {len(jump)} 檔:", [f"{s['code']}{s['name']} 高出 {s['bias']}%、前一天 {s['bias0']}%、第 {s['above']} 天、線下 {s['below20']} 天、量 {max([s['break_vr'], *s['vrs']])}" for s in jump[:12]])
    log(f"正在打底 {len(base)} 檔;營收年增 20% 以上 {sum((b['yoy'] or 0) >= 20 for b in base)} 檔、離一年高點 10% 內 {sum(b['hi_gap'] is not None and b['hi_gap'] >= -10 for b in base)} 檔")
    OUT.write_text(json.dumps(dict(
        date=today, inst_date=inst_date, margin_date=margin_date, partial=partial, ai_trained=ai_info, scanned=scanned, total=len(rows),
        generated=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"),
        stocks=stocks), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    log(f"完成:{OUT}({len(stocks)} 檔)")
    log(f"法人資料至 {inst_date},融資至 {margin_date};有法人 {sum('x_s' in c for c in chip.values())} 檔,有融資 {sum('m5' in c for c in chip.values())} 檔")
    log("核對用(代號 名稱 收盤 今日% 偏離200MA% 外資/投信/自營/合計連續天數 5日張數):")
    for c in live[:8]:
        k, r = chip[c], rows[c]
        t = tech(cache[c]) or {}
        log(f"  {c} {r['name']} {r['close']} {pct(r['close'], r['close'] - (r['change'] or 0))} {t.get('bias')} "
            f"{[k.get(w + '_s') for w in 'ftdx']} {[k.get(w + '5') for w in 'ftdx']}")


if __name__ == "__main__":
    try:
        main()
    except Refused as e:
        sys.exit(f"已停止:{e}")
