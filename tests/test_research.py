"""用合成資料驗證:不偷看未來、成本計算、能找出真的有效的因子、不會把雜訊當有效。"""
import datetime as dt, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent.parent))
import research as q

rng = np.random.default_rng(0)
N, T = 150, 1000
days, d = [], dt.date(2021, 1, 4)
while len(days) < T:
    if d.weekday() < 5: days.append(d.isoformat())
    d += dt.timedelta(days=1)
hidden = np.repeat(rng.normal(0, 1, (T // 20 + 1, N)), 20, 0)[:T]       # 投信買超 → 之後上漲
r = rng.normal(0, .015, (T, N)); r[1:] += .002 * hidden[:-1]
c = 50 * np.cumprod(1 + np.clip(r, -.09, .09), 0)
o = np.vstack([c[:1], c[:-1]]) * (1 + rng.normal(0, .001, (T, N)))
DB = {"px": {}, "inst": {}, "rev": {}, "per": {}}
for n in range(N):
    k = str(1000 + n); e = T if n else 700                               # 第一檔中途下市
    DB["px"][k] = dict(d=days[:e], o=list(o[:e, n]), c=list(c[:e, n]), v=[1e6] * e, a=list(c[:e, n] * 1e6))
    DB["inst"][k] = {days[t]: [float(rng.normal(0, 1e5)), float(hidden[t, n] * 1e5), 0] for t in range(e)}
    DB["rev"][k] = [[y, m, 100 + 10 * (y - 2020)] for y in range(2020, 2025) for m in range(1, 13)]
get = lambda kind, code: DB[kind].get(code)
X = q.build(list(DB["px"]), get)
assert X["C"].shape == (T, N) and X["bad"] == 0
# 營收:2021 年 1 月營收在 2 月 11 日前不能用
j = next(k for k, x in enumerate(X["dates"]) if x >= "2021-02-11"); assert np.isnan(X["YOY"][j - 1, 1]) and not np.isnan(X["YOY"][j, 1])

# 不偷看未來:把 600 天之後的資料全部改掉,600 天(含)以前的因子必須完全相同
P = q.build(list(DB["px"]), get, ready=()); assert "F" not in P and "YOY" not in P      # 沒抓完的資料不能進來
assert np.isnan(q.streak(np.array([[np.nan], [1.], [2.], [-1.]]))[0, 0]) and q.streak(np.array([[1.], [2.], [-1.]])).ravel().tolist() == [1, 2, 0]
W = dict(DB["px"]["1005"]); W["c"] = [x * (3 if i < 300 else 1) for i, x in enumerate(W["c"])]
w = q.build(["1005", "1006"], lambda k, c: W if (k, c) == ("px", "1005") else get(k, c)); assert w["bad"] == 1 and np.isnan(w["C"][299, 0]) and not np.isnan(w["C"][300, 0])

A = q.factors(X); Y = {k: (v.copy() if isinstance(v, np.ndarray) else v) for k, v in X.items()}
for k in ("O", "C", "V", "A", "F", "T", "D", "YOY", "RHI"): Y[k][601:] = Y[k][601:] * 1.7 + 1
B = q.factors(Y)
for k in A: assert np.array_equal(A[k][1][:601], B[k][1][:601], equal_nan=True), k

# 成本:股價不動時,每筆剛好虧掉手續費、稅與滑價
Z = dict(O=np.full((60, 30), 10.), C=np.full((60, 30), 10.), V=np.ones((60, 30)))
eq, tr = q.simulate(np.ones((60, 30)), Z, 0, 60, 20)
assert np.allclose(tr, (1 - q.BUY) * (1 - q.SELL) - 1) and len(tr) == 40
# 進出場時點:第 1 天開盤買(10)、第 21 天開盤賣(12)
Z["O"][21:] = 12.; Z["C"][21:] = 12.; s = np.full((60, 30), np.nan); s[0, 0] = 1
eq, tr = q.simulate(s, Z, 0, 60, 1); assert np.isclose(tr[0], 1.2 * (1 - q.BUY) * (1 - q.SELL) - 1) and len(tr) == 1
# 持有 5 天:第 6 天開盤賣,還是原價
eq, tr = q.simulate(s, Z, 0, 60, 1, 5); assert np.isclose(tr[0], (1 - q.BUY) * (1 - q.SELL) - 1)
# 訊號賣出:第 3 天收盤出現訊號,第 4 天開盤賣(11)
L = np.zeros((60, 30), bool); L[3, 0] = True; W4 = {k: v.copy() for k, v in Z.items()}; W4["O"][4] = 11.
eq, tr = q.simulate(s, W4, 0, 60, 1, 60, leave=L); assert np.isclose(tr[0], 1.1 * (1 - q.BUY) * (1 - q.SELL) - 1)
W4["ok"] = np.ones((60, 30), bool); s3 = np.full((60, 30), np.nan); s3[0, :] = 1; L[3] = True; q.MAX_HOLD = 20
e, n = q.leave_edge(s3, W4, 0, 60, L, np.ones(60)); assert n == 30 and np.isclose(e, 10); q.MAX_HOLD = 60
# 開盤漲停買不到
Z["O"][1] = 11.; eq, tr = q.simulate(s, Z, 0, 60, 1); assert not tr and eq[-1] == 1

out = q.analyse(X, {"delisted": 1}, {}); f = {x["name"]: x for x in out["factors"]}
assert f["投信 20 日買超占量"]["t5"] > 5 or f["投信 5 日買超占量"]["t5"] > 5
assert abs(f["外資 5 日買超占量"]["t5"]) < 3
for x in out["strategies"][1:]: assert set(x["h"]) == {"5", "10", *q.EXITS} and all(len(v["curve"]) == len(out["days"]) for v in x["h"].values())
assert max(v["n"] for x in out["strategies"][1:] for v in [x["h"]["5"]]) > max(x["n"] for x in out["strategies"][1:])      # 抱越短、交易越多
assert all(set(x["h"]) == {"5", "10", "20"} and x["h"]["20"]["ic"] == x["ic20"] for x in out["factors"])
import json; json.dumps(out, allow_nan=False)
assert len(out["strategies"]) >= 6 and all(len(x["curve"]) == len(out["days"]) for x in out["strategies"])
q.launch = lambda X, **k: X["ok"] & (np.random.default_rng(2).random(X["C"].shape) < .05)
logs = []; q.u.log = lambda *a: logs.append(" ".join(map(str, a))); q.exit_study(X)
assert len([l for l in logs if "超額" in l and "驗收" in l]) >= 9, logs
print(logs[1]); print(logs[-1][:300])
# 多空趨勢線:大盤自己的趨勢差是 0;公式和逐步計算相同
mk = q.market(X); tt, pp = q.trend(X, mk); k = 500
hand = sum(X["C"][k, 3] / X["C"][k - n, 3] - mk[k] / mk[k - n] for n in (20, 60, 120)); assert np.isclose(tt[k, 3], hand) and np.isclose(pp[k, 3], tt[k - 19:k + 1, 3].mean())
# 同產業上限
eq, tr = q.simulate(np.ones((60, 30)), dict(O=np.full((60, 30), 10.), C=np.full((60, 30), 10.), V=np.ones((60, 30))), 0, 60, 20, 20, np.array(["a"] * 15 + ["b"] * 15), 3); assert len(tr) == 12
logs.clear(); q.book_study(X, {c: str(int(c) % 7) for c in X["codes"]}); assert len(logs) > 90, len(logs)
print(*[l[:170] for l in logs if "多空趨勢差" in l or "上穿脈動線(" in l or "★第一根紅K|" in l][:12], sep="\n")
print("研究程式全部通過", {x["name"]: x["all"]["cagr"] for x in out["strategies"]}, out["used"])
