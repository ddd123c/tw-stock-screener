"""每日 AI 排名,以及每個回測策略、因子目前符合的股票。
因子和策略的定義都和回測共用同一份程式(research.factors、research.rules)。"""
import json

import numpy as np

import research as q
import update as u

TOP = 20            # 沒有明確條件、只看排名的策略和因子列幾檔(回測也是最多買 20 檔)
RANKED = ("半年動能前 20 名", "多因子綜合")


def build(today, cache, inst, rev, per, ready=("inst", "rev", "per"), opens=None):
    """opens:{代號: 當天開盤 ÷ 收盤},判斷紅 K 用;每日快取沒有存之前的開盤價。"""
    def get(kind, code):
        if kind == "px":
            s = cache[code]
            o = s["c"][:-1] + [s["c"][-1] * ((opens or {}).get(code) or 1)]
            return dict(d=s["d"], o=o, c=s["c"], v=s["v"], a=[a * b for a, b in zip(s["c"], s["v"])])
        if kind == "inst":
            return {d: [n["f"], n["t"], n["d"]] for d, n in (inst.get(code) or {}).items()}
        if kind == "rev":
            return [[int(k[:4]), int(k[5:]), v] for k, v in rev.get(code, {}).items()]
        return {today: per[code]} if code in per else None

    X = q.build(list(cache), get, ready)
    if X["dates"][-1] != today:
        raise RuntimeError(f"因子日期 {X['dates'][-1]} 不是 {today}")
    return X, q.factors(X)


def rank(X, F, folder=None):
    """回傳 ({代號: 贏過幾 % 的股票}, 模型資料截止日, 各模型的排名)。只有符合回測流動性條件的股票才有排名。"""
    folder = folder or u.ROOT / "models"
    meta = json.loads((folder / "meta.json").read_text())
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
        pred.setdefault("LightGBM" if f.endswith(".txt") else "CatBoost", []).append(p)
    codes = np.array(X["codes"])[ok]
    each = {k: q.rank_pct(np.mean(v, 0)) for k, v in pred.items()}
    s = q.rank_pct(np.mean(list(each.values()), 0))
    full = lambda v: dict(zip(codes, v.tolist()))
    each = {k: full(v) for k, v in each.items()}
    each["兩個 AI 模型平均"] = full(s)
    return {c: int(round(v * 100)) for c, v in zip(codes, s)}, meta["trained"], each


def trends(X):
    """{代號: [多空趨勢差 %, 主力脈動線 %, 收盤離 20 日線 %]},給網頁顯示多空狀態和賣出訊號。"""
    with np.errstate(all="ignore"):
        t, p = q.trend(X, q.market(X))
        g = X["C"] / q.roll(X["C"], 20) - 1
    return {c: [round(float(v) * 100, 1) for v in row] for c, row in zip(X["codes"], np.stack([t[-1], p[-1], g[-1]], 1)) if np.isfinite(row).all()}


def picks(X, F, research, models=None):
    """每個策略、因子在最後一個交易日收盤後符合的股票,依回測的買進順序排列。"""
    codes = X["codes"]

    def top(v, sign=1, limit=None, scale=1.0):
        good = np.flatnonzero(np.isfinite(v))
        order = good[np.argsort(-sign * v[good], kind="stable")]
        return dict(n=len(good), top=[[codes[i], round(float(v[i]) * scale, 2)] for i in order[:limit or 300]])

    info = {f["name"]: f for f in research["factors"]}
    used, comp = research["used"], None
    if used and all(k in F for k in used):
        total, count = np.zeros(len(codes)), np.zeros(len(codes))
        for k in used:                                       # 和回測相同:依挑選期的方向平均各因子排名
            p = q.rank_pct(F[k][1][-1])
            g = ~np.isnan(p)
            total[g] += (p if info[k]["is_ic"] > 0 else 1 - p)[g]
            count[g] += 1
        comp = np.full(X["C"].shape, np.nan)
        comp[-1] = q.combine(X["ok"][-1], used, total, count)
    out = {}
    for name, s, _ in q.rules(X, F, comp):
        by, unit = q.SORT[name]
        out[name] = dict(by=by, unit=unit, ranked=name in RANKED,
                         **top(s[-1], limit=TOP if name in RANKED else None, scale=1 if unit == "x" else 100))
    for name, r in (models or {}).items():
        out[name] = dict(by="贏過", unit="p", ranked=True, **top(np.array([r.get(c, np.nan) for c in codes]), limit=TOP, scale=100))
    if models:
        avg = models["兩個 AI 模型平均"]
        for name, src in (("創一年新高 + 爆量", "創一年新高 + 爆量"), ("營收年增 20% + 接近一年新高", "營收年增 20% 以上 + 接近一年新高")):
            if src in out:
                keep = [r for r in out[src]["top"] if avg.get(r[0], 0) >= .5]
                out["AI 過濾:" + name] = {**out[src], "n": len(keep), "top": keep}
    fac = {}
    for name, (_, f) in F.items():                           # 最高、最低各 20 檔,網頁依選擇的持有天數決定看哪一邊
        v = f[-1]
        side = lambda sign: [[c, round(float(v[codes.index(c)]), 4)] for c, _ in top(v, sign, TOP)["top"]]
        fac[name] = dict(n=int(np.isfinite(v).sum()), hi=side(1), lo=side(-1))
    return dict(strategies=out, factors=fac)
