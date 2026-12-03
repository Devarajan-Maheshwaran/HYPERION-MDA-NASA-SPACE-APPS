# Image and visual asset suggestions

A ranked list of visuals that would strengthen the project, with an honest split between what can be
produced truthfully right now and what cannot. The rule applied throughout: an image may explain the built
system, but it may never depict something the repository cannot back up. A convincing illustration of a
workstation screen that does not exist is a liability, not decoration.

---

## Already present

| Asset | What it is |
| :--- | :--- |
| `hyperion-workflow.svg` | Five-station workflow: source → gates → lifecycle → handoff → audit |
| `hyperion-decision-cascade.svg` | The nine ordered tests in `resolve()`, one stage box per row |
| `conformal_trace_demo.gif` | Offline replay of recorded windows through an experimental gate |
| `osd575-verified-desktop.png` | The Tkinter desktop view of the verified OSD-575 import |
| `risk_coverage_curve.svg` | Risk–coverage curve from the abstention study |

---

## Tier 1 — can be produced truthfully, and we have done the first

### 1. Decision cascade — **done** (`hyperion-decision-cascade.svg`)

The strongest missing explanation was *why the order of the tests is the safety property*. Nine branches,
two shared outcomes, and two rules that outrank everything else. Generated from `api/workflow.py` and
`api/gates.py` rather than drawn from memory.

### 2. Gate 2 threshold map

A small plot of the Gate 2 decision regions: heart rate on one axis, per-person activity scale on the other,
shaded by verdict — `PASS`, `BLOCK`, `UNKNOWN`. It would make concrete why the block window is narrow and why
the rule is one-sided. Fully derivable from `api/gates.py`; nothing invented. **Recommended next.**

### 3. Freshness decay panel

`τ = e^{-0.15Δt}` drawn over 0–12 hours, with the `τ = 0.5` hold line marked and the crossover annotated at
4.62 h. Trivially exact, and it makes the "stale evidence asks for a crew check" behaviour legible at a
glance.

### 4. Provenance lane diagram

The four lanes (`SIMULATED`, `INJECTED`, `RECORDED`, `LAB DATA`) as separate columns showing which panels
each one feeds, and that they never merge. Communicates the single most important discipline in the project.

### 5. Outbox state machine

`QUEUED_BLACKOUT → IN_TRANSIT → DELIVERED → ACKNOWLEDGED` with the blackout edge returning to the queue.
Complements the cascade; the states and transitions are literal in `api/outbox.py`.

### 6. Sensor-registry treemap

49 channels by status: 19 measured, 5 recorded, 3 simulated, 22 unavailable. A treemap or waffle chart makes
the honesty of the registry — that 22 channels are openly declared unavailable — immediately visible.

---

## Tier 2 — needs a real capture, cannot be faked

### 7. Workstation screenshots — **the highest-value gap**

The README says plainly that no React-workstation screenshot exists. Real captures of the body map, the gate
strip, the SBAR drawer and the audit view would do more for a judge than any diagram. **This must be a real
capture.** Available routes:

- `web/dist` is not built here and no browser binary can be downloaded in this environment, so it cannot be
  produced right now.
- Anyone with the repo locally can run `bash run_workstation.sh` and capture `http://localhost:8000`.

Until a real capture exists, the README's existing note stands and no stand-in image is added.

### 8. Live-demo recording

A 60–90 second screen recording following the five-minute tour in the README. Needs the same local run.

---

## Tier 3 — conceptual only, and should stay unillustrated

### 9. Hero or thematic illustration

A wide, restrained cover image for the top of the README. Legitimate, but it adds no information and the
project is currently strong on signal-to-noise. Low priority.

### 10. Mission-context illustration

Light-time geometry or habitat distances. Plausible, but this restates facts already in the text and risks
looking like mission-concept art for a medical tool. Skip.

### 11. Anything depicting astronaut physiology, organs in situ, or clinical scenes

**Deliberately absent.** The organ panels are demo rule tables. An attractive anatomical illustration would
imply a physiological model that does not exist, and is the exact failure mode the project spends its
documentation avoiding.

---

## Recommendation

Do items 2, 3 and 4, then pursue a real workstation capture (7) as the single most valuable addition. Items
9–11 are optional and, in the case of 11, should be declined.

Every Tier 1 asset should be generated from the committed code and constants, the way the workflow and
cascade diagrams were, and each should carry a footnote naming the file it was derived from so a reader can
check it.
