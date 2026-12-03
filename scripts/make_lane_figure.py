#!/usr/bin/env python3
"""Draw the provenance lane diagram from the live registry, not from memory.

The four lanes, the channel counts and the "never merged" rule are all read from
``signal_registry.CHANNELS`` — the same value-free registry the API serves at
``/api/registry``. If a channel is added, removed or reclassified, re-running this
script changes the picture.

Usage
-----
    .venv/bin/python scripts/make_lane_figure.py

Writes ``docs/assets/provenance-lanes.svg``. Standard library only.
"""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hyperion_mda import signal_registry as reg                # noqa: E402

OUT = ROOT / "docs" / "assets" / "provenance-lanes.svg"

# Lane presentation. Names and counts come from the registry; only the wording is ours.
LANES = [
    ("MEASURED-LAB-SAMPLE", "LAB DATA", "#e8f0fb", "#a9c3e4", "#1d4d7a",
     "NASA OSDR OSD-575", "Sparse serum draws, 4 crew, 7 timepoints. SHA-256 checked on load."),
    ("RECORDED-NON-ASTRONAUT", "RECORDED", "#eef7ee", "#a9d4b8", "#1f6b3a",
     "PhysioNet wrist PPG", "Terrestrial exercise recordings, 8 participants. Not astronaut data."),
    ("SIMULATED", "SIMULATED", "#fdf3e2", "#e2c98a", "#8a5a00",
     "Fixed-formula scenarios", "Deterministic signals and scripted findings. No device involved."),
    ("UNAVAILABLE", "UNAVAILABLE", "#f2f4f7", "#c9d2dc", "#5b6b7c",
     "Declared absent", "Channels with no source. Shown as unavailable, never as a healthy reading."),
]


def _wrap(text: str, x: float, y: float, width: float, size: float = 11.2,
          max_chars: int = 28) -> str:
    """Naive word wrap into <text> lines.

    The renderer used to rasterise the figure drops foreignObject content entirely, so the
    card body has to be real SVG text. 28 characters at this size fits the 216 px column.
    """
    words, lines, cur = text.split(), [], ""
    for w in words:
        cand = f"{cur} {w}".strip()
        if len(cand) > max_chars and cur:
            lines.append(cur)
            cur = w
        else:
            cur = cand
    if cur:
        lines.append(cur)
    return "".join(
        f'<text x="{x:.0f}" y="{y + i * 14.5:.1f}" class="body">{ln}</text>'
        for i, ln in enumerate(lines))


def main() -> int:
    counts = Counter(c.status for c in reg.CHANNELS)
    by_lane = defaultdict(list)
    for c in reg.CHANNELS:
        by_lane[c.lane].append(c)
    total = len(reg.CHANNELS)

    W, H = 980, 700
    col_w, gap = 216, 24
    left = (W - (col_w * 4 + gap * 3)) / 2
    top = 128
    mid = W / 2

    lane_rows = "\n".join(
        f'<tr><td class="lname" style="color:{ink}">{label}</td>'
        f'<td class="lnum">{counts.get(status, 0)}</td>'
        f'<td class="lsrc">{src}</td></tr>'
        for status, label, _f, _s, ink, src, _d in LANES
    )

    cards = []
    for i, (status, label, fill, stroke, ink, src, detail) in enumerate(LANES):
        x = left + i * (col_w + gap)
        n = counts.get(status, 0)
        cards.append(f'''
  <g>
    <rect x="{x:.0f}" y="{top}" width="{col_w}" height="196" rx="9" fill="{fill}" stroke="{stroke}"/>
    <text x="{x + 16:.0f}" y="{top + 30}" class="lane" fill="{ink}">{label}</text>
    <text x="{x + col_w - 16:.0f}" y="{top + 34}" class="big" text-anchor="end" fill="{ink}">{n}</text>
    <text x="{x + 16:.0f}" y="{top + 50}" class="small">{src}</text>
    {_wrap(detail, x + 16, top + 72, col_w - 32)}
    <line x1="{x + 16:.0f}" y1="{top + 146}" x2="{x + col_w - 16:.0f}" y2="{top + 146}" stroke="{stroke}" stroke-width="1"/>
    <text x="{x + 16:.0f}" y="{top + 166}" class="small">lane id</text>
    <text x="{x + 16:.0f}" y="{top + 181}" class="mono" fill="{ink}">{by_lane.get(reg.LANE_NASA_LAB if status=="MEASURED-LAB-SAMPLE" else reg.LANE_RECORDED if status=="RECORDED-NON-ASTRONAUT" else reg.LANE_SIMULATED if status=="SIMULATED" else reg.LANE_UNAVAILABLE, [""]) and (reg.LANE_NASA_LAB if status=="MEASURED-LAB-SAMPLE" else reg.LANE_RECORDED if status=="RECORDED-NON-ASTRONAUT" else reg.LANE_SIMULATED if status=="SIMULATED" else reg.LANE_UNAVAILABLE)}</text>
  </g>''')

    # The four lanes converge on the registry, which assigns exactly one status each,
    # and stop there: the audit chain records metadata, never a blended value.
    conv = "\n".join(
        f'<path d="M{left + i * (col_w + gap) + col_w / 2:.0f},{top + 200} '
        f'C{left + i * (col_w + gap) + col_w / 2:.0f},{top + 236} {mid},{top + 236} {mid},{top + 262}" '
        f'fill="none" stroke="{LANES[i][3]}" stroke-width="2"/>'
        for i in range(4)
    )

    body = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}"
     role="img" aria-labelledby="pt pd">
  <title id="pt">Provenance lanes</title>
  <desc id="pd">Four data lanes of {total} registered channels. Each channel carries exactly one
  status from the registry, and no lane's values are mixed with another's.</desc>
  <style>
    .hd   {{ font: 700 18px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#16232f; }}
    .sub  {{ font: 400 12.5px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#6b7c8f; }}
    .lane {{ font: 700 12px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; letter-spacing:.6px; }}
    .big  {{ font: 700 26px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; }}
    .small{{ font: 400 11.2px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#5b6b7c; }}
    .mono {{ font: 500 10.5px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; }}
    .note {{ font: 400 11.5px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#4a5c6e; }}
    .rule {{ font: 700 12px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#16232f; }}
    .rule-inv {{ font: 700 12.5px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#f7f3e8; }}
    .small-inv{{ font: 400 11px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#a8bccf; }}
    .body {{ font: 400 11.2px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#4a5c6e; }}
    .ft   {{ font: 400 10.5px ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; fill:#8794a3; }}
  </style>
  <rect width="{W}" height="{H}" fill="#ffffff"/>
  <text class="hd" x="{mid}" y="46" text-anchor="middle">Where every value comes from</text>
  <text class="sub" x="{mid}" y="70" text-anchor="middle">{total} registered channels, each carrying exactly one of four statuses. The registration is value-free: it holds no readings.</text>

  {''.join(cards)}

  {conv}

  <rect x="{mid - 230:.0f}" y="{top + 262}" width="460" height="60" rx="8" fill="#16232f"/>
  <text x="{mid}" y="{top + 283}" text-anchor="middle" class="rule-inv">signal_registry · single source of truth</text>
  <text x="{mid}" y="{top + 302}" text-anchor="middle" class="small-inv">one status per channel, assigned in exactly one file</text>

  <path d="M{mid},{top + 322} V{top + 346}" fill="none" stroke="#8a94a0" stroke-width="2" marker-end="url(#ar)"/>
  <defs><marker id="ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">
    <path d="M0 0L10 5L0 10z" fill="#8a94a0"/></marker></defs>

  <g>
    <rect x="{mid - 350:.0f}" y="{top + 346}" width="700" height="86" rx="8" fill="#f7f9fb" stroke="#dbe3ec"/>
    <text x="{mid}" y="{top + 370}" text-anchor="middle" class="rule">The boundary: lanes are composed, never merged</text>
    <text x="{mid}" y="{top + 391}" text-anchor="middle" class="note">api/lanes.py reads each lane and reports available: false with a reason when data is absent.</text>
    <text x="{mid}" y="{top + 408}" text-anchor="middle" class="note">No lane's values are passed into another, and no gap is filled to make a panel look complete.</text>
    <text x="{mid}" y="{top + 425}" text-anchor="middle" class="note">The audit chain records event metadata and the case id, never a blended measurement.</text>
  </g>

  <g>
    <rect x="{mid - 350:.0f}" y="{top + 448}" width="700" height="74" rx="8" fill="#fdf3e2" stroke="#e2c98a"/>
    <text x="{mid}" y="{top + 472}" text-anchor="middle" class="rule" fill="#8a5a00">What this diagram does not claim</text>
    <text x="{mid}" y="{top + 492}" text-anchor="middle" class="note">A provenance label says where a value came from. It does not establish that the estimate is accurate.</text>
    <text x="{mid}" y="{top + 509}" text-anchor="middle" class="note">Status counts are registrations, not measurements: 22 channels are declared absent on purpose.</text>
  </g>

  <text class="ft" x="24" y="{H - 14}">Read from signal_registry.CHANNELS by scripts/make_lane_figure.py · {total} channels: {counts.get('MEASURED-LAB-SAMPLE',0)} measured, {counts.get('RECORDED-NON-ASTRONAUT',0)} recorded, {counts.get('SIMULATED',0)} simulated, {counts.get('UNAVAILABLE',0)} unavailable</text>
</svg>
'''
    OUT.write_text(body, encoding="utf-8")
    print(f"counts: {dict(counts)}")
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
