"""用開源模型(LightGBM、CatBoost)做選股,和線性模型、單純規則比較。需要 research.py 已抓好的資料。

逐步前推(walk-forward):每 60 個交易日重新訓練一次,只用當時報酬已經實現的資料;
參數事先固定,不看測試結果調整。
"""
import datetime as dt
import json
import os
import sys

import numpy as np

import research as q
import update as u

OUT = u.ROOT / "site" / "data" / "ml.json"
H = q.HOLD                      # 預測之後 20 個交易日
STEP, RETRAIN, MIN_TRAIN = 5, 60, 400
SEEDS = (1, 2, 3)


def dataset(X):
    """特徵:每天的因子排名(0~1)。目標:之後 20 日報酬在當天的排名。"""
    F = q.factors(X)
    names = list(F)
    Z = np.stack([np.array([q.rank_pct(r) for r in F[k][1]]) for k in names], -1).astype(np.float32)
    O, T = X["O"], len(X["O"])
    Y = np.full(O.shape, np.nan, np.float32)
    for t in range(T - H - 1):
        fwd = O[t + 1 + H] / O[t + 1] - 1
        Y[t] = q.rank_pct(np.where(X["ok"][t], fwd, np.nan))
    return names, Z, Y


class Linear:
    def fit(self, x, y):
        x = np.nan_to_num(x, nan=.5) - .5
        self.b = np.linalg.solve(x.T @ x + len(x) * .01 * np.eye(x.shape[1]), x.T @ (y - .5))
        return self

    def predict(self, x):
        return (np.nan_to_num(x, nan=.5) - .5) @ self.b


class Bag:
    """同一模型用不同亂數種子訓練後平均,降低運氣成分。"""
    def __init__(self, make):
        self.make = make

    def fit(self, x, y):
        self.m = [self.make(s).fit(x, y) for s in SEEDS]
        return self

    def predict(self, x):
        return np.mean([m.predict(x) for m in self.m], 0)

    def importance(self):
        v = np.mean([getattr(m, "feature_importances_") for m in self.m], 0).astype(float)
        return v / v.sum()


def models():
    import catboost
    import lightgbm
    return {
        "線性模型(對照)": Linear,
        "LightGBM": lambda: Bag(lambda s: lightgbm.LGBMRegressor(
            n_estimators=200, learning_rate=.03, num_leaves=15, min_child_samples=500, subsample=.7, subsample_freq=1,
            colsample_bytree=.6, reg_lambda=10, importance_type="gain", random_state=s, verbose=-1)),
        "CatBoost": lambda: Bag(lambda s: catboost.CatBoostRegressor(
            iterations=300, learning_rate=.04, depth=5, l2_leaf_reg=20, rsm=.6, random_seed=s, verbose=0, allow_writing_files=False)),
    }


def walk(make, Z, Y, ok, t0):
    T = len(Y)
    P, last = np.full(Y.shape, np.nan), None
    for a in range(t0 + MIN_TRAIN, T, RETRAIN):
        # 訓練樣本 t 的報酬在 t+1+H 開盤才知道,必須早於第一個預測日 a
        days = [t for t in range(t0, a - H - 1, STEP)]
        sel = np.zeros(Y.shape, bool)
        sel[days] = ok[days] & ~np.isnan(Y[days])
        last = make().fit(Z[sel], Y[sel])
        for t in range(a, min(a + RETRAIN, T)):
            if ok[t].any():
                P[t, ok[t]] = last.predict(Z[t, ok[t]])
    return P, last


def staggered(score, X, t0, every):
    """每 20 天換股的策略分成 4 批、錯開 5 天進場,避免結果取決於剛好從哪天開始。"""
    if every == 1:
        return q.simulate(score, X, t0, len(X["C"]), 1)
    eqs, trades = [], []
    n = len(X["C"]) - t0 - 1
    for off in range(0, H, 5):
        e, tr = q.simulate(score, X, t0 + off, len(X["C"]), H)
        eqs.append(np.concatenate([np.ones(n - len(e)), e]))
        trades += tr
    return np.mean(eqs, 0), trades


def run(X, make_all=None):
    names, Z, Y = dataset(X)
    dates, T, t0 = X["dates"], len(X["dates"]), 240
    start = t0 + MIN_TRAIN
    d20 = list(range(start, T - H - 1, H))
    preds, imp = {}, {}
    for name, make in (make_all or models()).items():
        P, last = walk(make, Z, Y, X["ok"], t0)
        preds[name] = P
        if hasattr(last, "importance"):
            imp[name] = sorted(((n, round(float(v) * 100, 1)) for n, v in zip(names, last.importance())), key=lambda z: -z[1])[:8]
        u.log("完成", name)
    trees = [k for k in preds if "對照" not in k]
    if len(trees) > 1:
        preds["兩個 AI 模型平均"] = np.mean([np.array([q.rank_pct(r) for r in preds[k]]) for k in trees], 0)

    C, V, ok = X["C"], X["V"], X["ok"]
    with np.errstate(all="ignore"):
        vr = V / q.lag(q.roll(V, 20), 1)
        newhi = np.where(ok & (C > q.lag(q.rmax(C, 240), 1)) & (vr >= 1.5), vr, np.nan)
        rules = [("規則:創一年新高 + 爆量", newhi, 1)]
        if "YOY" in X:
            rules.append(("規則:營收年增 20% + 接近一年新高", np.where(ok & (X["YOY"] >= .2) & (C >= .9 * q.rmax(C, 240)), X["YOY"], np.nan), H))
        r = C[1:] / C[:-1] - 1
    day = np.array([np.nanmean(np.where(ok[i], r[i], np.nan)) if ok[i].any() else 0 for i in range(start, T - 1)])
    n = T - start - 1
    step = max(1, n // 150)

    def item(name, eq, trades=None, P=None, kind="rule", score=None):
        ys, prev = {}, 1.0
        for y in sorted({d[:4] for d in dates[start + 1:]}):
            e = float(eq[[i for i, d in enumerate(dates[start + 1:]) if d[:4] == y][-1]])
            ys[y] = round((e / prev - 1) * 100, 1)
            prev = e
        o = dict(name=name, kind=kind, perf=q.perf(eq), years=ys, curve=[round(float(x), 4) for x in eq[::step]],
                 n=len(trades) if trades is not None else None,
                 win=round(float(np.mean(np.array(trades) > 0)) * 100, 1) if trades else None)
        if P is not None:
            a = q.ic_series(P, X, H, d20)
            t = q.tstat(a[:, 0])
            half = len(d20) // 2
            o.update(ic=round(float(np.nanmean(a[:, 0])), 3), t=round(t, 1) if t is not None else None,
                     ic1=round(float(np.nanmean(a[:half, 0])), 3), ic2=round(float(np.nanmean(a[half:, 0])), 3))
            score = np.array([np.where(q.rank_pct(x) >= .95, x, np.nan) for x in P])      # 前 5% 的平均表現
        if score is not None:
            o["edge"], o["signals"] = q.signal_edge(score, X, start, T)
        return o

    out = [item("比較基準:全部股票平均", np.cumprod(1 + np.nan_to_num(day)), kind="base")]
    for name, s, every in rules:
        out.append(item(name, *staggered(s, X, start, every), score=s))
    for name, P in preds.items():
        out.append(item(name, *staggered(P, X, start, H), P=P, kind="ml"))
    # AI 當過濾器:規則選出的股票裡,只留下 AI 排名在當天前一半的
    best = preds.get("兩個 AI 模型平均")
    if best is not None:
        half = np.array([q.rank_pct(x) for x in best]) >= .5
        for name, s, every in rules:
            f = np.where(half, s, np.nan)
            out.append(item(name.replace("規則:", "AI 過濾:"), *staggered(f, X, start, every), kind="ml", score=f))
    return dict(date=dates[-1], start=dates[start], stocks=len(X["codes"]), features=len(names), models=out, importance=imp,
                days=dates[start + 1:][::step], generated=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"))


def save_models(X, folder=None):
    """用全部資料訓練正式模型,供每日更新計算 AI 排名。"""
    folder = folder or u.ROOT / "models"
    folder.mkdir(exist_ok=True)
    names, Z, Y = dataset(X)
    days = list(range(240, len(Y) - H - 1, STEP))
    sel = np.zeros(Y.shape, bool)
    sel[days] = X["ok"][days] & ~np.isnan(Y[days])
    files = []
    for name, make in models().items():
        if name in ("LightGBM", "CatBoost"):
            for i, m in enumerate(make().fit(Z[sel], Y[sel]).m):
                f = f"{name.lower()}{i}." + ("txt" if name == "LightGBM" else "cbm")
                (m.booster_ if name == "LightGBM" else m).save_model(str(folder / f))
                files.append(f)
    (folder / "meta.json").write_text(json.dumps(dict(features=names, files=files, trained=X["dates"][-1]), ensure_ascii=False))
    u.log("已儲存正式模型", files, int(sel.sum()), "筆")


def main():
    f = q.R / "universe.json"
    if not f.exists():
        sys.exit("找不到研究資料,請先執行「多因子研究與回測」")
    codes = json.loads(f.read_text())["codes"]
    ready = [k for k in ("inst", "rev", "per") if len(list((q.R / k).glob("*.json"))) > 1000]
    u.log("資料:", ready)
    X = q.build(codes, ready=ready)
    save_models(X)
    out = run(X)
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    for m in out["models"]:
        u.log({k: v for k, v in m.items() if k != "curve"})
    u.log(out["importance"])


if __name__ == "__main__":
    main()
