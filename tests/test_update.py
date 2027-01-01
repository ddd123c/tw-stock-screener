"""用假資料走完整個流程,驗證計算與除權息處理。執行:python tests/test_update.py"""
import datetime as dt, json, os, random, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
import update as u

tmp = Path(tempfile.mkdtemp())
u.CHIPS, u.REV, u.TWSE_DAY = tmp / "cache/c.json", tmp / "cache/r.json", tmp / "cache/t.json"
u.PER = tmp / "cache/per.json"
u.BASE = tmp / "b.json"
u.CACHE, u.OUT, u.MARKET, u.PICKS = tmp / "cache/p.json", tmp / "s.json", tmp / "m.json", tmp / "k.json"
days, d = [], dt.date(2026, 12, 25)
while len(days) < 345:
    if d.weekday() < 5: days.append(d.isoformat())
    d -= dt.timedelta(days=1)
days.reverse()
N = len(days)
rng = random.Random(1)

def series(kind):
    # 長期 100 上下微幅擺動;break=最後 3 天站上並爆量;near=略低於均線;far=遠低於
    c = [100 + 0.3 * ((i % 7) - 3) for i in range(N)]
    v = [1_000_000.0] * N
    if kind == "break":
        for i in range(N - 30, N): c[i] = 98.0
        c[-3:] = [104, 105, 106]; v[-3] = 3_000_000.0
    elif kind == "near": c[-10:] = [98.5] * 10
    else: c[-30:] = [80.0] * 30
    return c, v

data = {str(1100 + i): series(["break", "near", "far"][i % 3]) for i in range(150)}
state = dict(t=N - 1, calls=[], exdiv=None)

def fake(url, headers=None):
    t = state["t"]; roc = lambda s: f"{int(s[:4])-1911}{s[5:7]}{s[8:]}"
    codes = list(data); L, O = codes[:75], codes[75:]
    if "t187ap03_L" in url: return [{"公司代號": c, "公司簡稱": "甲" + c, "產業別": "24"} for c in L]
    if "t187ap03_O" in url: return [{"SecuritiesCompanyCode": c, "CompanyAbbreviation": "乙" + c, "SecuritiesIndustryCode": "8"} for c in O]
    def q(c):
        p, v = data[c]
        prev = p[t-1] - (5 if c == state["exdiv"] else 0)
        close = p[t]
        return close, close - prev, v[t]
    if "STOCK_DAY_ALL" in url:
        return [dict(Date=roc(days[t]), Code=c, OpeningPrice=f"{q(c)[0]*.995:.4f}", ClosingPrice=f"{q(c)[0]:.2f}", Change=f"{q(c)[1]:.4f}", TradeVolume=str(int(q(c)[2])), TradeValue=str(int(q(c)[0]*q(c)[2]))) for c in L] + [dict(Date=roc(days[t]), Code="0050", ClosingPrice="50", Change="0", TradeVolume="1", TradeValue="1")]
    if "daily_close" in url:
        return [dict(Date=roc(days[t]), SecuritiesCompanyCode=c, Close=f"{q(c)[0]:.2f}", Change=f"{q(c)[1]:+.2f} ", TradingShares=f"{int(q(c)[2]):,}", TransactionAmount=str(int(q(c)[0]*q(c)[2]))) for c in O]
    if "punish" in url: return [{"Code": "1100", "DispositionPeriod": "115/12/20~116/01/05"}, {"Code": "1103", "DispositionPeriod": "115/11/01~115/11/14"}]
    if "disposal" in url: return []
    if "t187ap05" in url:
        return [{"資料年月": "11511", "公司代號": c, "營業收入-當月營收": "1,500", "營業收入-去年當月營收": "1000"} for c in (L if url.endswith("_L") else O)]
    if "BWIBBU" in url: return [dict(Code=c, PEratio="12.5", PBratio="1.2", DividendYield="3") for c in L]
    if "peratio" in url: return [dict(SecuritiesCompanyCode=c, PriceEarningRatio="N/A", PriceBookRatio="1.2", YieldRatio="3") for c in O]
    qs = dict(u.urllib.parse.parse_qsl(url.split("?")[1])); ds, c = qs["dataset"], qs.get("data_id")
    state["calls"].append((ds, c))
    if ds == "TaiwanStockTradingDate": return {"status": 200, "data": [{"date": x} for x in days]}
    if ds == "TaiwanStockPrice":
        if c not in data: return {"status": 200, "data": []}
        p, v = data[c]
        # 1103:80 天前 1 拆 2 且 40 天前除息 5%,原始價格不連續;還原後應與 data 一致
        def raw(i):
            x, w = p[i], v[i]
            if c == "1103" and i < N - 40: x /= .95
            if c == "1103" and i < N - 80: x *= 2; w /= 2
            return x, w
        return {"status": 200, "data": [dict(date=days[i], close=raw(i)[0], spread=raw(i)[0] - raw(i - 1)[0] if i else 0, Trading_Volume=raw(i)[1],
                                             Trading_money=raw(i)[0] * raw(i)[1]) for i in range(t + 1) if days[i] >= qs["start_date"]]}
    if ds in u.EVENTS:
        kb, ka, _ = u.EVENTS[ds]
        ev = {"TaiwanStockDividendResult": (N - 40, 100, 95), "TaiwanStockSplitPrice": (N - 80, 200, 100), "TaiwanStockParValueChange": (N - 80, 200, 100)}.get(ds)   # 同一次分割出現在兩份資料
        return {"status": 200, "data": [{"date": days[ev[0]], "stock_id": "1103", kb: ev[1], ka: ev[2]}] if c in (None, "1103") and ev else []}
    if ds.startswith("TaiwanStockInst"):
        r = []
        for k, i in enumerate(range(t - 9, t + 1)):
            if i >= t - 3: r.append(dict(date=days[i], name="Investment_Trust", buy=60000, sell=10000))
            r.append(dict(date=days[i], name="Foreign_Investor", buy=0, sell=20000))
            r.append(dict(date=days[i], name="Dealer_self", buy=5000, sell=0)); r.append(dict(date=days[i], name="Dealer_Hedging", buy=0, sell=1000))
        return {"status": 200, "data": r}
    return {"status": 200, "data": [dict(date=days[i], MarginPurchaseTodayBalance=1000 - (i - t + 9) * 10) for i in range(t - 9, t + 1)]}

# 傳輸中斷要自動重試
import http.client, io
tries, real_open, real_sleep = [], u.urllib.request.urlopen, u.time.sleep
class Cut(io.BytesIO):
    def read(self, *a):
        if len(tries) < 3: raise http.client.IncompleteRead(b"x", 9)
        return b'[1]'
u.urllib.request.urlopen = lambda *a, **k: (tries.append(1), Cut())[1]
u.time.sleep = lambda s: None
assert u.http_json("https://example.com") == [1] and len(tries) == 3
u.urllib.request.urlopen, u.time.sleep = real_open, real_sleep

u.http_json = fake
state["t"] = N - 2; u.main()
out = json.loads(u.OUT.read_text()); by = {s["code"]: s for s in out["stocks"]}
assert out["date"] == days[N-2] and out["scanned"] == 150 and len(by) == 100
assert by["1100"]["above"] == 2 and by["1100"]["break_vr"] == 3.0 and len(by["1100"]["vrs"]) == 2 and by["1100"]["vrs"][1] == 3.0 and "bias0" in by["1100"]

state.update(t=N - 1, calls=[], exdiv="1102"); u.main()
out = json.loads(u.OUT.read_text()); by = {s["code"]: s for s in out["stocks"]}
b = by["1100"]
ref = data["1100"][0]
assert b["above"] == 3 and b["break_date"] == days[-3] and b["break_vr"] == 3.0
assert b["ma200"] == round(sum(ref[-200:]) / 200, 2), b["ma200"]
assert abs(b["bias"] - (106 / (sum(ref[-200:]) / 200) - 1) * 100) < .01
assert b["below20"] == 20 and b["t_streak"] == 4 and b["t5"] == 200 and b["f5"] == -100
assert b["t5p"] == round(200_000 / 7_000_000 * 100, 1) and b["m5"] == round((910 / 960 - 1) * 100, 1)
assert b["disposed"] is True and by["1103"]["disposed"] is False
assert by["1101"]["type"] == "near" and "1102" not in by and by["1175"]["industry"] == "玻璃陶瓷"
refetched = [c for ds, c in state["calls"] if ds == "TaiwanStockPrice" and c != "2330"]
assert refetched == ["1102"], refetched   # 只有除權息的那檔重抓
for k in ("ma200", "bias", "above", "break_vr", "amt20"):   # 還原後與沒有事件的 1100 相同
    assert abs(by["1103"][k] - b[k]) < .02 * (1 if k != "amt20" else 1e6), (k, by["1103"][k], b[k])

ds = [d for d, c in state["calls"]]
assert ds.count("TaiwanStockInstitutionalInvestorsBuySell") == 151 and ds.count("TaiwanStockMarginPurchaseShortSale") == 101   # 含 1 次事前檢查
bs = json.loads(u.BASE.read_text()); assert bs["date"] == json.loads(u.OUT.read_text())["date"] and bs["stocks"]
for x in bs["stocks"]: assert x["low"] <= x["close"] <= x["top"] and x["range"] <= 15 and x["b60"] <= 10 and x["code"] != "1100"      # 1100 是處置股
m = json.loads(u.MARKET.read_text()); row = dict(zip(m["cols"], m["rows"][0]))
assert len(m["rows"]) == 150 and m["history"] == 150 and len(m["ic"]) == 24
assert (row["t_s"], row["f_s"], row["d_s"]) == (4, -10, 10) and (row["t5"], row["f5"], row["d5"], row["x5"]) == (200, -100, 20, 120)
assert row["x_s"] == 4 and row["f10"] == -200 and row["d20"] == 40, row
state["calls"] = []; u.main(); assert len(state["calls"]) < 12, len(state["calls"])   # 同一天重跑不重抓
c = ref; assert row["r5"] == round((c[-1] / c[-6] - 1) * 100, 2) and row["pre5"] == round((c[-2] / c[-7] - 1) * 100, 2)
assert row["lag_r5"] == round((c[-6] / c[-11] - 1) * 100, 2) and row["f5p"] is not None and row["amt20"] == by["1100"]["amt20"]
assert u.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == 1 and u.spearman([1, 2, 3], [3, 2, 1]) == -1
assert b["yoy"] == 50.0 and b["hi"][0] == [0, by["1100"]["vr"]] and b["hi"][-1] == [2, 3.0] and b["hi_gap"] == 0 and by["1101"]["hi"] == []
assert json.loads(u.REV.read_text())["1100"] == {"2024-11": 1e6, "2025-11": 1.5e6} or json.loads(u.REV.read_text())["1100"]["2026-11"] == 1.5e6
# 估值來源連不上時沿用前一次
_h, _p = u.http_json, json.loads(u.PER.read_text())
assert _p
def _down(url): raise RuntimeError("down")
u.http_json = _down
assert u.fundamentals()[1] == _p
u.http_json = _h
# 月營收 11 日才啟用
h = {"1": {"2025-10": 100, "2026-10": 110, "2025-11": 100, "2026-11": 150}}
assert u.revenue_yoy(h, "2026-12-10")["1"] == 10 and u.revenue_yoy(h, "2026-12-11")["1"] == 50 and u.revenue_yoy(h, "2027-01-05")["1"] == 50
assert u.revenue_yoy(h, "2027-03-20") == {}
# 用「只看當時已知資料」檢查:改動未來價格不能影響因子
x = list(c); a = u.factors(x, data["1100"][1], N - 6); x[-1] *= 9; assert a == u.factors(x, data["1100"][1], N - 6)

# 晚上 9 點前更新:當天籌碼不能使用
real = u.dt
class Early(real.datetime):
    @classmethod
    def now(cls, tz=None): return cls(2026, 12, 25, 18, 0, tzinfo=tz)
import types
u.dt = types.SimpleNamespace(datetime=Early, date=real.date, timedelta=real.timedelta, timezone=real.timezone)
u.CHIPS.unlink(); u.main(); e = json.loads(u.OUT.read_text()); assert e["date"] == days[-1] and e["inst_date"] == days[-2] == e["margin_date"]
u.dt = real

# 證交所官方行情落後一天:改用 FinMind 補,結果要和官方資料相同;隔天官方更新後恢復完整
full = u.wait_market(); assert full[2] is False
def late(url, headers=None):
    r = fake(url)
    if "STOCK_DAY_ALL" in url: r = [dict(x, Date="1151224", ClosingPrice="1", Change="0") for x in r]
    return r
u.http_json = late; state["calls"] = []
day, rows, partial = u.wait_market()
assert (day, partial) == (days[-1], True) and len(rows) == 150
for c in rows:
    if c != "1102": assert abs(rows[c]["close"] - full[1][c]["close"]) < .006 and abs(rows[c]["change"] - full[1][c]["change"]) < .006, c
assert sum(ds == "TaiwanStockPrice" for ds, c in state["calls"]) == 75
state["calls"] = []; u.wait_market(); assert not state["calls"]        # 補過的不重抓
u.http_json = fake
k = json.loads(u.CACHE.read_text()); k["1102"]["c"] = [x + 5 for x in k["1102"]["c"][:-1]] + k["1102"]["c"][-1:]   # 當晚漏掉除息
state["calls"] = []; u.update_prices(k, full[1], days[-1])
assert [c for ds, c in state["calls"] if ds == "TaiwanStockPrice"] == ["1102"]
state["calls"] = []; u.update_prices(k, full[1], days[-1]); assert not [c for ds, c in state["calls"] if ds == "TaiwanStockPrice"]

# 上櫃資料較舊:等待,時間到就停止
import time as _t
slept = []
def otc_late(url, headers=None):
    r = fake(url)
    return [dict(x, Date="1151224") for x in r] if "daily_close" in url and len(slept) < 2 else r
u.http_json, sl, u.time.sleep = otc_late, _t.sleep, slept.append
os.environ["WAIT_MIN"] = "60"; assert u.wait_market()[0] == days[-1] and slept == [900, 900]
os.environ["WAIT_MIN"] = "0"; slept.clear()
try: u.wait_market(); raise AssertionError
except SystemExit: pass
u.time.sleep, u.http_json = sl, fake

# 被拒絕時必須立刻停止,不能逐檔重試
n = [0]
def refuse(url, headers=None):
    if "finmind" in url: n[0] += 1; raise u.Refused("HTTP 400 level")
    return fake(url)
u.http_json = refuse
try: u.main(); raise SystemExit("應該要停止")
except u.Refused: assert n[0] == 1
# 第一次執行新版時,重抓被重複還原的股票,而且只重抓那一檔
u.http_json = fake; k = json.loads(u.CACHE.read_text()); good = list(k["1103"]["c"])
k["1103"]["c"] = [x / 2 for x in good[:-80]] + good[-80:]; (u.CACHE.parent / "split_fix").unlink()
state["calls"] = []; u.update_prices(k, u.wait_market()[1], days[-1])
assert [c for ds, c in state["calls"] if ds == "TaiwanStockPrice"] == ["1103"] and max(abs(a - b) for a, b in zip(k["1103"]["c"], good)) < .01
print("全部通過")
