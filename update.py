"""台股 200MA 突破選股:抓盤後資料、計算指標,輸出 site/data/screen.json。

資料來源
  證交所 / 櫃買中心 OpenAPI(政府開放資料):當日收盤、公司產業別、處置股
  FinMind(免費會員,限非商業用途):歷史股價、除權息、三大法人、融資
  還原股價由程式用除權息、減資、分割的參考價自行計算
只用 Python 標準函式庫,不需要安裝套件。
"""
import datetime as dt
import json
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
OUT = ROOT / "site" / "data" / "screen.json"
MARKET = ROOT / "site" / "data" / "market.json"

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
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60, context=_ssl()) as r:
                return json.loads(r.read().decode("utf-8-sig"))
        except urllib.error.HTTPError as e:
            if e.code == 402:
                raise QuotaError() from None
            if 400 <= e.code < 500 and e.code != 429:
                raise Refused(f"HTTP {e.code} {_msg(e)}") from None
            err = e
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as e:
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
    """回傳 (交易日, {代號: 當日資料})。只留有公司基本資料的普通股。"""
    comp = {}
    for r in http_json(f"{TWSE}/opendata/t187ap03_L"):
        comp[r["公司代號"].strip()] = ("上市", r["公司簡稱"].strip(), r["產業別"].strip())
    for r in http_json(f"{TPEX}/mopsfin_t187ap03_O"):
        comp[r["SecuritiesCompanyCode"].strip()] = ("上櫃", r["CompanyAbbreviation"].strip(), r["SecuritiesIndustryCode"].strip())

    rows, dates = {}, {}
    specs = [
        ("上市", f"{TWSE}/exchangeReport/STOCK_DAY_ALL", "Code", "ClosingPrice", "TradeVolume", "TradeValue"),
        ("上櫃", f"{TPEX}/tpex_mainboard_daily_close_quotes", "SecuritiesCompanyCode", "Close", "TradingShares", "TransactionAmount"),
    ]
    for market, url, kc, kp, kv, ka in specs:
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
                              close=close, change=num(r["Change"]),
                              vol=num(r[kv]) or 0, amount=num(r[ka]) or 0)
    if len(dates) < 2 or len(set(dates.values())) != 1:
        raise NotReady(f"上市與上櫃的資料日期不一致:{dates}")
    return dates["上市"], rows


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


def apply_events(dataset, code, start, d, c, v):
    """把事件日之前的股價乘上 參考價/前收盤價,成為還原股價。"""
    kb, ka, shares = EVENTS[dataset]
    for r in event_rows(dataset, code, start):
        if str(r.get("stock_id", code)) != code:
            continue
        before, after = num(r.get(kb)), num(r.get(ka))
        if not before or not after:
            continue
        f = after / before
        for i, day in enumerate(d):
            if day >= r["date"]:
                break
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
    for code, row in rows.items():
        s = cache.get(code)
        if s is None:
            if row["amount"] >= MIN_TODAY_AMOUNT:
                todo.append(code)
            continue
        if s["d"][-1] == today:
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


def save_cache(cache):
    CACHE.parent.mkdir(exist_ok=True)
    tmp = CACHE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, separators=(",", ":")))
    tmp.replace(CACHE)


# ---------- 指標 ----------
def tech(s):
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
    if 0 < above <= MAX_ABOVE_DAYS:
        b = n - above                    # 突破日
        r["break_date"] = s["d"][b]
        r["break_vr"] = round(vr(b), 2)
        j = [i for i in range(max(MA - 1, b - 20), b)]
        r["below20"] = sum(c[i] <= ma[i] for i in j)   # 突破前 20 日有幾天在線下
        r["type"] = "break"
    elif above == 0 and r["bias"] >= NEAR_PCT:
        r["type"] = "near"
    else:
        return None
    return r


WHO = {"Foreign_Investor": "f", "Investment_Trust": "t", "Dealer_self": "d", "Dealer_Hedging": "d", "Dealer": "d"}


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


def main():
    today, rows = wait_market()
    log(f"交易日 {today},普通股 {len(rows)} 檔")
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    preflight(today)
    update_prices(cache, rows, today)

    found = {}
    scanned = 0
    for code, row in rows.items():
        s = cache.get(code)
        if not s or s["d"][-1] != today:
            continue
        scanned += 1
        t = tech(s)
        if t:
            found[code] = t
    # 突破的優先,其次成交金額大的
    order = sorted(found, key=lambda c: (found[c]["type"] != "break", -found[c]["amt20"]))[:MAX_CANDIDATES]
    log(f"掃描 {scanned} 檔,候選 {len(found)} 檔,列入 {len(order)} 檔")
    if scanned < 100:
        raise SystemExit(f"只成功掃描 {scanned} 檔,資料可能不完整,不更新網頁")

    live = sorted((c for c in rows if c in cache and cache[c]["d"][-1] == today), key=lambda c: -rows[c]["amount"])
    inst, margin = fetch_chips(live, order, today)
    inst_date = max((d for net in inst.values() for d in net), default=None)
    margin_date = max((m[-1][0] for m in margin.values() if m), default=None)
    chip = {c: chips(inst.get(c), margin.get(c), cache[c], inst_date, margin_date) for c in live}
    bad = load_disposition(today)

    stocks = []
    for code in order:
        row = rows[code]
        base = row["close"] - row["change"] if row["change"] is not None else None
        item = dict(code=code, name=row["name"], market=row["market"], industry=row["industry"],
                    close=row["close"], chg=round((row["close"] / base - 1) * 100, 2) if base else None,
                    disposed=None if bad is None else code in bad, **found[code])
        item.update({k: x for k, x in chip.get(code, {}).items() if k in ("t_streak", "t5", "f5", "t5p", "f5p", "m5")})
        stocks.append(item)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    write_market(today, rows, cache, chip, inst_date)
    OUT.write_text(json.dumps(dict(
        date=today, inst_date=inst_date, margin_date=margin_date, scanned=scanned, total=len(rows),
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
