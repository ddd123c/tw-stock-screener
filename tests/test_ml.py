"""模型測試:能學到真的關係;報酬打亂後學不到(沒有洩漏);未來資料不影響過去的預測。"""
import sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent.parent))
import ml, research as q

ml.SEEDS = (1,)
def world(signal, seed=0, N=150, T=1000):
    g = np.random.default_rng(seed)
    hid = np.repeat(g.normal(0, 1, (T // 20 + 1, N)), 20, 0)[:T]
    r = g.normal(0, .015, (T, N)); r[1:] += signal * hid[:-1]
    C = 50 * np.cumprod(1 + np.clip(r, -.09, .09), 0)
    O = np.vstack([C[:1], C[:-1]]) * (1 + g.normal(0, .001, (T, N)))
    V = np.full((T, N), 1e6)
    return dict(dates=[f"{2021 + t // 245}-{(t % 245) // 21 + 1:02d}-{(t % 21) + 1:02d}" for t in range(T)], codes=list(range(N)), O=O, C=C, V=V, A=C * V,
                F=g.normal(0, 1e5, (T, N)), T=hid * 1e5, D=np.zeros((T, N)), ok=np.arange(T)[:, None] * np.ones(N) > 60, bad=0)
a = {m["name"]: m for m in ml.run(world(.002))["models"]}
b = {m["name"]: m for m in ml.run(world(0, 5))["models"]}
for k in ("LightGBM", "CatBoost", "線性模型(對照)"):
    print(k, "有訊號", a[k]["ic"], a[k]["t"], "純雜訊", b[k]["ic"], b[k]["t"])
    assert a[k]["t"] > 3 and abs(b[k]["t"] or 0) < 3
X = world(.002); names, Z, Y = ml.dataset(X)
P, _ = ml.walk(ml.Linear, Z, Y, X["ok"], 240)
X2 = {k: (v.copy() if isinstance(v, np.ndarray) else v) for k, v in X.items()}
g = np.random.default_rng(9)
for k in ("O", "C"): X2[k][761:] *= g.uniform(.5, 2, X2[k][761:].shape)
_, Z2, Y2 = ml.dataset(X2); P2, _ = ml.walk(ml.Linear, Z2, Y2, X2["ok"], 240)
assert np.array_equal(P[:761], P2[:761], equal_nan=True) and not np.array_equal(P[761:], P2[761:], equal_nan=True)
print("模型測試全部通過")
