"""多因子研究與回測。資料分批抓取、可中斷續傳;結果寫到 site/data/research.json(只有統計結果,沒有原始資料)。

避免偷看未來的做法
  因子只用當天收盤(含晚上公布的法人)就知道的資料,隔天開盤才買賣
  月營收從次月 11 日起才使用(法定公布期限是 10 日)
  前 60% 時間用來挑因子,後 40% 只用來驗收
"""
import datetime as dt
import json
import os
import sys
import time

import numpy as np

import update as u

R = u.ROOT / "cache_research"
OUT = u.ROOT / "site" / "data" / "research.json"
START = "2020-10-01"            # 約 1 年暖身 + 5 年測試
DEADLINE = time.time() + 60 * float(os.environ.get("BUDGET_MIN", "285"))
MIN_AMT = 2e7                   # 20 日均成交額門檻(以當時的資料判斷)
BUY, SELL = 0.001425 + 0.001, 0.001425 + 0.003 + 0.001   # 手續費、證交稅,各加 0.1% 滑價
SLOTS, HOLD = 20, 20
HOLDS = (5, 10, 20)             # 回測比較的持有天數(交易日)
EXITS = ("ma20", "pulse", "zero")   # 另外比較三種訊號賣出:跌破 20 日線、跌破主力脈動線、多空趨勢線跌破零軸
MAX_HOLD = 60                   # 訊號賣出最多抱幾天


class TimeUp(Exception):
    pass


# ---------- 抓資料 ----------
def ask(dataset, code):
    tpe = dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))
    if time.time() > DEADLINE or (tpe.weekday() < 5 and tpe.hour >= 21):   # 晚上把額度讓給每日更新
        raise TimeUp
    return u.finmind(dataset, code, START)


def get_px(code):
    rows = [r for r in ask("TaiwanStockPrice", code) if r["close"] > 0]
    d = [r["date"] for r in rows]
    raw = [float(r["close"]) for r in rows]
    c, v = raw[:], [float(r["Trading_Volume"]) for r in rows]
    if len(d) >= 60:
        u.apply_events("TaiwanStockDividendResult", code, START, d, c, v)
        if any(abs(b / a - 1) > 0.105 for a, b in zip(c[5:], c[6:])):
            for ds in list(u.EVENTS)[1:]:
                u.apply_events(ds, code, START, d, c, v)
    o = [(float(r["open"]) or x) * y / x for r, x, y in zip(rows, raw, c)]
    return dict(d=d, o=[round(x, 4) for x in o], c=[round(x, 4) for x in c], v=[round(x) for x in v],
                a=[r["Trading_money"] for r in rows])


def get_inst(code):
    out = {}
    for r in ask("TaiwanStockInstitutionalInvestorsBuySell", code):
        k = u.WHO.get(r["name"])
        if k:
            out.setdefault(r["date"], [0, 0, 0])["ftd".index(k)] += r["buy"] - r["sell"]
    return out


def get_rev(code):
    return [[r["revenue_year"], r["revenue_month"], r["revenue"]] for r in ask("TaiwanStockMonthRevenue", code)]


def get_per(code):
    return {r["date"]: [r["PER"], r["PBR"], r["dividend_yield"]] for r in ask("TaiwanStockPER", code)}


STAGES = [("px", get_px, "TaiwanStockPrice"), ("inst", get_inst, "TaiwanStockInstitutionalInvestorsBuySell"),
          ("rev", get_rev, "TaiwanStockMonthRevenue"), ("per", get_per, "TaiwanStockPER")]


def load(kind, code):
    f = R / kind / f"{code}.json"
    return json.loads(f.read_text()) if f.exists() else None


def store(kind, code, obj):
    f = R / kind / f"{code}.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    t = f.with_suffix(".tmp")
    t.write_text(json.dumps(obj, separators=(",", ":")))
    t.replace(f)


def universe():
    f = R / "universe.json"
    if f.exists():
        return json.loads(f.read_text())
    today, rows, _ = u.wait_market()
    codes = sorted(rows, key=lambda c: -rows[c]["amount"])
    gone = []
    try:                                # 納入已下市股票,減少「只看倖存者」的偏差
        gone = sorted({r["stock_id"] for r in u.finmind("TaiwanStockDelisting", None, START)
                       if len(r["stock_id"]) == 4 and r["stock_id"].isdigit() and r["stock_id"][0] != "0" and r["stock_id"] not in rows})
    except u.Refused as e:
        u.log("下市名單無法使用,略過:", e)
    out = dict(today=today, codes=codes + gone, delisted=len(gone))
    R.mkdir(exist_ok=True)
    f.write_text(json.dumps(out))
    return out


def fetch_all(uni):
    """回傳 {資料種類: 還缺幾檔}。"""
    left = {}
    codes = uni["codes"]
    timeup = False
    for kind, get, ds in STAGES:
        if kind != "px":
            codes = [c for c in uni["codes"] if liquid(load("px", c))]
        todo = [c for c in codes if not (R / kind / f"{c}.json").exists()]
        if (R / f"no_{kind}").exists():
            continue
        if todo and not timeup:
            u.log(f"{ds}:還要抓 {len(todo)} / {len(codes)} 檔")
            try:
                ask(ds, "2330")                       # 先確認能用
            except u.Refused as e:
                if kind == "px":
                    raise
                u.log("免費帳號不能用,略過這類因子:", e)
                (R / f"no_{kind}").write_text("")
                continue
            except TimeUp:
                timeup = True
        if not timeup:
            for i, c in enumerate(todo, 1):
                try:
                    store(kind, c, get(c))
                except TimeUp:
                    timeup = True
                    break
                except RuntimeError as e:
                    u.log(f"  {c} 失敗,下次再試:{e}")
                if i % 100 == 0:
                    u.log(f"  {i}/{len(todo)}")
        left[kind] = sum(not (R / kind / f"{c}.json").exists() for c in codes)
        if kind == "px" and left["px"]:
            break
    return left


def liquid(p):
    if not p or len(p["d"]) < 120:
        return False
    a = np.convolve(p["a"], np.ones(20) / 20, "valid")
    return bool((a >= MIN_AMT).any())


# ---------- 計算 ----------
def lag(x, n):
    y = np.full_like(x, np.nan)
    y[n:] = x[:-n]
    return y


def roll(x, n):
    """n 日移動平均;期間內有缺值就是缺值。"""
    bad = np.isnan(x)
    s = np.cumsum(np.where(bad, 0, x), 0)
    b = np.cumsum(bad, 0)
    s[n:], b[n:] = s[n:] - s[:-n], b[n:] - b[:-n]
    out = s / n
    out[b > 0] = np.nan
    out[:n - 1] = np.nan
    return out


def rmax(x, n):
    out = np.full_like(x, np.nan)
    for i in range(n - 1, len(x)):
        w = x[i - n + 1:i + 1]
        ok = ~np.isnan(w).any(0)
        out[i, ok] = w[:, ok].max(0)
    return out


def rank_pct(row):
    out = np.full(row.shape, np.nan)
    ok = ~np.isnan(row)
    n = ok.sum()
    if n > 1:
        _, inv, cnt = np.unique(row[ok], return_inverse=True, return_counts=True)
        out[ok] = ((np.cumsum(cnt) - (cnt + 1) / 2)[inv]) / (n - 1)
    return out


def build(codes, get=load, ready=("inst", "rev", "per")):
    """ready:已經全部抓完的資料。只抓到一部分時不能用,因為先抓的是現在成交額大的股票,會高估績效。"""
    px = {c: p for c in codes if (p := get("px", c)) and liquid(p)}
    count = {}
    for p in px.values():
        for d in p["d"]:
            count[d] = count.get(d, 0) + 1
    dates = sorted(d for d, n in count.items() if n >= 0.2 * max(count.values()))
    ix = {d: i for i, d in enumerate(dates)}
    T, good, bad = len(dates), [], 0
    M = {k: [] for k in "ocva"}
    for c, p in px.items():
        keep = [j for j, d in enumerate(p["d"]) if d in ix]
        t = np.array([ix[p["d"][j]] for j in keep])
        col = {k: np.full(T, np.nan) for k in "ocva"}
        for k in "ocva":
            col[k][t] = np.array(p[k], float)[keep]
        r = np.array(p["c"], float)[keep]
        jump = np.flatnonzero(np.abs(r[1:] / r[:-1] - 1) > 0.25)
        if len(jump):                                        # 還原後仍有不合理跳動(例如上市前的興櫃交易):只用跳動之後的資料
            j = jump[-1] + 1
            bad += 1
            u.log(f"  {c} 在 {dates[t[j]]} 跳動 {(r[j] / r[j - 1] - 1) * 100:.0f}%,只用之後的資料({len(r) - j} 天)")
            if len(r) - j < 120:
                continue
            for k in "ocva":
                col[k][:t[j]] = np.nan
            t = t[j:]
        a, b = t[0], t[-1]                                   # 暫停交易期間沿用前一收盤
        for i in range(a + 1, b + 1):
            if np.isnan(col["c"][i]):
                col["c"][i] = col["o"][i] = col["c"][i - 1]
                col["v"][i] = col["a"][i] = 0
        good.append(c)
        for k in "ocva":
            M[k].append(col[k])
    O, C, V, A = (np.array(M[k]).T for k in "ocva")
    X = dict(dates=dates, codes=good, O=O, C=C, V=V, A=A, bad=bad)

    def daily(kind, j):
        out = np.full(C.shape, np.nan)
        for n, c in enumerate(good):
            z = get(kind, c)
            if z:
                out[:, n] = np.where(np.isnan(C[:, n]), np.nan, 0) if kind == "inst" else np.nan
                for d, v in z.items():
                    if d in ix:
                        out[ix[d], n] = v[j]
        return out
    if "inst" in ready:
        X.update(F=daily("inst", 0), T=daily("inst", 1), D=daily("inst", 2))
    if "per" in ready:
        X.update(PER=daily("per", 0), PBR=daily("per", 1), YLD=daily("per", 2))
    yoy, high = np.full(C.shape, np.nan), np.full(C.shape, np.nan)
    for n, c in enumerate(good):
        z = get("rev", c) if "rev" in ready else None
        if not z:
            continue
        m = {(y, k): v for y, k, v in z}
        for (y, k), v in sorted(m.items()):
            base = m.get((y - 1, k))
            if base and base > 0:
                ny, nk = (y, k + 1) if k < 12 else (y + 1, 1)
                i = np.searchsorted(dates, f"{ny}-{nk:02d}-11")
                yoy[i:i + 45, n] = v / base - 1              # 超過約兩個月沒更新就不用
                past = [m.get(((y * 12 + k - 1 - b) // 12, (y * 12 + k - 1 - b) % 12 + 1)) for b in range(1, 13)]
                if None not in past and max(past) > 0:
                    high[i:i + 45, n] = v / max(past) - 1    # 大於 0 = 創一年新高
    if not np.isnan(yoy).all():
        X["YOY"] = np.where(np.isnan(C), np.nan, yoy)
        X["RHI"] = np.where(np.isnan(C), np.nan, high)
    X["ok"] = (np.nan_to_num(roll(A, 20)) >= MIN_AMT) & (V > 0) & ~np.isnan(lag(C, 60))
    return X


def streak(x):
    out = np.zeros_like(x)
    for i in range(len(x)):
        out[i] = np.where(np.isnan(x[i]), np.nan, np.where(x[i] > 0, (np.nan_to_num(out[i - 1]) if i else 0) + 1, 0))
    return out


def factors(X):
    C, V, A = X["C"], X["V"], X["A"]
    ret = C / lag(C, 1) - 1
    m = {n: roll(C, n) for n in (20, 60, 200)}
    hi = rmax(C, 240)
    v20 = roll(V, 20)
    with np.errstate(all="ignore"):
        F = {
            "近 5 日漲跌": ("價格", C / lag(C, 5) - 1),
            "近 20 日漲跌": ("價格", C / lag(C, 20) - 1),
            "近 60 日漲跌": ("價格", C / lag(C, 60) - 1),
            "半年動能(略過近月)": ("價格", lag(C, 20) / lag(C, 120) - 1),
            "動能 ÷ 波動": ("價格", (lag(C, 20) / lag(C, 120) - 1) / np.sqrt(np.maximum(roll(ret ** 2, 60) - roll(ret, 60) ** 2, 1e-8))),
            "接近一年新高": ("價格", C / hi),
            "偏離 20MA": ("價格", C / m[20] - 1),
            "偏離 60MA": ("價格", C / m[60] - 1),
            "偏離 200MA": ("價格", C / m[200] - 1),
            "20 日波動": ("風險", np.sqrt(np.maximum(roll(ret ** 2, 20) - roll(ret, 20) ** 2, 0))),
            "20 日最大單日漲幅": ("風險", rmax(ret, 20)),
            "量能倍數(5 日/前 20 日)": ("量能", roll(V, 5) / lag(v20, 5)),
            "成交額大小": ("量能", roll(A, 20)),
        }
        if "F" in X:
            for k, n in (("F", "外資"), ("T", "投信"), ("D", "自營商")):
                for w in (5, 20):
                    F[f"{n} {w} 日買超占量"] = ("籌碼", roll(X[k], w) / roll(V, w))
            F["外資投信同買天數(5 日)"] = ("籌碼", roll(((X["F"] > 0) & (X["T"] > 0)).astype(float), 5) * 5)
            F["外資連買天數"] = ("籌碼", streak(X["F"]))
            F["投信連買天數"] = ("籌碼", streak(X["T"]))
        if "YOY" in X:
            F["月營收年增率"] = ("基本面", X["YOY"])
            F["月營收相對一年高點"] = ("基本面", X["RHI"])
        if "PER" in X:
            F["本益比(獲利公司)"] = ("基本面", np.where(X["PER"] > 0, X["PER"], np.nan))
            F["股價淨值比"] = ("基本面", np.where(X["PBR"] > 0, X["PBR"], np.nan))
            F["殖利率"] = ("基本面", X["YLD"])
    return {k: (g, np.where(np.isfinite(x) & X["ok"], x, np.nan)) for k, (g, x) in F.items()}


def ic_series(f, X, h, days):
    out = []
    O = X["O"]
    for t in days:
        fwd = O[t + 1 + h] / O[t + 1] - 1
        ok = ~np.isnan(f[t]) & ~np.isnan(fwd)
        if ok.sum() < 50:
            out.append((np.nan, np.nan))
            continue
        a, b = rank_pct(f[t][ok]), rank_pct(fwd[ok])
        ic = np.corrcoef(a, b)[0, 1] if a.std() > 0 and b.std() > 0 else np.nan
        out.append((ic, fwd[ok][a >= .8].mean() - fwd[ok].mean() if (a >= .8).any() else np.nan))
    return np.array(out).reshape(-1, 2)


def tstat(x):
    x = x[~np.isnan(x)]
    return float(x.mean() / (x.std(ddof=1) / len(x) ** .5)) if len(x) > 5 and x.std() > 0 else None


def simulate(score, X, t0, t1, every=1, hold=HOLD, ind=None, cap=SLOTS, leave=None):
    """score[t] 是第 t 天收盤後的分數(NaN = 不買),第 t+1 天開盤買進,持有 hold 個交易日後開盤賣出。ind、cap:同一產業最多持有 cap 檔。
    leave[t]:第 t 天收盤出現賣出訊號,隔天開盤賣。"""
    O, C, V = X["O"], X["C"], X["V"]
    lastC = C.copy()
    for i in range(1, len(C)):
        lastC[i] = np.where(np.isnan(C[i]), lastC[i - 1], C[i])
    cash, pos, eq, trades = 1.0, {}, [], []
    for t in range(t0 + 1, t1):
        for n in [n for n, p in pos.items() if t >= p[1] or leave is not None and p[3] < t and leave[t - 1, n]]:
            alive = not np.isnan(C[t, n])
            if alive and (V[t, n] == 0 or O[t, n] <= C[t - 1, n] * .905):   # 停牌或開盤跌停,賣不掉就延後
                continue
            sh, _, cost, _ = pos.pop(n)
            got = sh * (O[t, n] if alive else lastC[t, n]) * (1 - SELL)
            cash += got
            trades.append(got / cost - 1)
        if (t - t0 - 1) % every == 0 and len(pos) < SLOTS:
            s = score[t - 1]
            value = cash + sum(p[0] * lastC[t - 1, n] for n, p in pos.items())
            for n in np.argsort(-np.where(np.isnan(s), -np.inf, s), kind="stable"):
                if np.isnan(s[n]) or len(pos) >= SLOTS or cash < value / SLOTS * .2:
                    break
                if n in pos or np.isnan(O[t, n]) or V[t, n] == 0 or O[t, n] >= C[t - 1, n] * 1.095:   # 開盤漲停買不到
                    continue
                if ind is not None and ind[n] and sum(ind[k] == ind[n] for k in pos) >= cap:
                    continue
                amt = min(cash, value / SLOTS)
                pos[n] = (amt * (1 - BUY) / O[t, n], t + hold, amt, t)
                cash -= amt
        eq.append(cash + sum(p[0] * lastC[t, n] for n, p in pos.items()))
    return np.array(eq), trades


def signal_edge(score, X, t0, t1, hold=HOLD):
    """不受持股檔數限制:所有訊號之後 hold 日的平均報酬,減去同一天全部股票的平均(未扣成本)。"""
    O, C, day, n = X["O"], X["C"], [], 0
    for t in range(t0, min(t1, len(C) - hold - 1)):
        fwd = O[t + 1 + hold] / O[t + 1] - 1
        s = ~np.isnan(score[t]) & ~np.isnan(fwd) & (O[t + 1] < C[t] * 1.095)
        if s.any():
            day.append(fwd[s].mean() - np.nanmean(fwd[X["ok"][t]]))
            n += int(s.sum())
    return (round(float(np.mean(day)) * 100, 2), n) if n >= 30 else (None, n)


def leave_edge(score, X, t0, t1, leave, m):
    """signal_edge 的訊號賣出版:每次訊號到賣出為止的報酬,減去同一段期間全部股票平均(未扣成本)。"""
    O, C, T, day, n = X["O"], X["C"], len(X["C"]), {}, 0
    last = np.full(C.shape[1], T - 1)
    nxt = np.empty(C.shape, int)                             # 第 t 天(含)之後第一個賣出訊號日
    for t in range(T - 1, -1, -1):
        last = np.where(leave[t], t, last)
        nxt[t] = last
    for t, k in zip(*np.nonzero(~np.isnan(score))):
        if not t0 <= t < min(t1, T - MAX_HOLD - 2) or np.isnan(O[t + 1, k]) or O[t + 1, k] >= C[t, k] * 1.095:
            continue
        x = min(nxt[t + 1, k] + 1, t + 1 + MAX_HOLD)
        if not np.isnan(O[x, k]):
            day.setdefault(t, []).append(O[x, k] / O[t + 1, k] - m[x] / m[t + 1])
            n += 1
    return (round(float(np.mean([np.mean(v) for v in day.values()])) * 100, 2), n) if n >= 30 else (None, n)


def perf(eq):
    if len(eq) < 20:
        return None
    r = np.diff(eq, prepend=1.0) / np.concatenate([[1.0], eq[:-1]])
    peak = np.maximum.accumulate(np.concatenate([[1.0], eq]))[1:]
    return dict(cagr=round((eq[-1] ** (245 / len(eq)) - 1) * 100, 1), mdd=round((eq / peak - 1).min() * 100, 1),
                sharpe=round(float(r.mean() / r.std() * 245 ** .5), 2) if r.std() > 0 else 0)


def combine(ok, used, total, count):
    return np.where(ok & (count >= max(1, len(used) * .6)), total / np.maximum(count, 1), np.nan)


# 每個策略的排序依據(名稱, 單位),網頁列出符合的股票時使用
SORT = {"200MA 突破 + 爆量": ("量能倍數", "x"), "創一年新高 + 爆量": ("量能倍數", "x"), "半年動能前 20 名": ("半年動能", "%"),
        "多空趨勢線上穿主力脈動線": ("多空趨勢差", "%"), "上穿脈動線 + 營收成長 + 近高點": ("多空趨勢差", "%"),
        "區間整理後紅 K 突破": ("量能倍數", "x"), "打底後第一根紅 K": ("量能倍數", "x"),
        "第一根紅 K + 營收成長 + 近高點": ("月營收年增", "%"),
        "200MA 突破 + 爆量 + 投信買超": ("量能倍數", "x"), "投信連買 3 天 + 站上 60MA": ("投信 5 日買超占量", "%"),
        "營收年增 20% 以上 + 接近一年新高": ("月營收年增", "%"), "月營收創一年新高": ("比前 12 個月最高多", "%"), "多因子綜合": ("綜合分數", "p")}


def box(X, n=40, width=.15, body=.03, vol=1.5):
    """區間整理後紅 K:之前 n 天收盤的高低差在 width 以內,當天紅 K 實體達 body、收盤突破區間上緣,量達前 20 日平均的 vol 倍。"""
    O, C, V = X["O"], X["C"], X["V"]
    top, low = lag(rmax(C, n), 1), -lag(rmax(-C, n), 1)
    full = ~np.isnan(lag(C, n))
    return full & (top / low - 1 <= width) & (C > top) & (C / O - 1 >= body) & (V / lag(roll(V, 20), 1) >= vol)


def launch(X, n=10, width=.15, near=.10, body=.03, vol=1.5, drop=0):
    """打底後第一根紅 K:最近 n 天在小區間整理,起漲前高出 60 日均線不到 near(還沒漲遠),當天放量紅 K 突破。
    這類股票整理時量很小,所以流動性看當天成交額,不看 20 日平均。drop:另外要求前 60 天先從高點跌過多少。"""
    C = X["C"]
    ok = box(X, n, width, body, vol) & (lag(C / roll(C, 60), 1) - 1 <= near) & (X["A"] >= MIN_AMT)
    if drop:
        hi, lo, base = lag(rmax(C, 60), 1), -lag(rmax(-C, 60), 1), -lag(rmax(-C, n), 1)
        ok &= (lo / hi - 1 <= -drop) & (base > lo)
    return ok


def market(X):
    """大盤代理:符合流動性條件的全部股票等權重平均,由 1 開始累積。"""
    C, ok = X["C"], X["ok"]
    with np.errstate(all="ignore"):
        r = C[1:] / C[:-1] - 1
        return np.cumprod(1 + np.r_[0, [np.nan_to_num(np.nanmean(np.where(ok[i], r[i], np.nan))) if ok[i].any() else 0 for i in range(len(r))]])


def trend(X, m):
    """多空趨勢線:個股 1、3、6 個月漲跌幅相加,減去大盤的同一個數字。主力脈動線:它的 20 日平均。"""
    C, M = X["C"], m[:, None]
    f = lambda a: sum(a / lag(a, n) - 1 for n in (20, 60, 120))
    t = f(C) - f(M)
    return t, roll(t, 20)


def rules(X, F, composite=None):
    """回測和每日名單共用的策略定義:[(名稱, 分數(NaN = 不符合), 幾天換一次股)]。"""
    C, V, ok = X["C"], X["V"], X["ok"]
    m200, m60 = roll(C, 200), roll(C, 60)
    vr = V / lag(roll(V, 20), 1)
    pick = lambda cond, s: np.where(cond & ok & np.isfinite(s), s, np.nan)
    with np.errstate(all="ignore"):
        below = lag(roll((C <= m200).astype(float), 20), 1) >= .75
        brk = (C > m200) & (lag(C, 1) <= lag(m200, 1)) & below & (vr >= 1.5)
        prev_hi = lag(rmax(C, 240), 1)
        tr, pulse = trend(X, market(X))
        cross = (tr > 0) & (tr > pulse) & (lag(tr, 1) <= lag(pulse, 1))
        S = [("200MA 突破 + 爆量", pick(brk, vr), 1), ("創一年新高 + 爆量", pick((C > prev_hi) & (vr >= 1.5), vr), 1),
             ("多空趨勢線上穿主力脈動線", pick(cross, tr), 1),
             ("打底後第一根紅 K", np.where(launch(X) & np.isfinite(vr), vr, np.nan), 1),
             ("區間整理後紅 K 突破", pick(box(X), vr), 1),
             ("半年動能前 20 名", F["半年動能(略過近月)"][1], HOLD)]
        if "F" in X:
            t5 = roll(X["T"], 5) / roll(V, 5)
            S += [("200MA 突破 + 爆量 + 投信買超", pick(brk & (t5 > 0), vr), 1),
                  ("投信連買 3 天 + 站上 60MA", pick((streak(X["T"]) >= 3) & (C > m60), t5), 1)]
        if "YOY" in X:
            S.append(("第一根紅 K + 營收成長 + 近高點", np.where(launch(X) & (X["YOY"] >= .2) & (C >= .9 * rmax(C, 240)), X["YOY"], np.nan), 1))
            S.append(("上穿脈動線 + 營收成長 + 近高點", pick(cross & (X["YOY"] >= .2) & (C >= .9 * rmax(C, 240)), tr), 1))
            S.append(("營收年增 20% 以上 + 接近一年新高", pick((X["YOY"] >= .2) & (C >= .9 * rmax(C, 240)), X["YOY"]), HOLD))
            S.append(("月營收創一年新高", pick(X["RHI"] > 0, X["RHI"]), HOLD))
        if composite is not None:
            S.append(("多因子綜合", composite, HOLD))
    return S


def analyse(X, uni, left):
    T, dates = len(X["dates"]), X["dates"]
    F = factors(X)
    t0 = 240
    split = t0 + int((T - t0) * .6)
    table, composite, used = [], np.zeros(X["C"].shape), []
    count = np.zeros(X["C"].shape)
    rnd = lambda v, n=3: None if v is None or np.isnan(v) else round(float(v), n)
    mean = lambda x: np.nan if np.isnan(x).all() else np.nanmean(x)

    def study(f, h):
        """因子對之後 h 日報酬的檢定;取樣間隔也是 h 天,所以報酬不重疊。"""
        days = list(range(t0, T - h - 1, h))
        a = ic_series(f, X, h, days)
        early = np.array([t + h + 1 <= split for t in days])      # 挑選期的報酬必須在分界日前就已實現
        late = np.array([t >= split for t in days])
        years = {}
        for t, v in zip(days, a[:, 0]):
            if not np.isnan(v):
                years.setdefault(dates[t][:4], []).append(v)
        return dict(ic=rnd(mean(a[:, 0])), t=rnd(tstat(a[:, 0]), 1), is_ic=rnd(mean(a[early, 0])), oos_ic=rnd(mean(a[late, 0])),
                    top=rnd(mean(a[:, 1]) * 100, 2), years={y: rnd(np.mean(v)) for y, v in years.items()}), tstat(a[early, 0])

    for name, (group, f) in F.items():
        by = {h: study(f, h) for h in HOLDS}
        a, t_is = by[HOLD]
        picked = t_is is not None and abs(t_is) >= 2
        table.append(dict(name=name, group=group, ic5=by[5][0]["ic"], t5=by[5][0]["t"], ic20=a["ic"], t20=a["t"], is_ic=a["is_ic"], oos_ic=a["oos_ic"],
                          picked=picked, top=a["top"], years=a["years"], h={str(h): v for h, (v, _) in by.items()}))
        if picked:
            used.append(name)
            p = np.array([rank_pct(row) for row in f])
            ok = ~np.isnan(p)
            composite[ok] += (p if t_is > 0 else 1 - p)[ok]
            count[ok] += 1
    ok = X["ok"]
    S = rules(X, F, combine(ok, used, composite, count) if used else None)
    C = X["C"]
    # 比較基準:所有符合流動性條件的股票,每天等權重,不計成本
    r = C[1:] / C[:-1] - 1
    ret = np.array([np.nanmean(np.where(ok[i], r[i], np.nan)) if ok[i].any() else 0 for i in range(len(r))])
    bench = np.cumprod(1 + np.nan_to_num(ret[t0:T - 1]))
    step = max(1, (T - t0) // 150)
    curve = lambda e: [round(float(x), 4) for x in e[::step]]
    k = split - t0 - 1

    def summary(name, eq, trades=None):
        years, prev = {}, 1.0
        for i, d in enumerate(dates[t0 + 1:T]):
            years[d[:4]] = float(eq[i])
        ys = {}
        for y, e in years.items():
            ys[y] = round((e / prev - 1) * 100, 1)
            prev = e
        return dict(name=name, all=perf(eq), test=perf(eq[k:] / eq[k - 1]), years=ys, curve=curve(eq),
                    n=None if trades is None else len(trades),
                    win=round(float(np.mean(np.array(trades) > 0)) * 100, 1) if trades else None,
                    avg=round(float(np.mean(trades)) * 100, 2) if trades else None)
    with np.errstate(all="ignore"):
        m = market(X)
        tr, pulse = trend(X, m)
        outs = dict(ma20=C < roll(C, 20), pulse=tr < pulse, zero=tr < 0)
    strategies = [summary("比較基準:全部股票平均", bench)]
    for name, score, every in S:
        by = {}
        for h in HOLDS:
            r = summary(name, *simulate(score, X, t0, T, every if every == 1 else h, h))
            r["edge"], r["signals"] = signal_edge(score, X, t0, T, h)
            r["edge_test"], _ = signal_edge(score, X, split, T, h)
            by[str(h)] = {k: v for k, v in r.items() if k != "name"}
        for key in EXITS:
            r = summary(name, *simulate(score, X, t0, T, 1 if every == 1 else 5, MAX_HOLD, leave=outs[key]))
            r["edge"], r["signals"] = leave_edge(score, X, t0, T, outs[key], m)
            r["edge_test"], _ = leave_edge(score, X, split, T, outs[key], m)
            by[key] = {k: v for k, v in r.items() if k != "name"}
        strategies.append(dict(name=name, **by[str(HOLD)], h={k: v for k, v in by.items() if k != str(HOLD)}))
    return dict(date=dates[-1], start=dates[t0], split=dates[split], stocks=len(X["codes"]), delisted=uni.get("delisted", 0), dropped=X["bad"],
                left=left, used=used, factors=table, strategies=strategies, days=dates[t0 + 1:T][::step],
                generated=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"))


def box_study(X):
    """區間整理後紅 K 的不同參數,確認結果不是剛好挑到某一組數字(只寫進執行紀錄)。"""
    T, t0 = len(X["dates"]), 240
    split = t0 + int((T - t0) * .6)
    vr = X["V"] / lag(roll(X["V"], 20), 1)
    t5 = roll(X["T"], 5) if "T" in X else None
    def show(name, cond, ok=X["ok"]):
        s = np.where(cond & ok & np.isfinite(vr), vr, np.nan)
        a, b = signal_edge(s, X, t0, T), signal_edge(s, X, split, T)
        u.log(f"  {name}:全期超額 {a[0]}({a[1]} 次)、驗收期 {b[0]}({b[1]} 次)")
    u.log("區間整理後紅 K,訊號後 20 日平均超額 %(未扣成本):")
    with np.errstate(all="ignore"):
        for n in (20, 40, 60):
            for w in (.10, .15, .20):
                show(f"整理 {n} 天、區間 {w:.0%}", box(X, n, w))
        show("40 天 15%,不看量", box(X, vol=0))
        show("40 天 15%,量 2 倍", box(X, vol=2))
        show("40 天 15%,紅 K 5%", box(X, body=.05))
        if t5 is not None:
            show("40 天 15% + 投信 5 日買超", box(X) & (t5 > 0))
        if "YOY" in X:
            show("40 天 15% + 營收年增 20%", box(X) & (X["YOY"] >= .2))
        L = lambda name, cond: show("打底 " + name, cond, True)
        for n in (10, 15, 20):
            for w in (.10, .15, .20):
                L(f"{n} 天、區間 {w:.0%}", launch(X, n, w))
        L("10 天 15%,高出 60MA 5% 內", launch(X, near=.05))
        L("10 天 15%,不限離 60MA", launch(X, near=9))
        L("10 天 15%,先跌 15%", launch(X, drop=.15))
        L("10 天 15%,先跌 25%", launch(X, drop=.25))
        r = X["C"][1:] / X["C"][:-1] - 1                     # 大盤(全部股票平均)最近 60 天是否跌過 8%
        m = np.cumprod(1 + np.r_[0, [np.nan_to_num(np.nanmean(np.where(X["ok"][i], r[i], np.nan))) if X["ok"][i].any() else 0 for i in range(len(r))]])[:, None]
        weak = np.array([m[max(0, t - 60):t + 1].min() / m[max(0, t - 60):t + 1].max() - 1 <= -.08 for t in range(T)])[:, None]
        L("10 天 15%,大盤 60 天內跌過 8%", launch(X) & weak)
        L("10 天 15%,大盤 60 天內沒跌過 8%", launch(X) & ~weak)
        L("10 天 15%,量 2.5 倍", launch(X, vol=2.5))
        L("10 天 15%,紅 K 5%", launch(X, body=.05))
        L("10 天 15%,20 日均額 2 千萬以上", launch(X) & X["ok"])
        L("10 天 15%,站上 60MA", launch(X) & (X["C"] > roll(X["C"], 60)))
        if t5 is not None:
            L("10 天 15% + 投信 5 日買超", launch(X) & (t5 > 0))
            L("10 天 15% + 外資 5 日買超", launch(X) & (roll(X["F"], 5) > 0))
        if "YOY" in X:
            L("10 天 15% + 營收年增 20%", launch(X) & (X["YOY"] >= .2))
        if "5288" in X["codes"]:                             # 使用者給的例子:確認規則抓得到
            i = X["codes"].index("5288")
            u.log("  5288 出現訊號的日子:", [X["dates"][t] for t in np.flatnonzero(launch(X)[:, i])])
        show("40 天 15% + 站上 200MA", box(X) & (X["C"] > roll(X["C"], 200)))


def exit_study(X):
    """起漲第一根搭配不同條件和出場方式。每筆都扣來回成本,並和同一段期間的全部股票平均比較(只寫進執行紀錄)。"""
    O, C, V, ok = X["O"], X["C"], X["V"], X["ok"]
    T, N = C.shape
    t0 = 240
    split = t0 + int((T - t0) * .6)
    with np.errstate(all="ignore"):
        r = O[1:] / O[:-1] - 1                               # 開盤到開盤,和進出場時點一致
        m = np.cumprod(1 + np.r_[0, [np.nan_to_num(np.nanmean(np.where(ok[i], r[i], np.nan))) if ok[i].any() else 0 for i in range(T - 1)]])
        m20, hi = roll(C, 20), rmax(C, 240)
        L = launch(X)
        yoy = X["YOY"] >= .2 if "YOY" in X else np.zeros_like(L)
        inst = (roll(X["F"], 5) > 0) | (roll(X["T"], 5) > 0) if "F" in X else np.zeros_like(L)
        near = C >= .9 * hi
        conds = {"起漲第一根": L, "+營收年增20%": L & yoy, "+離一年高點10%內": L & near, "+創一年新高": L & (C > lag(hi, 1)),
                 "+外資或投信5日買超": L & inst, "+營收+近高點": L & yoy & near, "+營收+近高點+法人": L & yoy & near & inst,
                 "+營收+法人": L & yoy & inst, "對照:創一年新高+爆量": ok & (C > lag(hi, 1)) & (V / lag(roll(V, 20), 1) >= 1.5),
                 "對照:隨機進場": ok & (np.random.default_rng(1).random(C.shape) < .02)}
    u.log("起漲第一根的出場比較(每筆淨報酬 %;超額 = 減掉同期全部股票平均):")
    for name, cond in conds.items():
        for how in ("固定20天", "跌破20日線", "跌破20日線或虧8%"):
            out = []
            for t, n in zip(*np.nonzero(cond)):
                if t < t0 or t + 2 >= T or np.isnan(O[t + 1, n]) or V[t + 1, n] == 0 or O[t + 1, n] >= C[t, n] * 1.095:
                    continue
                e, last = t + 1, min(t + 1 + (20 if how == "固定20天" else 60), T - 1)
                x = last
                if how != "固定20天":
                    for k in range(e, last):
                        if C[k, n] < m20[k, n] or ("8%" in how and C[k, n] < O[e, n] * .92):
                            x = k + 1
                            break
                if how == "固定20天" and T - 1 - e < 20:
                    continue
                px = O[x, n]
                if np.isnan(px):                             # 途中下市:用最後一次收盤價計算
                    z = C[e:x, n]
                    px = z[~np.isnan(z)][-1]
                ret = px / O[e, n] * (1 - BUY) * (1 - SELL) - 1
                out.append((t, ret, ret - (m[x] / m[e] - 1), x - e))
            if len(out) < 30:
                u.log(f"  {name}|{how}:只有 {len(out)} 筆")
                continue
            a = np.array(out)
            q = a[a[:, 0] >= split]
            ys = {y: round(float(a[[X["dates"][int(t)][:4] == y for t in a[:, 0]], 2].mean()) * 100, 1) for y in sorted({X["dates"][int(t)][:4] for t in a[:, 0]})}
            u.log(f"  {name}|{how}:{len(a)} 筆 勝率 {np.mean(a[:, 1] > 0):.0%} 平均 {a[:, 1].mean() * 100:.2f} 中位 {np.median(a[:, 1]) * 100:.2f} "
                  f"賺30%以上 {np.mean(a[:, 1] >= .3):.1%} 虧15%以上 {np.mean(a[:, 1] <= -.15):.1%} 抱 {a[:, 3].mean():.0f} 天 "
                  f"超額 {a[:, 2].mean() * 100:.2f} 驗收 {q[:, 2].mean() * 100 if len(q) else float('nan'):.2f}({len(q)} 筆) 各年 {ys}")


def book_study(X, industry=None):
    """把參考書裡可以量化的規則逐條驗證(只寫進執行紀錄)。industry:{代號: 產業}。"""
    O, C, V, ok = X["O"], X["C"], X["V"], X["ok"]
    T, N = C.shape
    t0 = 240
    split = t0 + int((T - t0) * .6)
    with np.errstate(all="ignore"):
        m = market(X)
        t, p = trend(X, m)
        m20, hi, ret = roll(C, 20), rmax(C, 240), C / lag(C, 1) - 1
        vr = V / lag(roll(V, 20), 1)
        vol = np.sqrt(np.maximum(roll(ret ** 2, 20) - roll(ret, 20) ** 2, 0))
        none = np.zeros_like(ok)
        yoy = X["YOY"] >= .2 if "YOY" in X else none
        near = C >= .9 * hi
        cross = ok & (t > 0) & (t > p) & (lag(t, 1) <= lag(p, 1))
        zero = ok & (t > 0) & (lag(t, 1) <= 0) & (t > p)
        star = launch(X) & yoy & near
        high = ok & (C > lag(hi, 1)) & (vr >= 1.5)
        growth = ok & yoy & near
        both = roll(((X["F"] > 0) & (X["T"] > 0)).astype(float), 5) * 5 if "F" in X else np.zeros(C.shape)
        inst = (roll(X["F"], 5) > 0) | (roll(X["T"], 5) > 0) if "F" in X else none
        ind = np.array([(industry or {}).get(c, "") for c in X["codes"]])
        im = np.full(C.shape, np.nan)                        # 產業動能:同產業股票多空趨勢差的平均
        for g in sorted(set(ind) - {""}):
            k = ind == g
            if k.sum() >= 5:
                im[:, k] = np.nanmean(np.where(ok[:, k], t[:, k], np.nan), 1)[:, None]
        ir = np.array([rank_pct(np.where(ok[i], im[i], np.nan)) for i in range(T)])
        mm = m / roll(m[:, None], 60)[:, 0]
        bull = (mm > 1)[:, None]                             # 大盤在 60 日線上

        # 一、因子
        up, dn = np.maximum(ret, 0), np.maximum(-ret, 0)
        rsi = roll(up, 14) / (roll(up, 14) + roll(dn, 14))
        lo60 = -rmax(-C, 60)
        F = {"多空趨勢差": t, "趨勢差 − 脈動線": t - p, "產業動能": im, "外資投信同買天數(5 日)": both, "RSI(14)": rsi,
             "60 日區間位置": (C - lo60) / (rmax(C, 60) - lo60), "OBV 方向(20 日)": roll(np.sign(ret) * V, 20) / roll(V, 20), "離 60 日低點": C / lo60 - 1}
        u.log("參考書因子 IC(10 日 / 20 日,括號為 t 值;挑選期、驗收期為 20 日):")
        for name, f in F.items():
            f = np.where(np.isfinite(f) & ok, f, np.nan)
            a = ic_series(f, X, 10, list(range(t0, T - 11, 10)))
            d = list(range(t0, T - 21, 20))
            b = ic_series(f, X, 20, d)
            e, l = np.array([x + 21 <= split for x in d]), np.array([x >= split for x in d])
            q = lambda z: float(np.nanmean(z)) if np.isfinite(z).any() else float("nan")
            u.log(f"  {name}:{q(a[:, 0]):.3f}({tstat(a[:, 0]) or 0:.1f}) / {q(b[:, 0]):.3f}({tstat(b[:, 0]) or 0:.1f}) 挑選 {q(b[e, 0]):.3f} 驗收 {q(b[l, 0]):.3f} 最高 20% 超額 {q(b[:, 1]) * 100:.2f}%")

        # 二、進場 × 出場
        r = O[1:] / O[:-1] - 1
        mo = np.cumprod(1 + np.r_[0, [np.nan_to_num(np.nanmean(np.where(ok[i], r[i], np.nan))) if ok[i].any() else 0 for i in range(T - 1)]])
        stop = np.clip(2 * vol, .03, .12)                    # 2 倍日波動,限制在 3%~12%
        outs = {"固定10天": (10, None), "固定20天": (20, None), "跌破脈動線": (60, t < p), "跌破零軸": (60, t < 0), "跌破20日線": (60, C < m20),
                "20天+波動停損": (20, "vol"), "20天+虧25%": (20, .25)}
        conds = {"上穿脈動線(零軸上)": cross, "突破零軸": zero, "上穿脈動線+營收+近高點": cross & yoy & near, "上穿脈動線+營收+法人": cross & yoy & inst,
                 "★第一根紅K": star, "★且趨勢差>0": star & (t > 0), "★且趨勢差>脈動線": star & (t > p), "★且產業前半": star & (ir >= .5), "★且產業後半": star & (ir < .5),
                 "★且大盤60日線上": star & bull, "★且大盤60日線下": star & ~bull, "★且外資投信同買2天以上": star & (both >= 2),
                 "創新高爆量": high, "創新高爆量且大盤60日線上": high & bull, "創新高爆量且大盤60日線下": high & ~bull, "創新高爆量且產業前半": high & (ir >= .5),
                 "對照:隨機": ok & (np.random.default_rng(1).random(C.shape) < .015)}
        u.log("進場 × 出場,每筆淨報酬與同期平均比較(%):")
        for name, cond in conds.items():
            for how, (cap, rule) in outs.items():
                if how not in ("固定10天", "固定20天", "跌破脈動線") and not name.startswith(("★第一根", "上穿脈動線(", "創新高爆量", "對照")) or "且" in name and how not in ("固定10天", "固定20天"):
                    continue
                out = []
                for a, n in zip(*np.nonzero(cond)):
                    if a < t0 or a + 2 >= T or np.isnan(O[a + 1, n]) or V[a + 1, n] == 0 or O[a + 1, n] >= C[a, n] * 1.095 or rule is None and a + 1 + cap >= T:
                        continue
                    e, x = a + 1, min(a + 1 + cap, T - 1)
                    if rule is not None:
                        lim = None if isinstance(rule, np.ndarray) else O[e, n] * (1 - (stop[a, n] if rule == "vol" else rule))
                        for k in range(e, x):
                            if (C[k, n] < lim) if lim is not None else rule[k, n]:
                                x = k + 1
                                break
                    px = O[x, n]
                    if np.isnan(px):
                        z = C[e:x, n]
                        px = z[~np.isnan(z)][-1]
                    g = px / O[e, n] * (1 - BUY) * (1 - SELL) - 1
                    out.append((a, g, g - (mo[x] / mo[e] - 1), x - e))
                if len(out) < 30:
                    u.log(f"  {name}|{how}:只有 {len(out)} 筆")
                    continue
                z = np.array(out)
                h = z[z[:, 0] >= split]
                u.log(f"  {name}|{how}:{len(z)} 筆 勝率 {np.mean(z[:, 1] > 0):.0%} 平均 {z[:, 1].mean() * 100:.2f} 抱 {z[:, 3].mean():.0f} 天 虧15%以上 {np.mean(z[:, 1] <= -.15):.1%} 超額 {z[:, 2].mean() * 100:.2f} 驗收 {h[:, 2].mean() * 100 if len(h) else float('nan'):.2f}({len(h)})")

        # 三、整個投資組合:最多 20 檔
        S = dict(star=np.where(star, X["YOY"] if "YOY" in X else vr, np.nan), high=np.where(high, vr, np.nan), growth=np.where(growth, X["YOY"] if "YOY" in X else vr, np.nan),
                 cross=np.where(cross, t, np.nan), crossg=np.where(cross & yoy & near, t, np.nan))
        u.log("投資組合(最多 20 檔):全期 / 驗收期")
        full = lambda w: np.broadcast_to(w, C.shape)
        V2 = {"原版": (True, None), "大盤60日線下不買": (full(bull), None), "趨勢差>0": (t > 0, None), "趨勢差>脈動線": (t > p, None), "產業前半": (ir >= .5, None), "同產業最多 6 檔": (True, 6)}
        for k, label in (("star", "★第一根紅K"), ("high", "創新高爆量"), ("growth", "營收成長近高點"), ("cross", "上穿脈動線"), ("crossg", "上穿脈動線+營收+近高點")):
            for v, (mask, cap) in V2.items():
                for h in (10, 20):
                    every = h if k == "growth" else 1
                    eq, tr = simulate(np.where(mask, S[k], np.nan), X, t0, T, every, h, ind if cap else None, cap or SLOTS)
                    j = split - t0 - 1
                    a, b = perf(eq), perf(eq[j:] / eq[j - 1])
                    u.log(f"  {label}|{v}|{h}天:{a['cagr']}%/{a['mdd']}%/夏普{a['sharpe']} 驗收 {b['cagr']}%/{b['mdd']}%/{b['sharpe']} {len(tr)} 筆")


def main():
    uni = universe()
    mark = R / "split_fix"
    if not mark.exists():                # 修正重複還原前抓的股票,有異常跳動的重抓
        bad = [c for c in uni["codes"] if (p := load("px", c)) and u.jumpy(p["c"])]
        for c in bad:
            (R / "px" / f"{c}.json").unlink()
        mark.write_text("")
        u.log(f"重抓股價異常的 {len(bad)} 檔")
    left = fetch_all(uni)
    u.log("還缺:", left)
    if not left.get("px"):
        X = build(uni["codes"], ready=[k for k in ("inst", "rev", "per") if left.get(k) == 0])
        out = analyse(X, uni, left)
        box_study(X)
        try:
            _, rows, _ = u.load_market()
            industry = {c: v["industry"] for c, v in rows.items()}
        except Exception as e:
            u.log("產業資料讀取失敗:", e)
            industry = {}
        if os.environ.get("BOOK"):
            book_study(X, industry)
        OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        for f in out["factors"]:
            u.log(f"{f['name']:<16} IC20 {f['ic20']} t {f['t20']} 驗收 {f['oos_ic']}")
        for s in out["strategies"]:
            u.log(s["name"], s["all"], "驗收", s["test"], s["n"], "訊號超額", s.get("edge"), s.get("edge_test"))
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"more={'yes' if any(left.values()) else 'no'}\n")


if __name__ == "__main__":
    try:
        main()
    except u.Refused as e:
        sys.exit(f"已停止:{e}")
