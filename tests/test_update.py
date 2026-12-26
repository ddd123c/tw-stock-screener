"""用假資料走完整個流程,驗證計算與除權息處理。執行:python tests/test_update.py"""
import datetime as dt, json, os, random, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
import update as u

tmp = Path(tempfile.mkdtemp())
u.CACHE, u.OUT = tmp / "cache/p.json", tmp / "s.json"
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
        return [dict(Date=roc(days[t]), Code=c, ClosingPrice=f"{q(c)[0]:.2f}", Change=f"{q(c)[1]:.4f}", TradeVolume=str(int(q(c)[2])), TradeValue=str(int(q(c)[0]*q(c)[2]))) for c in L] + [dict(Date=roc(days[t]), Code="0050", ClosingPrice="50", Change="0", TradeVolume="1", TradeValue="1")]
    if "daily_close" in url:
        return [dict(Date=roc(days[t]), SecuritiesCompanyCode=c, Close=f"{q(c)[0]:.2f}", Change=f"{q(c)[1]:+.2f} ", TradingShares=f"{int(q(c)[2]):,}", TransactionAmount=str(int(q(c)[0]*q(c)[2]))) for c in O]
    if "punish" in url: return [{"Code": "1100", "DispositionPeriod": "115/12/20~116/01/05"}, {"Code": "1103", "DispositionPeriod": "115/11/01~115/11/14"}]
    if "disposal" in url: return []
    qs = dict(u.urllib.parse.parse_qsl(url.split("?")[1])); ds, c = qs["dataset"], qs.get("data_id")
    state["calls"].append((ds, c))
    if ds == "TaiwanStockTradingDate": return {"status": 200, "data": [{"date": x} for x in days]}
    if ds == "TaiwanStockPriceAdj":
        p, v = data[c]
        # 故意給縮放過 0.5 倍的還原序列,驗證會對齊實際收盤
        return {"status": 200, "data": [dict(date=days[i], close=p[i] * .5, Trading_Volume=v[i]) for i in range(t + 1)]}
    if ds.startswith("TaiwanStockInst"):
        r = []
        for k, i in enumerate(range(t - 9, t + 1)):
            if i >= t - 3: r.append(dict(date=days[i], name="Investment_Trust", buy=60000, sell=10000))
            r.append(dict(date=days[i], name="Foreign_Investor", buy=0, sell=20000))
        return {"status": 200, "data": r}
    return {"status": 200, "data": [dict(date=days[i], MarginPurchaseTodayBalance=1000 - (i - t + 9) * 10) for i in range(t - 9, t + 1)]}

u.http_json = fake
state["t"] = N - 2; u.main()
out = json.loads(u.OUT.read_text()); by = {s["code"]: s for s in out["stocks"]}
assert out["date"] == days[N-2] and out["scanned"] == 150 and len(by) == 100
assert by["1100"]["above"] == 2 and by["1100"]["break_vr"] == 3.0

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
refetched = [c for ds, c in state["calls"] if ds == "TaiwanStockPriceAdj"]
assert refetched == ["1102"], refetched   # 只有除權息的那檔重抓
print("全部通過")
