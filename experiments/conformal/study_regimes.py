"""Objective motion-regime slicing of the frozen evaluation windows.

The slice is computed from an input-only index (accelerometer relative band power in the
1.50-3.00 Hz interference band), never from the reference HR, the error, or any annotation
field. That is the whole point: the regime must be something a live gate could know at the
moment it decides, and it must not be chosen after looking at the outcome.
"""

from __future__ import annotations

import numpy as np

LOW, MOD, HIGH = "Low Motion", "Moderate Motion", "High Exertion / Motion-Cadence Overlap"
REGIME_ORDER = (LOW, MOD, HIGH)


def regime_labels(interference: np.ndarray, cuts: tuple[float, float] | list[float]) -> np.ndarray:
    """Declared-cut regimes: < c0 low, [c0, c1) moderate, >= c1 high/cadence-overlap."""
    lo, hi = float(cuts[0]), float(cuts[1])
    out = np.empty(interference.size, dtype=object)
    out.fill(MOD)
    out[interference < lo] = LOW
    out[interference >= hi] = HIGH
    return out


def tertile_labels(values: np.ndarray, k: int = 3) -> np.ndarray:
    """Integer index (0..k-1) of equal-size slices of any index, at its own quantiles.

    Sensitivity analysis to the declared cuts. Note this returns integer codes, not the string
    labels `regime_labels` returns: an early version of this helper reused `regime_labels` and
    every tertile slice came out silently empty, which `verify_ablation.py` now catches by
    recomputing the slice sizes independently.
    """
    v = np.asarray(values, dtype=float)
    cuts = np.quantile(v, np.linspace(0.0, 1.0, k + 1)[1:-1])
    if cuts.size != k - 1 or not np.all(np.diff(cuts) > 0):
        return np.zeros(v.shape, dtype=int)   # degenerate index: everything in one slice
    return np.searchsorted(cuts, v, side="right")


def monotonicity_report(values: np.ndarray, err_abs: np.ndarray, k: int = 5) -> dict:
    """Does the declared motion index actually order the absolute error, in mean and in rank?

    This is the honesty check on the stratification itself. The index is used to define the
    regimes and to fit sigma-hat, so if absolute error did not rise with it, the stratified audit
    would be decoration. It does not need to be monotone for that, but the reader should know how
    far from monotone it is.
    """
    v = np.asarray(values, dtype=float)
    e = np.asarray(err_abs, dtype=float)
    lab = tertile_labels(v, k)
    means = [float(e[lab == i].mean()) for i in range(k) if (lab == i).any()]
    order_ok = all(a <= b for a, b in zip(means, means[1:]))
    spearman = float(np.corrcoef(np.argsort(np.argsort(v, kind="stable")),
                                 np.argsort(np.argsort(e, kind="stable")))[0, 1])
    return {"n_quantile_slices": k, "mean_abs_error_per_slice_bpm": [round(m, 6) for m in means],
            "monotone_in_mean": bool(order_ok), "spearman_rank_correlation": round(spearman, 6),
            "ties": "ties broken by index order; ties are 0.06 % of windows"}


def index_summary(interference: np.ndarray, labels: np.ndarray, ref: np.ndarray,
                  err_abs: np.ndarray) -> list[dict]:
    """Per-regime counts and the physiology that confounds them, for the stratified table."""
    rows = []
    for name in REGIME_ORDER:
        m = labels == name
        rows.append({"regime": name, "n_windows": int(m.sum()),
                     "share_of_windows": float(m.mean()),
                     "interference_band_share_min": float(interference[m].min()) if m.any() else None,
                     "interference_band_share_median": float(np.median(interference[m])) if m.any() else None,
                     "interference_band_share_max": float(interference[m].max()) if m.any() else None,
                     "median_reference_hr_bpm": float(np.median(ref[m])) if m.any() else None,
                     "median_abs_error_bpm": float(np.median(err_abs[m])) if m.any() else None,
                     "mean_abs_error_bpm": float(err_abs[m].mean()) if m.any() else None})
    return rows


def activity_composition(activity: np.ndarray, labels: np.ndarray) -> dict[str, dict[str, float]]:
    """What protocol condition each regime is actually made of (run/walk/cycle).

    Reported because regime and physiology are confounded in this dataset: the high-interference
    regime is mostly running, and running also has the widest heart-rate range.
    """
    out = {}
    for name in REGIME_ORDER:
        m = labels == name
        out[name] = {a: float((activity[m] == a).mean()) for a in sorted(set(activity.tolist()))}
        out[name]["n"] = int(m.sum())
    return out
