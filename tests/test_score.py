"""每日 AI 排名必須和用完整歷史計算的結果一致。"""
import sys, tempfile, datetime as dt
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent.parent))
import ml, research as q, score
g = np.random.default_rng(3); N, T = 160, 900
days, d = [], dt.date(2023, 1, 2)
while len(days) < T:
    if d.weekday() < 5: days.append(d.isoformat())
    d += dt.timedelta(days=1)
C = 50 * np.cumprod(1 + np.clip(g.normal(0, .02, (T, N)), -.09, .09), 0); V = np.round(np.exp(g.normal(17, .5, (T, N))))
net = np.round(g.normal(0, 1e5, (T, N, 3))); codes = [str(1000 + n) for n in range(N)]
rev = {c: {f"{y}-{m:02d}": float(g.uniform(80, 130)) for y in range(2021, 2027) for m in range(1, 13)} for c in codes}
per = {c: [float(g.uniform(5, 40)), float(g.uniform(.5, 5)), float(g.uniform(0, 8))] for c in codes}
def full(kind, c):
    n = codes.index(c)
    if kind == "px": return dict(d=days, o=list(C[:, n]), c=list(C[:, n]), v=list(V[:, n]), a=list(C[:, n] * V[:, n]))
    if kind == "inst": return {days[t]: list(net[t, n]) for t in range(T)}
    if kind == "rev": return [[int(k[:4]), int(k[5:]), v] for k, v in rev[c].items()]
    return {x: per[c] for x in days}
X = q.build(codes, full); ml.SEEDS = (1,); tmp = Path(tempfile.mkdtemp()); ml.save_models(X, tmp)
names, Z, _ = ml.dataset(X)
# 每日程式只有 364 天股價、約 50 天法人、30 個月營收
cache = {c: dict(d=days[-364:], c=list(C[-364:, n]), v=list(V[-364:, n])) for n, c in enumerate(codes)}
inst = {c: {days[t]: dict(f=net[t, n, 0], t=net[t, n, 1], d=net[t, n, 2], x=0) for t in range(T - 50, T)} for n, c in enumerate(codes)}
Xd, Fd = score.build(days[-1], cache, inst, {c: dict(sorted(h.items())[-40:]) for c, h in rev.items()}, per)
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
assert len(P["factors"]) == len(F) and all(len(f["top"]) <= 20 for f in P["factors"].values())
# 法人資料還沒齊時,法人策略不列出,不會誤報「沒有符合」
Xn, Fn = score.build(days[-1], cache, {}, {}, per, ("per",))
assert "投信連買 3 天 + 站上 60MA" not in score.picks(Xn, Fn, res)["strategies"]
print("AI 排名與策略名單測試通過", {k: v["n"] for k, v in P["strategies"].items()}, res["used"])
