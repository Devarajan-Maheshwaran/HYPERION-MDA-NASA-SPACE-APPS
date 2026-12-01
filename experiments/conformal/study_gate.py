"""Signal-aware split conformal calibration and the four gate configurations.

The conformal primitives are imported from `api/conformal.py` — the same code the workstation
runs — so the study and the product can never disagree about what the quantile means. Only
this addition changes how sigma is produced: it is fitted on the calibration fold, from input
measurements alone, and it is never given an error from the test fold.

Nothing here touches `api/gates.py`; the legacy constants are read for the decision lines only.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from api.conformal import decision_state, normalised_scores, split_conformal_quantile, width_state

FLOOR_BPM_DEFAULT = 1.0
RIDGE_LAMBDA = 1.0


@dataclass
class ConformalFit:
    """Everything estimated on D_cal, and nothing else."""
    mode: str                                  # 'adaptive' | 'homoscedastic'
    alpha: float
    q_hat: float
    n_calibration: int
    mean: np.ndarray = field(repr=False, default=None)     # feature standardisation (adaptive)
    sd: np.ndarray = field(repr=False, default=None)
    coef: np.ndarray = field(repr=False, default=None)     # theta0, then one per feature
    sigma_constant: float | None = None                    # homoscedastic scale
    floor_bpm: float = FLOOR_BPM_DEFAULT                   # guard rail, applied wherever sigma is read
    feature_names: list = field(default_factory=list)
    fit_r2_on_calibration: float | None = None
    calibration_median_score: float | None = None

    def sigma(self, X: np.ndarray) -> np.ndarray:
        if self.mode == "homoscedastic":
            return np.full(X.shape[0], float(self.sigma_constant))
        Z = (X - self.mean) / self.sd
        # the floor is applied here and nowhere else, so the interval arithmetic and the
        # calibration scores can never drift apart if the guard rail ever binds
        return np.maximum(np.exp(self.coef[0] + Z @ self.coef[1:]), self.floor_bpm)


def fit_sigma(X_cal: np.ndarray, abs_err_cal: np.ndarray, floor_bpm: float,
              lam: float = RIDGE_LAMBDA, feature_names=None) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict]:
    """Ridge fit of log|e| on the artifact features, calibration rows only.

    log-link keeps sigma positive without a clamp doing the work; the floor is applied after
    the exponential so it is a physical lower bound (1 bpm) rather than a numerical one.
    """
    mean = X_cal.mean(axis=0)
    sd = X_cal.std(axis=0)
    sd = np.where(sd > 0, sd, 1.0)
    Z = (X_cal - mean) / sd
    target = np.log(np.maximum(abs_err_cal, 1e-3))
    A = Z.T @ Z + lam * np.eye(Z.shape[1])
    coef_no_int = np.linalg.solve(A, Z.T @ (target - target.mean()))
    coef = np.concatenate([[float(target.mean())], coef_no_int])
    pred = coef[0] + Z @ coef_no_int
    resid = target - pred
    diag = {"r2": float(1.0 - resid.var() / target.var()) if target.var() > 0 else None,
            "coef_intercept_bpm_log": float(coef[0]),
            "coef_standardised": {n: float(c) for n, c in zip(feature_names or [], coef_no_int)},
            "sigma_min_bpm": float(np.exp(pred).min()), "sigma_max_bpm": float(np.exp(pred).max())}
    return coef, mean, sd, diag


def calibrate(X: np.ndarray, err: np.ndarray, cal_mask: np.ndarray, alpha: float,
              mode: str, floor_bpm: float = FLOOR_BPM_DEFAULT,
              feature_names: list | None = None) -> ConformalFit:
    """Fit sigma_hat and q_hat on D_cal. `err` is signed; only |err| on D_cal is ever read."""
    e_cal = np.abs(err[cal_mask])
    n_cal = int(cal_mask.sum())
    if mode == "homoscedastic":
        coef = mean = sd = None
        const = float(np.median(e_cal))
        diag = {"constant_sigma_bpm": const}
    elif mode == "adaptive":
        coef, mean, sd, diag = fit_sigma(X[cal_mask], e_cal, floor_bpm, feature_names=feature_names)
        const = None
    else:
        raise ValueError(f"unknown mode {mode!r}")
    # Built first, then used to score: `fit.sigma` is the single definition of sigma-hat, so the
    # calibration scores and the interval widths cannot drift apart (the floor is inside it).
    fit = ConformalFit(mode=mode, alpha=float(alpha), q_hat=float("nan"), n_calibration=n_cal,
                       mean=mean, sd=sd, coef=coef, sigma_constant=const, floor_bpm=float(floor_bpm),
                       feature_names=list(feature_names or []), fit_r2_on_calibration=diag.get("r2"))
    sigma_cal = (np.full(n_cal, const) if mode == "homoscedastic" else fit.sigma(X[cal_mask]))
    scores = normalised_scores(err[cal_mask], sigma_cal)      # s_i = |y_i - y_hat_i| / sigma_hat(x_i)
    if len(scores) != len(e_cal):
        raise AssertionError("a calibration row was dropped from the score list")
    fit.q_hat = float(split_conformal_quantile(scores, alpha))
    fit.n_calibration = len(scores)
    fit.calibration_median_score = float(np.median(scores))
    fit.diagnostics = dict(diag, sigma_min_bpm=float(sigma_cal.min()), sigma_max_bpm=float(sigma_cal.max()))
    fit.diagnostics["floor_binding_count"] = int((sigma_cal == fit.floor_bpm).sum())
    fit.diagnostics["empirical_coverage_on_D_cal"] = float(np.mean(np.abs(e_cal) <= fit.q_hat * sigma_cal))
    return fit


def decide(X: np.ndarray, yhat: np.ndarray, fit: ConformalFit, protocol: dict) -> dict:
    """C(x) for every window plus both abstention rules and the resulting alarm states."""
    g = protocol["gates"]
    thresholds = [float(t) for t in g["thresholds_bpm"]]
    never_hold = float(g["never_hold_above_bpm"])
    tau = float(g["tau_operating_bpm"])
    sigma = fit.sigma(X)
    half = fit.q_hat * sigma
    lower, upper = yhat - half, yhat + half
    keep = straddle_keep(lower, upper, yhat, thresholds, never_hold)
    return {"sigma_bpm": sigma, "q_hat": fit.q_hat, "half_width_bpm": half, "lower": lower,
            "upper": upper, "width_bpm": 2.0 * half, "thresholds_bpm": thresholds,
            "keep_straddle": keep, "keep_width_tau": 2.0 * half <= tau,
            "state_straddle": state_of(keep, lower, yhat, thresholds),
            "state_width": state_of(2.0 * half <= tau, lower, yhat, thresholds)}


def straddle_keep(lower: np.ndarray, upper: np.ndarray, yhat: np.ndarray,
                  thresholds: list[float], never_hold_above: float) -> np.ndarray:
    """True = the alarm may speak. False = hold, because C(x) crosses a line it would act on.

    The vectorised form of api.conformal.decision_state; test_scalar_api_agreement asserts on
    real windows that the two never diverge, which is what keeps the study honest about the
    rule the product would actually run.
    """
    keep = np.ones(yhat.size, dtype=bool)
    for t in thresholds:
        keep &= ~((lower < t) & (upper >= t))
    keep |= (yhat >= never_hold_above)          # the never-hold bound outranks the gate
    return keep


def state_of(keep: np.ndarray, lower: np.ndarray, yhat: np.ndarray,
             thresholds: list[float]) -> np.ndarray:
    """ACTIVE / NOMINAL / ABSTAIN (HOLD) per window, the labels the animation shows."""
    out = np.full(yhat.size, "NOMINAL", dtype=object)
    if thresholds:
        out[lower >= min(thresholds)] = "ACTIVE"
    out[~keep] = "ABSTAIN (HOLD)"
    return out


def legacy_keep(T, protocol: dict) -> tuple[np.ndarray, dict]:
    """Row 2: the repository's own recorded-lane signal-quality gate.

    api/gates.gate1_sensor on the recorded lane has exactly one live criterion — the dataset
    RR-interval screen — so the faithful accept/abstain mapping is `rr_screen_ok`. Gates 2 and
    3 cannot fire on committed windows (they need the per-second waveform and manual-exam
    freshness, neither of which is in the repository); the protocol records that as a finding.
    """
    keep = T.rr_screen_ok.astype(bool)
    info = {"criterion": "RECORDED_RR_SCREEN (api/gates.gate1_sensor recorded-lane branch)",
            "n_abstained": int((~keep).sum()), "constants_used": ["rr_screen_ok"]}
    return keep, info


# ---- self-check helpers -------------------------------------------------------------

def check_scalar_api_agreement(iv: dict, yhat: np.ndarray, protocol: dict,
                               sample_idx: np.ndarray) -> tuple[list[str], dict]:
    """Re-derive sampled decisions through `api.conformal` and compare with the vectorised rule.

    Returns the list of disagreements (empty means agreement) plus counts, so a caller can assert
    on both. This is the guard that the study measures the gate the product would run.
    """
    g = protocol["gates"]
    thresholds = [float(t) for t in g["thresholds_bpm"]]
    never_hold = float(g["never_hold_above_bpm"])
    bad, states = [], {"ACTIVE": 0, "NOMINAL": 0, "ABSTAIN (HOLD)": 0, "UNKNOWN": 0}
    if sample_idx is not None and len(sample_idx) != yhat.size:
        pass          # an explicit sample is allowed; every row is the default from run_ablation
    for i in sample_idx:
        got = decision_state(float(yhat[i]), float(iv["q_hat"]), float(iv["sigma_bpm"][i]),
                             thresholds=thresholds, never_hold_above=never_hold)
        states[got["state"]] = states.get(got["state"], 0) + 1
        # `abstain` (runtime library) and `keep_straddle` (study) are complements, not equal.
        if bool(got["abstain"]) == bool(iv["keep_straddle"][i]):
            bad.append(f"window {i}: api.conformal abstain={got['abstain']} vs vectorised "
                       f"{bool(iv['keep_straddle'][i])}")
        if got["state"] != str(iv["state_straddle"][i]):
            bad.append(f"window {i}: api.conformal state={got['state']} vs vectorised "
                       f"{iv['state_straddle'][i]}")
    return bad, states


def check_width_rule_scalar(iv: dict, yhat: np.ndarray, protocol: dict) -> dict:
    """The fixed-width rule recomputed row by row through `api.conformal.width_state`."""
    tau = float(protocol["gates"]["tau_operating_bpm"])
    abstains = [width_state(float(yhat[i]), float(iv["q_hat"]), float(iv["sigma_bpm"][i]), tau)["abstain"]
                for i in range(yhat.size)]
    return {"tau_bpm": tau, "n_abstained": int(sum(abstains)),
            # same complement relation as check_scalar_api_agreement: abstain == not keep
            "disagreements_with_vectorised": int(sum(a == b for a, b in zip(abstains, iv["keep_width_tau"])))}
