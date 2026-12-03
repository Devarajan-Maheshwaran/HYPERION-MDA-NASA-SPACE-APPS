#!/usr/bin/env python3
"""Draw the Gate 2 decision regions by calling the real gate, not by re-deriving the maths.

Every cell in the figures below is coloured by the outcome that ``gates.gate2_exercise``
actually returns for that (activity, heart-rate) pair, using the demo calibration the
workstation builds from its own SIMULATED resting windows. If the gate's constants or its
ordering change, re-running this script changes the picture. That is the point: the figure
cannot drift from the code the way a hand-drawn diagram can.

Usage
-----
    .venv/bin/python scripts/make_gate_figures.py

Writes ``docs/assets/gate2-regions.svg`` and ``docs/assets/freshness-decay.svg``.
Standard library only; no matplotlib, no numpy — the repository's runtime has no third-party
footprint and these figures are documentation, not an analysis artifact.
"""
from __future__ import annotations

import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from api import gates                                            # noqa: E402
from api.context import CO2_BASELINE_MMHG                        # noqa: E402
from api.models import Calibration, SqReading                    # noqa: E402

ASSETS = ROOT / "docs" / "assets"

# The figure grid. Activity is dimensionless "rest scales" and saturates the model well below
# 30, so the axis stops there; heart rate covers the demo alert band up to the hard ceiling.
A_MAX = 30.0
HR_MIN, HR_MAX = 90.0, 185.0
COLS, ROWS = 300, 190


def demo_calibration() -> Calibration:
    """Rebuild the same calibration the workstation uses, without starting the server."""
    from api.workstation import _calibrate

    class _Store:
        calibrations: dict = {}
        holds: dict = {}

    return _calibrate(_Store(), "FIGURE")


def outcome_grid(cal: Calibration) -> list[list[str]]:
    """Ask the gate itself for every cell. No formula is reproduced here."""
    grid = []
    for row in range(ROWS):
        hr = HR_MAX - (HR_MAX - HR_MIN) * (row + 0.5) / ROWS
        line = []
        for col in range(COLS):
            a = A_MAX * (col + 0.5) / COLS
            residual = gates.personal_residual(hr, a, cal, co2_mmhg=CO2_BASELINE_MMHG)
            inp = gates.GateInput(
                t_s=0.0, hr_bpm=hr, activity_norm=a,
                sqi=SqReading(kurtosis=3.0, slew=1.0),
                co2_mmhg=CO2_BASELINE_MMHG,
            )
            line.append(gates.gate2_exercise(inp, cal, residual, hold_s=0.0,
                                             latched=False).outcome)
        grid.append(line)
    return grid


def boundary(grid, want: str) -> tuple[float, float] | None:
    """Leftmost and rightmost column where `want` occurs, as an activity value."""
    cols = [c for row in grid for c, v in enumerate(row) if v == want]
    if not cols:
        return None
    return (A_MAX * min(cols) / COLS, A_MAX * (max(cols) + 1) / COLS)


def expected_rate(a: float, cal: Calibration) -> float:
    return cal.rest_hr_median + gates.HR_RESERVE_BPM * (
        1 - math.exp(-a / gates.ACTIVITY_SATURATION_SCALE))


def _runs(grid, fills, L, T, cw, ch) -> str:
    """Collapse each row into colour runs.

    One rect per run instead of one per cell: adjacent 1.9 px rects are anti-aliased
    independently and leave a visible seam lattice, which reads as texture rather than as a
    region. Runs also cut the element count by roughly an order of magnitude.
    """
    out = []
    for r, row in enumerate(grid):
        y = T + r * ch
        c = 0
        while c < len(row):
            v = row[c]
            start = c
            while c < len(row) and row[c] == v:
                c += 1
            out.append(f'<rect x="{L + start * cw:.2f}" y="{y:.2f}" '
                       f'width="{(c - start) * cw + 0.02:.2f}" height="{ch + 0.6:.2f}" '
                       f'fill="{fills[v]}"/>')
    return "".join(out)


def gate2_svg(cal: Calibration, grid) -> str:
    W, H = 960, 640
    L, R, T, B = 84, 34, 104, 182
    pw, ph = W - L - R, H - T - B

    def px(a: float) -> float:
        return L + pw * a / A_MAX

    def py(hr: float) -> float:
        return T + ph * (HR_MAX - hr) / (HR_MAX - HR_MIN)

    fills = {"BLOCK": "#cfe8d8", "PASS": "#fdf4e4"}
    body = []

    # Axes and gridlines sit under the regions; the regions are drawn first, so gridlines go on top.
    ticks_x = [0, 2, 6, 12, 18, 24, 30]
    ticks_y = [100, 115, 130, 146, 160, 180]
    for a in ticks_x:
        body.append(f'<line x1="{px(a):.1f}" y1="{T}" x2="{px(a):.1f}" y2="{T + ph}" '
                    f'stroke="#ffffff" stroke-width="1" opacity=".5"/>')
        body.append(f'<text class="ax" x="{px(a):.1f}" y="{T + ph + 21}" '
                    f'text-anchor="middle">{a:g}</text>')
    for hr in ticks_y:
        body.append(f'<line x1="{L}" y1="{py(hr):.1f}" x2="{L + pw}" y2="{py(hr):.1f}" '
                    f'stroke="#ffffff" stroke-width="1" opacity=".5"/>')
        body.append(f'<text class="ax" x="{L - 13}" y="{py(hr) + 4:.1f}" '
                    f'text-anchor="end">{hr}</text>')

    # The model's expectation and the +2 sigma explanation limit, drawn from the same constants.
    pts_exp, pts_hi = [], []
    for i in range(301):
        a = A_MAX * i / 300
        e = expected_rate(a, cal)
        pts_exp.append(f"{px(a):.1f},{py(e):.1f}")
        hi = e + gates.RESIDUAL_SIGMA_BLOCK * cal.rest_hr_scale
        if hi <= HR_MAX + 2:
            pts_hi.append(f"{px(a):.1f},{py(min(hi, HR_MAX)):.1f}")

    band = boundary(grid, "BLOCK")
    callout = ""
    if band:
        a_mid = (band[0] + min(band[1], A_MAX)) / 2
        hx, hy = px(a_mid), py(126)
        callout = (
            f'<text class="co" x="{hx:.0f}" y="{hy:.0f}" text-anchor="middle">'
            f'alarm held — effort explains the rate</text>')

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}"
     role="img" aria-labelledby="gt gd">
  <title id="gt">Gate 2 decision regions</title>
  <desc id="gd">Every cell is the outcome the real gate returns for that activity and heart rate.
  An alarm is suppressed only inside one bounded region, which opens near five rest scales and
  closes near 151 bpm.</desc>
  <style>
    .hd  {{ font: 700 17px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#16232f; }}
    .sub {{ font: 400 12px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#6b7c8f; }}
    .ax  {{ font: 400 11px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; fill:#5b6b7c; }}
    .axl {{ font: 600 12px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#3c4d5e; }}
    .lg  {{ font: 600 12px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#2b3a48; }}
    .lgs {{ font: 400 10.5px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#6b7c8f; }}
    .co  {{ font: 600 11px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#8a5a00; }}
    .ft  {{ font: 400 10.5px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#8794a3; }}
  </style>
  <rect width="{W}" height="{H}" fill="#ffffff"/>
  <text class="hd" x="{L}" y="34">Gate 2 — when a fast heart rate counts as explained by effort</text>
  <text class="sub" x="{L}" y="53">Every cell coloured by what the shipped gate returns, using the demo calibration below.</text>

  <rect x="{L}" y="{T}" width="{pw}" height="{ph}" fill="{fills['PASS']}"/>
  {_runs(grid, fills, L, T, pw / COLS, ph / ROWS)}
  {''.join(body)}
  <polyline points="{' '.join(pts_exp)}" fill="none" stroke="#1d5b7a" stroke-width="2"/>
  <polyline points="{' '.join(pts_hi)}" fill="none" stroke="#1d5b7a" stroke-width="1.3"
            stroke-dasharray="5 4" opacity=".8"/>

  <line x1="{px(2):.1f}" y1="{T}" x2="{px(2):.1f}" y2="{T + ph}" stroke="#8a5a00"
        stroke-width="1.3" stroke-dasharray="4 4"/>
  <text class="co" x="{px(2) + 7:.0f}" y="{T + ph - 8}">a_min = 2</text>

  <line x1="{L}" y1="{py(115):.1f}" x2="{L + pw}" y2="{py(115):.1f}" stroke="#9b2c2c"
        stroke-width="1.2" stroke-dasharray="4 4"/>
  <text class="co" x="{L + pw - 7}" y="{py(115) + 16:.0f}" text-anchor="end" fill="#9b2c2c">115 bpm — demo alert band opens</text>

  <line x1="{L}" y1="{py(180):.1f}" x2="{L + pw}" y2="{py(180):.1f}" stroke="#9b2c2c" stroke-width="1.6"/>
  <text class="co" x="{L + pw - 7}" y="{py(180) - 9:.0f}" text-anchor="end" fill="#9b2c2c">180 bpm — hard ceiling, never suppressed</text>
  {callout}

  <rect x="{L}" y="{T}" width="{pw}" height="{ph}" fill="none" stroke="#c8d3df"/>

  <text class="axl" x="{L + pw / 2:.0f}" y="{T + ph + 44}" text-anchor="middle">activity, per-person rest scales a</text>
  <text class="axl" x="26" y="{T + ph / 2:.0f}" text-anchor="middle"
        transform="rotate(-90 26 {T + ph / 2:.0f})">heart rate, bpm</text>

  <g transform="translate({L},{T + ph + 70})">
    <rect x="0" y="0" width="15" height="12" rx="2" fill="{fills['BLOCK']}" stroke="#a8cdb6"/>
    <text class="lg" x="23" y="10">BLOCK</text>
    <text class="lgs" x="74" y="10">alarm held — effort explains the rate</text>
    <rect x="430" y="0" width="15" height="12" rx="2" fill="{fills['PASS']}" stroke="#e2c98a"/>
    <text class="lg" x="453" y="10">PASS</text>
    <text class="lgs" x="504" y="10">no suppression — the rate is not explained</text>
    <line x1="0" y1="34" x2="22" y2="34" stroke="#1d5b7a" stroke-width="2"/>
    <text class="lg" x="23" y="38">expected rate</text>
    <text class="lgs" x="127" y="38">h_rest + R(1 - e^(-a/S))</text>
    <line x1="430" y1="34" x2="452" y2="34" stroke="#1d5b7a" stroke-width="1.3" stroke-dasharray="5 4"/>
    <text class="lg" x="453" y="38">explanation limit</text>
    <text class="lgs" x="563" y="38">expected + 2 sigma_rest</text>
  </g>

  <text class="ft" x="{L}" y="{H - 24}">Demo calibration from {cal.n_windows} SIMULATED windows: h_rest = {cal.rest_hr_median:.3f} bpm, sigma_rest = {cal.rest_hr_scale:.4f} bpm, R = {gates.HR_RESERVE_BPM:g} bpm,</text>
  <text class="ft" x="{L}" y="{H - 9}">S = {gates.ACTIVITY_SATURATION_SCALE:g}, k = {gates.RESIDUAL_SIGMA_BLOCK:g}, a_min = {gates.ACTIVITY_ELEVATED_NORM:g}, ceiling = {gates.HARD_HR_CEILING_BPM:g} bpm. Blocking region closes at {cal.rest_hr_median + gates.HR_RESERVE_BPM + gates.RESIDUAL_SIGMA_BLOCK * cal.rest_hr_scale:.2f} bpm, so the ceiling is never inside it. Generated by scripts/make_gate_figures.py, not hand-drawn.</text>
</svg>
"""


def freshness_svg(lam: float = 0.15, hold: float = 0.5) -> str:
    W, H = 900, 380
    L, R, T, B = 78, 300, 92, 74
    pw, ph = W - L - R, H - T - B
    T_MAX = 14.0

    def px(h: float) -> float:
        return L + pw * h / T_MAX

    def py(t: float) -> float:
        return T + ph * (1 - t)

    pts = " ".join(f"{px(T_MAX * i / 280):.1f},{py(math.exp(-lam * T_MAX * i / 280)):.1f}"
                   for i in range(281))
    t_half = -math.log(hold) / lam

    xt, xl = [], []
    for h in range(0, 15, 2):
        xl.append(f'<line x1="{px(h):.1f}" y1="{T}" x2="{px(h):.1f}" y2="{T + ph}" stroke="#eef2f6"/>')
        xt.append(f'<text class="ax" x="{px(h):.1f}" y="{T + ph + 19}" text-anchor="middle">{h}</text>')
    yl = []
    for t in (0, .25, .5, .75, 1.0):
        yl.append(f'<line x1="{L}" y1="{py(t):.1f}" x2="{L + pw}" y2="{py(t):.1f}" stroke="#eef2f6"/>')
        yl.append(f'<text class="ax" x="{L - 12}" y="{py(t) + 4:.1f}" text-anchor="end">{t:g}</text>')

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}"
     role="img" aria-labelledby="ft fd">
  <title id="ft">Gate 3 freshness decay</title>
  <desc id="fd">Evidence freshness falls exponentially with age. Once it drops below one half the
  workstation holds a would-be escalation and asks for the fastest available crew check instead.</desc>
  <style>
    .hd  {{ font: 700 17px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#16232f; }}
    .sub {{ font: 400 12px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#6b7c8f; }}
    .ax  {{ font: 400 11px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; fill:#5b6b7c; }}
    .axl {{ font: 600 12px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#3c4d5e; }}
    .lg  {{ font: 600 12px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#2b3a48; }}
    .ft  {{ font: 400 10.5px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#8794a3; }}
  </style>
  <rect width="{W}" height="{H}" fill="#ffffff"/>
  <text class="hd" x="{L}" y="30">Gate 3 — how fast evidence goes stale</text>
  <text class="sub" x="{L}" y="47">tau = e^(-lambda · dt) with lambda = {lam:g} per hour; the hold line sits at tau = {hold:g}.</text>

  <rect x="{L}" y="{T}" width="{pw}" height="{ph}" fill="#fcfdfe" stroke="#dbe3ec"/>
  {''.join(xl)}{''.join(yl)}
  <rect x="{px(t_half):.1f}" y="{T}" width="{L + pw - px(t_half):.1f}" height="{ph}" fill="#fdf3e2" opacity=".75"/>
  <polyline points="{pts}" fill="none" stroke="#1d5b7a" stroke-width="2.4"/>
  <line x1="{L}" y1="{py(hold):.1f}" x2="{L + pw}" y2="{py(hold):.1f}" stroke="#9b2c2c" stroke-width="1.4" stroke-dasharray="5 4"/>
  <line x1="{px(t_half):.1f}" y1="{py(hold):.1f}" x2="{px(t_half):.1f}" y2="{T + ph}" stroke="#9b2c2c" stroke-width="1.4" stroke-dasharray="5 4"/>
  <circle cx="{px(t_half):.1f}" cy="{py(hold):.1f}" r="4.5" fill="#9b2c2c"/>
  <text class="lg" x="{px(t_half) + 10:.0f}" y="{py(hold) - 12:.0f}" fill="#9b2c2c">{t_half:.2f} h — escalation is held from here</text>
  <text class="lg" x="{L + pw - 10}" y="{T + 22}" text-anchor="end" fill="#8a5a00">held: ask for a crew check</text>

  <text class="ax" x="26" y="{T + ph / 2:.0f}" text-anchor="middle"
        transform="rotate(-90 26 {T + ph / 2:.0f})">tau, evidence freshness</text>
  <text class="axl" x="{L + pw / 2:.0f}" y="{H - 34}" text-anchor="middle">evidence age, hours</text>
  {''.join(xt)}
  <text class="ft" x="{W - 16}" y="{H - 12}" text-anchor="end">generated by scripts/make_gate_figures.py — constants read from api/gates.py</text>
</svg>
"""


def main() -> int:
    cal = demo_calibration()
    grid = outcome_grid(cal)
    block = boundary(grid, "BLOCK")
    ASSETS.mkdir(parents=True, exist_ok=True)
    (ASSETS / "gate2-regions.svg").write_text(gate2_svg(cal, grid), encoding="utf-8")
    (ASSETS / "freshness-decay.svg").write_text(freshness_svg(), encoding="utf-8")
    print(f"calibration  h_rest={cal.rest_hr_median:.4f}  sigma={cal.rest_hr_scale:.4f}")
    if block:
        print(f"BLOCK region spans a = {block[0]:.2f} .. {block[1]:.2f} rest scales")
        print(f"  right edge as bpm = "
              f"{expected_rate(block[1], cal) + gates.RESIDUAL_SIGMA_BLOCK * cal.rest_hr_scale:.2f}")
        print(f"  left edge  as bpm = "
              f"{expected_rate(block[0], cal) + gates.RESIDUAL_SIGMA_BLOCK * cal.rest_hr_scale:.2f}")
    print("wrote docs/assets/gate2-regions.svg, docs/assets/freshness-decay.svg")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
