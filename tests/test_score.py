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
r, trained = score.rank(days[-1], cache, inst, {c: dict(sorted(h.items())[-40:]) for c, h in rev.items()}, per, tmp)
import lightgbm, catboost
x = Z[-1]; m = catboost.CatBoostRegressor(); m.load_model(str(tmp / "catboost0.cbm"))
want = q.rank_pct(q.rank_pct(lightgbm.Booster(model_file=str(tmp / "lightgbm0.txt")).predict(x)) + q.rank_pct(m.predict(x)))
got = np.array([r[c] for c in codes]) / 100
assert trained == days[-1] and len(r) == N and np.abs(got - want).max() < .02, np.abs(got - want).max()
print("AI 排名測試通過")
