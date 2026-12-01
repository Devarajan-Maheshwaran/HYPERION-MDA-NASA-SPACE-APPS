"""Generate the Markdown tables that the README and the study doc publish, straight from `results/`.

Why this exists: hand-copied decimals drift. Every numeric cell below is recomputed from the CSV cell text
and rounded to DISPLAY_DP decimals for reading (blank cells render as an em dash); the CSV itself keeps 6
decimals so the verifiers can compare exactly. Because the rounding is applied by this program and `--check`
compares the rendered document against a fresh render from the committed CSV, a displayed number cannot be
merely "close" to the artifact -- it is a deterministic function of it. The test
`experiments/conformal/tests/test_conformal_study.py::test_doc_tables_match_the_generated_tables` re-runs
this module and requires every marked table in both documents to be identical to it.

Usage:
    python experiments/conformal/make_tables.py                 # print to stdout
    python experiments/conformal/make_tables.py --write        # also write docs/assets/conformal_tables.md
    python experiments/conformal/make_tables.py --check        # fail if the documents drifted
"""

from __future__ import annotations

import argparse
import csv
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RESULTS = ROOT / "results"
DOCS = [ROOT / "README.md", HERE.parents[1] / "docs" / "CONFORMAL-ABSTENTION.md"]
DASH = "—"

BEGIN = "TABLE:{}"
MARK_BEGIN = f"<!-- BEGIN {{{{}}}} -->"


def _rows(name: str) -> list[dict]:
    with (RESULTS / name).open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _cell(v: str | None) -> str:
    """Copy the CSV text verbatim, escaping pipes so a rule string cannot break the table."""
    v = (v or "").strip()
    return DASH if v == "" else v.replace("|", "\\|")


# Display precision. The CSV keeps 6 decimals so the verifiers can compare exactly; the README and the
# study doc show 2, because a human cannot compare 20.447685 with 19.948234 across a ten-column table and
# six decimals in prose implies a precision the measurement does not have. `--check` validates the rounded
# docs against values re-derived from the full-precision CSV, so this cannot hide drift.
DISPLAY_DP = 2


def _num(v: str | None) -> str:
    """Round a numeric CSV cell for display. Non-numeric cells pass through untouched."""
    v = (v or "").strip()
    if v == "":
        return DASH
    try:
        x = float(v)
    except ValueError:
        return _cell(v)
    if not math.isfinite(x):
        return _cell(v)
    out = f"{x:.{DISPLAY_DP}f}"
    # avoid "-0.00" and keep integers looking like integers only when they are counts
    if out.startswith("-0.00"):
        out = "0.00"
    return out


CONFIG_LABEL = {  # display names only; the CSV column config_label stays the authority
    "R1_unconstrained": "R1 Unconstrained",
    "R2_legacy_hardcoded": "R2 Legacy `if`/`else`",
    "R3_homoscedastic_conformal": "R3 Homoscedastic conformal",
    "R4_adaptive_conformal": "R4 Adaptive conformal",
    "R3_homoscedastic": "R3 Homoscedastic",
    "R4_adaptive": "R4 Adaptive",
}


def _table(header: list[str], align: list[str], body: list[list[str]]) -> str:
    out = ["| " + " | ".join(header) + " |",
           "| " + " | ".join(a for a in align) + " |"]
    out += ["| " + " | ".join(r) + " |" for r in body]
    return "\n".join(out)


def strata() -> str:
    """Stratified failure audit: one row per slice, A1 and the no-signal baseline A0 side by side."""
    rows = _rows("hyperion_strata_metrics.csv")
    order = [("pooled", "All windows (pooled as in the original finding)"),
             ("declared_regime", "Low Motion"),
             ("declared_regime", "Moderate Motion"),
             ("declared_regime", "High Exertion / Motion-Cadence Overlap"),
             ("tertile_sensitivity", "motion tertile 1"),
             ("tertile_sensitivity", "motion tertile 2"),
             ("tertile_sensitivity", "motion tertile 3"),
             ("protocol_activity", "walk"), ("protocol_activity", "run"),
             ("protocol_activity", "low_resistance_bike"), ("protocol_activity", "high_resistance_bike")]
    idx = {(r["slice_kind"], r["slice"], r["model"]): r for r in rows}
    body = []
    for kind, label in order:
        a1, a0 = idx.get((kind, label, "A1")), idx.get((kind, label, "A0"))
        if not a1:
            continue
        name = f"`{label}` (protocol label)" if kind == "protocol_activity" else label
        body.append([name, _num(a1["n_windows"]), _num(a1["mae_bpm"]),
                     _num(a1["mae_offset_corrected_bpm"]), _num(a1["share_of_total_abs_error"]),
                     _num(a1["p90_abs_error_bpm"]), _num(a1["median_reference_hr_bpm"]),
                     _num(a1["run_share"]), _num(a0["mae_bpm"]) if a0 else DASH])
    header = ["Slice", "n", "A1 MAE", "A1 offset-corrected MAE", "share of total abs. error", "A1 p90",
              "median ref HR", "run share", "A0 MAE"]
    return _table(header, [":---"] + ["---:"] * 8, body)


def strata_compact() -> str:
    """The three declared motion regimes only: the audit a reader needs, without the sensitivity slices.

    Same CSV, same rounding, same generator as `strata`; this is a narrower view, not a different analysis.
    """
    rows = _rows("hyperion_strata_metrics.csv")
    order = [("pooled", "All windows (pooled as in the original finding)"),
             ("declared_regime", "Low Motion"),
             ("declared_regime", "Moderate Motion"),
             ("declared_regime", "High Exertion / Motion-Cadence Overlap")]
    idx = {(r["slice_kind"], r["slice"], r["model"]): r for r in rows}
    body = []
    for kind, label in order:
        a1, a0 = idx.get((kind, label, "A1")), idx.get((kind, label, "A0"))
        if not a1:
            continue
        shown = "All windows (pooled)" if kind == "pooled" else label
        body.append([shown, _num(a1["n_windows"]), _num(a1["mae_bpm"]),
                     _num(a0["mae_bpm"]) if a0 else DASH])
    return _table(["Slice", "Windows", "Pipeline MAE (bpm)", "No-signal baseline MAE (bpm)"],
                  [":---", "---:", "---:", "---:"], body)


def _rule_prefix(rule: str) -> str:
    """Which abstention rule a row used; rows without a rule keep their own prefix."""
    if rule.startswith("straddle"):
        return "straddle"
    if rule.startswith("width"):
        return "width"
    return rule.split(":", 1)[0]


def ablation() -> str:
    """The four-row ablation, pooled over D_test, both abstention rules."""
    rows = [r for r in _rows("hyperion_ablation_metrics.csv") if r["slice_kind"] == "pooled"]
    order = [("R1_unconstrained", "straddle"), ("R2_legacy_hardcoded", "straddle"),
             ("R3_homoscedastic_conformal", "straddle"), ("R4_adaptive_conformal", "straddle"),
             ("R3_homoscedastic_conformal", "width"), ("R4_adaptive_conformal", "width")]
    idx, first = {}, {}
    for r in rows:
        idx[(r["config"], _rule_prefix(r["gate_rule"]))] = r
        first.setdefault(r["config"], r)
    aurc = {"R1_unconstrained": None}
    fm = (ROOT / "docs" / "assets" / "conformal_figures_manifest.json")
    if fm.is_file():
        import json
        notes = json.loads(fm.read_text(encoding="utf-8"))["outputs"]["risk_coverage_curve.svg"]["notes"]
        aurc = {k: f"{v['aurc_mae_bpm']:.6f}" for k, v in notes.items() if isinstance(v, dict) and "aurc_mae_bpm" in v}
    body = []
    for cfg, rule in order:
        r = idx.get((cfg, rule)) or (first.get(cfg) if rule == "straddle" else None)
        if not r:
            continue
        ci = (f"{_num(r['mae_ci_low_bpm'])}, {_num(r['mae_ci_high_bpm'])}"
              if r["mae_ci_low_bpm"] else DASH)
        macro = _num(r["mae_participant_macro_bpm"])
        body.append([CONFIG_LABEL.get(cfg, cfg),
                     _cell(r["gate_rule"]), _num(r["coverage_accepted_fraction"]), _num(r["mae_bpm"]),
                     f"{macro} [{ci}]" if macro != DASH else DASH,
                     _num(r["p90_abs_error_bpm"]), _num(r["mean_interval_width_bpm"]),
                     _num(r["empirical_coverage_of_nominal_interval"]),
                     _num(r["decision_flip_rate"]), _num(r["true_alarms_held"]),
                     _num(aurc.get(cfg))])
    header = ["Config", "Gate rule", "Coverage", "Accepted MAE", "Participant-macro MAE [95 % CI]",
              "p90 abs. error", "Mean interval width", "Empirical coverage of the nominal interval",
              "Decision flip", "True alarms held", "AURC"]
    return _table(header, [":---", ":---"] + ["---:"] * 9, body)


def regime_r4() -> str:
    rows = [r for r in _rows("hyperion_ablation_metrics.csv")
            if r["config"] == "R4_adaptive_conformal" and _rule_prefix(r["gate_rule"]) == "straddle"
            and r["slice_kind"] == "declared_regime"]
    body = [[r["slice"], _num(r["n_windows"]), _num(r["coverage_accepted_fraction"]), _num(r["mae_bpm"]),
             _num(r["mean_interval_width_bpm"]), _num(r["empirical_coverage_of_nominal_interval"]),
             _num(r["decision_flip_rate"]), _num(r["true_alarms_held"])] for r in rows]
    header = ["Regime", "n", "Coverage", "Accepted MAE", "Mean interval width", "Empirical coverage",
              "Decision flip", "True alarms held"]
    return _table(header, [":---"] + ["---:"] * 7, body)


def alpha_sweep() -> str:
    rows = _rows("hyperion_alpha_sweep.csv")
    by = {}
    for r in rows:
        if _rule_prefix(r["gate_rule"]) == "straddle":
            by.setdefault(r["alpha"], {})[r["config"]] = r
    header = ["α", "q̂ R3 / R4", "width R3 / R4 (bpm)", "coverage R3 / R4", "accepted MAE R3 / R4",
              "empirical 90 % coverage R3 / R4", "true alarms held R3 / R4"]
    body = []
    for a in sorted(by, key=float):
        def get(pref):
            return next((v for k, v in by[a].items() if k.startswith(pref)), None)
        r3, r4 = get("R3"), get("R4")
        if not (r3 and r4):
            continue
        def pair(k):
            return f"{_num(r3[k])} / {_num(r4[k])}"
        body.append([f"{float(a):.2f}", pair("q_hat"), pair("mean_interval_width_bpm"),
                     pair("coverage_accepted_fraction"), pair("mae_bpm"),
                     pair("empirical_coverage_of_nominal_interval"), pair("true_alarms_held")])
    return _table(header, [":---"] + ["---:"] * 6, body)


TABLES = {"strata": strata, "strata-compact": strata_compact, "ablation": ablation,
          "regime-r4": regime_r4, "alpha-sweep": alpha_sweep}


def render() -> str:
    blocks = []
    for name, fn in TABLES.items():
        blocks.append(f"<!-- BEGIN {name} (generated by experiments/conformal/make_tables.py; do not edit) -->\n"
                      f"{fn()}\n"
                      f"<!-- END {name} -->")
    return "\n\n".join(blocks) + "\n"


def extract(doc_text: str, name: str) -> str | None:
    """The table body between the BEGIN/END markers of `name`, or None if the doc has no such block."""
    begin, end = f"<!-- BEGIN {name}", f"<!-- END {name} -->"
    i = doc_text.find(begin)
    if i < 0:
        return None
    j = doc_text.find("-->\n", i)
    k = doc_text.find(end, i)
    if j < 0 or k < 0:
        return None
    return doc_text[j + 4:k].strip("\n")


def check() -> list[str]:
    generated = {name: fn() for name, fn in TABLES.items()}
    problems: list[str] = []
    for doc in DOCS:
        if not doc.is_file():
            continue
        text = doc.read_text(encoding="utf-8")
        for name, table in generated.items():
            found = extract(text, name)
            if found is None:
                continue
            if found.strip() != table.strip():
                problems.append(f"{doc.name}: table '{name}' has drifted from results/")
        for name in TABLES:
            # Match the FULL marker line: "<!-- BEGIN strata" is a prefix of "<!-- BEGIN strata-compact",
            # so a substring test reports a phantom drift for one table whenever another starts with it.
            begins = len(re.findall(rf"<!-- BEGIN {re.escape(name)} \(generated by [^)]*\) -->", text))
            ends = text.count(f"<!-- END {name} -->")
            if begins != ends:
                problems.append(f"{doc.name}: table '{name}' has {begins} BEGIN and {ends} END markers")
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--write", action="store_true", help="write docs/assets/conformal_tables.md")
    ap.add_argument("--check", action="store_true", help="fail if a document's table drifted")
    ap.add_argument("--only", default=None, help="print a single table by name")
    args = ap.parse_args(argv)
    if args.only:
        print(TABLES[args.only]())
        return 0
    if args.check:
        problems = check()
        for p in problems:
            print("DRIFT", p)
        print(f"check: {'OK, every marked table matches results/' if not problems else f'{len(problems)} drifted'}")
        return 1 if problems else 0
    out = render()
    print(out)
    if args.write:
        dest = ROOT / "docs" / "assets" / "conformal_tables.md"
        dest.write_text("# Generated tables for the README and docs/CONFORMAL-ABSTENTION.md\n\n"
                        "Reproduce with `python experiments/conformal/make_tables.py --write`. The documents\n"
                        "embed these blocks verbatim between their BEGIN/END markers; a test asserts they match.\n\n"
                        + out, encoding="utf-8", newline="\n")
        print("wrote", dest, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
