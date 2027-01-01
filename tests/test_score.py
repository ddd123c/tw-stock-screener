"""每日 AI 排名必須和用完整歷史計算的結果一致。"""
import sys, tempfile, datetime as dt
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent.parent))
import ml, research as q, score, update as u
g = np.random.default_rng(3); N, T = 160, 900
days, d = [], dt.date(2023, 1, 2)
while len(days) < T:
    if d.weekday() < 5: days.append(d.isoformat())
    d += dt.timedelta(days=1)
C = 50 * np.cumprod(1 + np.clip(g.normal(0, .02, (T, N)), -.09, .09), 0); V = np.round(np.exp(g.normal(17, .5, (T, N))))
O = C * (1 + g.normal(0, .015, (T, N)))
# 4:打底後紅 K;5:同樣型態但起漲前已經離 60MA 很遠
for n in (4, 5):
    k = C[-61, n] / 100
    C[-60:-1, n] = k * np.r_[np.linspace(100, 98, 30), np.linspace(97, 75, 14), 78 + n * .1 + np.sin(np.arange(15))]; V[-60:-1, n] = 1e6
    if n == 5: C[-60:-16, n] = k * np.r_[np.linspace(97, 45, 20), np.linspace(46, 77, 24)]
    O[-1, n], C[-1, n], V[-1, n] = 80 * k, 84 * k, 4e6
# 0:整理後紅 K 突破;1:同樣突破但收黑 K;2:紅 K 但之前區間太大;3:紅 K 但量不夠
for n in range(4):
    k = C[-47, n] / 50
    C[-46:-1, n] = 50 * (1 + (.03 - .001 * n) * np.sin(np.arange(45))); V[-46:-1, n] = 2e7
    O[-1, n], C[-1, n], V[-1, n] = (55, 53, 6e7) if n == 1 else (51, 54, 2e7 if n == 3 else 6e7)
    if n == 2: C[-46:-20, 2] *= np.linspace(.8, 1, 26)
    C[-46:, n] *= k; O[-1, n] *= k
net = np.round(g.normal(0, 1e5, (T, N, 3))); codes = [str(1000 + n) for n in range(N)]
rev = {c: {f"{y}-{m:02d}": float(g.uniform(80, 130)) for y in range(2021, 2027) for m in range(1, 13)} for c in codes}
per = {c: [float(g.uniform(5, 40)), float(g.uniform(.5, 5)), float(g.uniform(0, 8))] for c in codes}
def full(kind, c):
    n = codes.index(c)
    if kind == "px": return dict(d=days, o=list(O[:, n]), c=list(C[:, n]), v=list(V[:, n]), a=list(C[:, n] * V[:, n]))
    if kind == "inst": return {days[t]: list(net[t, n]) for t in range(T)}
    if kind == "rev": return [[int(k[:4]), int(k[5:]), v] for k, v in rev[c].items()]
    return {x: per[c] for x in days}
X = q.build(codes, full); ml.SEEDS = (1,); tmp = Path(tempfile.mkdtemp()); ml.save_models(X, tmp)
names, Z, _ = ml.dataset(X)
# 每日程式只有 364 天股價、約 50 天法人、30 個月營收
cache = {c: dict(d=days[-364:], c=list(C[-364:, n]), v=list(V[-364:, n])) for n, c in enumerate(codes)}
inst = {c: {days[t]: dict(f=net[t, n, 0], t=net[t, n, 1], d=net[t, n, 2], x=0) for t in range(T - 50, T)} for n, c in enumerate(codes)}
Xd, Fd = score.build(days[-1], cache, inst, {c: dict(sorted(h.items())[-40:]) for c, h in rev.items()}, per, opens={c: O[-1, n] / C[-1, n] for n, c in enumerate(codes)})
r, trained, each = score.rank(Xd, Fd, tmp)
import lightgbm, catboost
x = Z[-1]; m = catboost.CatBoostRegressor(); m.load_model(str(tmp / "catboost0.cbm"))
want = q.rank_pct(q.rank_pct(lightgbm.Booster(model_file=str(tmp / "lightgbm0.txt")).predict(x)) + q.rank_pct(m.predict(x)))
got = np.array([r[c] for c in codes]) / 100
assert trained == days[-1] and len(r) == N and np.abs(got - want).max() < .02, np.abs(got - want).max()
# 每日策略名單必須和回測最後一天的訊號完全相同
F = q.factors(X); grab = {}
real = q.rules; q.rules = lambda *a: grab.setdefault("S", real(*a))
real_t = q.tstat; q.tstat = lambda x: (real_t(x) or 0) * 20      # 亂數資料挑不出因子,放寬門檻來測綜合分數
res = q.analyse(X, {}, {}); q.rules, q.tstat = real, real_t
assert res["used"] and len({f["is_ic"] > 0 for f in res["factors"] if f["picked"]}) == 2      # 兩種方向都要測到
P = score.picks(Xd, Fd, res, each); hit = 0
for name, s, _ in grab["S"]:
    v = s[-1]; o = [i for i in np.argsort(-np.where(np.isnan(v), -np.inf, v), kind="stable") if not np.isnan(v[i])]
    w = P["strategies"][name]; hit += len(o) > 0
    assert w["n"] == len(o) and [c for c, _ in w["top"]] == [codes[i] for i in o][:20 if w["ranked"] else 300], (name, w["n"], len(o))
assert hit >= 5 and set(P["strategies"]) >= {"LightGBM", "CatBoost", "兩個 AI 模型平均", "AI 過濾:創一年新高 + 爆量"}
tn = score.trends(Xd); tf, pf = q.trend(X, q.market(X)); assert len(tn) > 50 and all(abs(tn[c][0] - tf[-1, n] * 100) < .06 and abs(tn[c][1] - pf[-1, n] * 100) < .06 for n, c in enumerate(codes) if c in tn)
assert len(P["factors"]) == len(F) and all(len(f["hi"]) <= 20 and f["hi"][0][1] >= f["lo"][0][1] for f in P["factors"].values() if f["n"])
assert "1000" in (b := [c for c, _ in P["strategies"]["區間整理後紅 K 突破"]["top"]]) and not {"1001", "1002", "1003"} & set(b), b
w = P["strategies"]["打底後第一根紅 K"]["top"]; assert "1004" in (c := [x for x, _ in w]) and "1005" not in c, w
t = u.tech(cache["1004"], O[-1, 4] / C[-1, 4]); assert t["body"] == 5.0 and t["b60"] < 0 and t["box"][0][0] == 10 and t["box"][0][1] < 15, t
assert u.tech(cache["1005"], .95)["b60"] > 10
t = u.tech(cache["1000"], O[-1, 0] / C[-1, 0]); assert t["body"] == 5.9 and [k for k, w in t["box"] if w <= 15][:3] == [10, 20, 40], t
assert "body" not in u.tech(cache["1001"], O[-1, 1] / C[-1, 1])
# 法人資料還沒齊時,法人策略不列出,不會誤報「沒有符合」
Xn, Fn = score.build(days[-1], cache, {}, {}, per, ("per",))
assert "投信連買 3 天 + 站上 60MA" not in score.picks(Xn, Fn, res)["strategies"]
print("AI 排名與策略名單測試通過", {k: v["n"] for k, v in P["strategies"].items()}, res["used"])
