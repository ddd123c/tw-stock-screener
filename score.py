"""每日 AI 排名:用 ml.py 訓練好的 LightGBM + CatBoost,因子計算和回測共用同一份程式(research.factors)。"""
import json

import numpy as np

import research as q
import update as u


def rank(today, cache, inst, rev, per, folder=None):
    """回傳 ({代號: 贏過幾 % 的股票}, 模型資料截止日)。只有符合回測流動性條件的股票才有排名。"""
    folder = folder or u.ROOT / "models"
    meta = json.loads((folder / "meta.json").read_text())

    def get(kind, code):
        if kind == "px":
            s = cache[code]
            return dict(d=s["d"], o=s["c"], c=s["c"], v=s["v"], a=[a * b for a, b in zip(s["c"], s["v"])])
        if kind == "inst":
            return {d: [n["f"], n["t"], n["d"]] for d, n in (inst.get(code) or {}).items()}
        if kind == "rev":
            return [[int(k[:4]), int(k[5:]), v] for k, v in rev.get(code, {}).items()]
        return {today: per[code]} if code in per else None

    X = q.build(list(cache), get)
    if X["dates"][-1] != today:
        raise RuntimeError(f"因子日期 {X['dates'][-1]} 不是 {today}")
    F = q.factors(X)
    if list(F) != meta["features"]:
        raise RuntimeError("因子和模型不一致,請重新執行「AI 模型測試」")
    x = np.stack([q.rank_pct(F[k][1][-1]) for k in meta["features"]], -1).astype(np.float32)
    ok = X["ok"][-1]
    cover = {k: round(float((~np.isnan(x[ok, i])).mean()), 2) for i, k in enumerate(meta["features"])}
    low = {k: v for k, v in cover.items() if v < .7}
    u.log("AI 因子涵蓋率偏低:" if low else "AI 因子涵蓋率正常", low or "")
    pred = {}
    for f in meta["files"]:
        if f.endswith(".txt"):
            import lightgbm
            p = lightgbm.Booster(model_file=str(folder / f)).predict(x[ok])
        else:
            import catboost
            m = catboost.CatBoostRegressor()
            m.load_model(str(folder / f))
            p = m.predict(x[ok])
        pred.setdefault(f[:4], []).append(p)
    s = q.rank_pct(np.mean([q.rank_pct(np.mean(v, 0)) for v in pred.values()], 0))
    return {c: int(round(v * 100)) for c, v in zip(np.array(X["codes"])[ok], s)}, meta["trained"]
