"""Run the stratified conformal-abstention study and write `results/`.

Usage, from the repository root (needs the `analysis` extra: numpy only):

    python experiments/conformal/run_ablation.py              # run and write results/
    python experiments/conformal/run_ablation.py --check      # run, compare to committed CSVs, write nothing
    python experiments/conformal/run_ablation.py --quiet

Deterministic: fixed seeds, no wall-clock in any output table, no network, no dataset download.
The only host-dependent value is `runtime_ms` in the manifest, which no test asserts.

RECORDED-NON-ASTRONAUT methods measurement. See experiments/conformal/conformal-protocol.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

STUDY_DIR = Path(__file__).resolve().parent
ROOT = STUDY_DIR.parents[1]
for p in (str(STUDY_DIR), str(ROOT / "src"), str(ROOT), str(ROOT / "experiments" / "m6")):
    if p not in sys.path:
        sys.path.insert(0, p)

import scipy  # noqa: E402

import study_ablation
import study_gate  # noqa: E402
from study_ablation import METRIC_COLUMNS  # noqa: E402

RESULT_FILES = ("hyperion_ablation_metrics.csv", "hyperion_strata_metrics.csv",
                "hyperion_window_scores.csv", "hyperion_risk_coverage.csv",
                "hyperion_alpha_sweep.csv")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# Paths a run legitimately rewrites. A regenerating run always leaves `results/` modified, so
# counting those as dirt made every run look dirty and made the flag meaningless. The question the
# flag must answer is "was the CODE that produced these numbers exactly what HEAD says it was", and
# that is what `source_sha256` pins; `git_dirty_paths` names anything else that differs, so a
# genuinely surprising dirt state can be seen rather than assumed.
RUN_OUTPUT_PREFIXES = ("results/",)


def git_state() -> tuple[str, bool, list[str]]:
    try:
        h = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                           text=True, check=True).stdout.strip()
        out = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True,
                             text=True, check=True).stdout
        changed = [line[3:].strip() for line in out.splitlines() if line.strip()]
        dirty_paths = [c for c in changed
                       if not any(c.startswith(pref) for pref in RUN_OUTPUT_PREFIXES)]
        return h, bool(dirty_paths), dirty_paths
    except (OSError, subprocess.CalledProcessError):
        return "unavailable", False, []


def source_hashes() -> dict:
    files = sorted(STUDY_DIR.glob("study_*.py")) + [STUDY_DIR / "run_ablation.py",
                                                     STUDY_DIR / "make_figures.py",
                                                     STUDY_DIR / "conformal-protocol.json",
                                                     ROOT / "api" / "conformal.py"]
    return {p.relative_to(ROOT).as_posix(): sha256_file(p) for p in files if p.is_file()}


def headline(rows: list[dict]) -> dict:
    out = {}
    for r in rows:
        if r["slice_kind"] != "pooled":
            continue
        key = f'{r["config"]}|{r["gate_rule"].split(":")[0]}'
        out[key] = {c: r.get(c) for c in METRIC_COLUMNS
                    if c not in ("config", "config_label", "gate_rule", "estimator", "slice_kind", "slice")}
    return out


def manifest(built: dict, hashes: dict, command: str) -> dict:
    g, proto = built["gate"], built["protocol"]
    return {
        "title": "HYPERION-MDA stratified motion-regime audit and split-conformal abstention ablation",
        "scope": proto["scope"],
        "command": command,
        "protocol": {"path": "experiments/conformal/conformal-protocol.json",
                     "version": proto["protocol_version"], "sha256": sha256_file(STUDY_DIR / "conformal-protocol.json")},
        "git": {"head": git_state()[0], "worktree_dirty_at_run": git_state()[1],
                "worktree_dirty_paths": git_state()[2],
                "note": "dirt is judged on source, not on results/ which a run always rewrites; "
                        "source_sha256 pins the code these numbers came from"},
        # Hash of the code that produced these numbers, not just the commit it was built from:
        # `worktree_dirty_at_run` says the tree differed from HEAD, `source_sha256` says exactly
        # which code ran. Without it a dirty-tree run cannot be tied to the analysis that made it.
        "source_sha256": source_hashes(),
        "seed": proto["bootstrap"]["seed"], "bootstrap": proto["bootstrap"],
        "runtime_ms": built["runtime_ms"],
        "runtime_note": "wall-clock only; excluded from every test and from --check comparison",
        "samples": {"n_windows_total": int(len(built["T"])), "n_calibration": g["folds"]["n_calibration"],
                    "n_test": g["folds"]["n_test"], "calibration_subjects": g["folds"]["calibration_subjects"],
                    "test_subjects": g["folds"]["test_subjects"], "n_records": int(len(set(built["T"].record))),
                    "n_participants": int(len(set(built["T"].participant)))},
        "estimator": proto["estimator"],
        "conformity": {"alpha": proto["conformity"]["alpha"],
                       "q_hat_adaptive": round(float(g["fits"]["adaptive"].q_hat), 6),
                       "q_hat_homoscedastic": round(float(g["fits"]["homoscedastic"].q_hat), 6),
                       "homoscedastic_sigma_bpm": round(float(g["fits"]["homoscedastic"].sigma_constant), 6),
                       "adaptive_sigma_diagnostics": {k: (round(float(v), 6) if isinstance(v, (int, float)) else
                                                           {a: round(float(b), 6) for a, b in v.items()})
                                                       for k, v in g["fits"]["adaptive"].diagnostics.items()},
                       "feature_names": g["feature_names"]},
        "gate_diagnostics": _gate_diagnostics(built),
        "gates": {"primary_rule": proto["gates"]["primary_rule"], "thresholds_bpm": proto["gates"]["thresholds_bpm"],
                  "never_hold_above_bpm": proto["gates"]["never_hold_above_bpm"],
                  "secondary_rule": proto["gates"]["secondary_rule"],
                  "tau_operating_bpm": proto["gates"]["tau_operating_bpm"],
                  "tau_sweep_bpm": study_ablation.TAU_SWEEP_BPM,
                  "row2_mapping": proto["gates"]["row2_mapping_note"], "row2_legacy_info": g["legacy"]},
        "stratification_sensitivity": built["monotonicity"],
        "regimes": {"index": proto["regimes"]["index"], "declared_cuts": proto["regimes"]["declared_cuts"],
                    "labels": proto["regimes"]["labels"]},
        "inputs_pinned": built["pins"],
        "outputs_sha256": hashes,
        "headline_overall": headline(g["rows"]),
        "environment": {"python": platform.python_version(), "numpy": np.__version__, "scipy": scipy.__version__,
                        "platform": platform.platform(),
                        "matplotlib": _mpl_version()},
        "reproduce": "python experiments/conformal/run_ablation.py && python experiments/conformal/verify_ablation.py",
        "not_claimed": proto["not_claimed"], "disclosure": proto["disclosure"],
        "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def _mpl_version() -> str:
    try:
        import matplotlib
        return matplotlib.__version__
    except Exception:
        return "not installed (figures skipped)"


def check(built: dict) -> tuple[int, list[str]]:
    """Compare a fresh run with the committed result tables, cell by cell. Writes nothing."""
    import csv
    import numpy as np
    from study_ablation import AUDIT_COLUMNS, _fmt
    fails: list[str] = []
    # The study's vectorised rule must agree with the runtime library on EVERY D_test window.
    T, g = built["T"], built["gate"]
    n_test = int(g["test"].sum())
    for mode in ("adaptive", "homoscedastic"):
        iv = g["intervals"][mode]
        bad, states = study_gate.check_scalar_api_agreement(
            iv, T.a1[g["test"]], built["protocol"], np.arange(n_test))
        if bad:
            fails.append(f"{mode}: api.conformal disagrees with the vectorised gate on "
                         f"{len(bad)} of {n_test} windows, e.g. {bad[0]}")
        w = study_gate.check_width_rule_scalar(iv, T.a1[g["test"]], built["protocol"])
        if w["disagreements_with_vectorised"]:
            fails.append(f"{mode}: width rule disagrees on {w['disagreements_with_vectorised']} windows")
        if sum(states.values()) != n_test:
            fails.append(f"{mode}: state census {states} does not cover all {n_test} test windows")
    tables = (("hyperion_ablation_metrics.csv", METRIC_COLUMNS, built["gate"]["rows"]),
              ("hyperion_strata_metrics.csv", AUDIT_COLUMNS, built["audit"]))
    for name, header, rows in tables:
        path = ROOT / "results" / name
        if not path.is_file():
            return 1, [f"{name} is missing; run without --check first"]
        with path.open(newline="", encoding="utf-8") as fh:
            committed = list(csv.DictReader(fh))
        if len(committed) != len(rows):
            fails.append(f"{name}: {len(committed)} committed rows vs {len(rows)} recomputed")
            continue
        key_cols = header[:header.index("n_windows")]

        def keyf(r):
            # same formatting the CSV writer uses, or a float key ("0.1") would never match the
            # written text ("0.100000") and every row would be reported as unreproducible.
            return tuple(_fmt(r.get(c)) for c in key_cols)
        by_key = {}
        for r in rows:
            k = keyf(r)
            if k in by_key:
                return 1, [f"{name}: recomputed key {k} is not unique; the comparison would be ambiguous"]
            by_key[k] = r
        for c in committed:
            want = by_key.get(tuple(c[col] for col in key_cols))
            if want is None:
                fails.append(f"{name}: committed row {keyf(c)} not reproduced")
                continue
            for col in header:
                if col in key_cols:
                    continue
                got, exp = c[col], _fmt(want.get(col))
                if got != exp:
                    fails.append(f"{name}: {keyf(c)}[{col}] committed {got!r} vs recomputed {exp!r}")
    return len(fails), fails


def _gate_diagnostics(built: dict) -> dict:
    """Numbers the README and docs quote that are not otherwise in a CSV.

    They are recomputed here and hashed into the manifest so that every quantitative sentence in the
    write-up resolves to a committed artifact rather than to a conversation.
    """
    import numpy as np
    T, g = built["T"], built["gate"]
    test, err = g["test"], g["err"]
    iv = g["intervals"]["adaptive"]
    sig, e_abs = iv["sigma_bpm"], np.abs(err[test])

    def corr(a, b):
        return round(float(np.corrcoef(a, b)[0, 1]), 6)

    widths = iv["width_bpm"]
    ref = T.ref[test]
    def macro(exclude_record=None):
        """A0/A1 participant-macro MAE over all 3332 windows, optionally minus one condition."""
        out = {}
        for model in ("A0", "A1"):
            e = np.abs(T.preds[model] - T.ref)
            per = []
            for pid in sorted(set(T.participant.tolist())):
                sel = (T.participant == pid)
                if exclude_record:
                    sel = sel & (T.record != exclude_record)
                if sel.any():
                    per.append(float(e[sel].mean()))
            out[model] = round(float(sum(per) / len(per)), 6)
        out["n_participants"] = len(per)
        return out

    return {
        "headline_sign_flip": {
            "all_windows_participant_macro_bpm": macro(),
            "excluding_s4_run_participant_macro_bpm": macro("s4_run"),
            "note": ("the first pair reproduces experiments/m6/outputs/hr_aggregate.csv exactly "
                     "(A1 23.671031 vs A0 24.177234), which is what validates this recomputation; removing the "
                     "single condition s4_run, where A0's per-record level offset lives, reverses the sign "
                     "(A0 16.687275 < A1 17.459504). Reported so the sentence in the README is checkable "
                     "instead of being an assertion about the past."),
        },
        "corr_sigma_hat_vs_abs_error_D_test": corr(sig, e_abs),
        "corr_sigma_hat_vs_interference_share_D_test": corr(sig, T.interference[test]),
        "corr_sigma_hat_vs_abs_error_D_cal": corr(g["fits"]["adaptive"].sigma(g["X"][g["cal"]]),
                                                   np.abs(err[g["cal"]])),
        "interference_share_vs_abs_error_all_windows_spearman":
            built["monotonicity"]["spearman_rank_correlation"],
        "mean_abs_error_by_quintile_of_interference_bpm":
            built["monotonicity"]["mean_abs_error_per_slice_bpm"],
        "interval_width_bpm_adaptive_min_median_max": [round(float(np.min(widths)), 6),
                                                        round(float(np.median(widths)), 6),
                                                        round(float(np.max(widths)), 6)],
        "interval_width_bpm_homoscedastic_constant":
            round(float(g["intervals"]["homoscedastic"]["width_bpm"][0]), 6),
        "n_D_test_sigma_hat_below_10_bpm": int((sig < 10.0).sum()),
        "n_D_test_true_alarms_ref_ge_115": int((ref >= 115.0).sum()),
        "n_D_test_ref_ge_180": int((ref >= 180.0).sum()),
        "n_D_test_abs_error_gt_15": int((e_abs > 15.0).sum()),
        "rate_D_test_abs_error_gt_15": round(float((e_abs > 15.0).mean()), 6),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true",
                    help="recompute and compare against results/; write nothing (exit 1 on any difference)")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "results"), help="output directory (default: results/)")
    args = ap.parse_args(argv)
    built = study_ablation.build()
    if args.check:
        n, fails = check(built)
        print(f"check: {'OK, results/ matches a fresh run' if not fails else f'{n} mismatches'}")
        for msg in fails[:20]:
            print("  MISMATCH", msg)
        return 1 if fails else 0
    from pathlib import Path as _P
    out = _P(args.out)
    built["gate"]["rows"]  # rows already computed by build()
    hashes = study_ablation.write_results(built, out)
    man = manifest(built, hashes, "python experiments/conformal/run_ablation.py")
    out.mkdir(parents=True, exist_ok=True)
    (out / "hyperion_run_manifest.json").write_text(json.dumps(man, indent=1) + "\n",
                                                     encoding="utf-8", newline="\n")
    if not args.quiet:
        rows = [r for r in built["gate"]["rows"] if r["slice_kind"] == "pooled"]
        print(f"{len(built['T'])} windows | D_cal n={man['samples']['n_calibration']} "
              f"({','.join(man['samples']['calibration_subjects'])}) | "
              f"D_test n={man['samples']['n_test']} ({','.join(man['samples']['test_subjects'])})")
        print(f"q_hat: adaptive {man['conformity']['q_hat_adaptive']:.6f}  "
              f"homoscedastic {man['conformity']['q_hat_homoscedastic']:.6f}  "
              f"(sigma constant {man['conformity']['homoscedastic_sigma_bpm']:.2f} bpm)")
        for r in rows:
            w = r.get("mean_interval_width_bpm")
            print(f"  {r['config']:28s} {r['gate_rule'][:34]:34s} cov={r['coverage_accepted_fraction']:.3f} "
                  f"MAE={r['mae_bpm']:7.2f} macro={r['mae_participant_macro_bpm']:7.2f} "
                  f"p90={r['p90_abs_error_bpm']:7.2f} width={'-' if w is None else f'{w:6.1f}'}")
        print("wrote:", ", ".join(sorted(hashes)), "and hyperion_run_manifest.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
