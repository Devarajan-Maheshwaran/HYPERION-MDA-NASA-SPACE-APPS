# Workstation screenshots

Three captures of the running React workstation, taken from the live application. Every figure,
verdict and packet shown is the output of the real API — none of it is mocked or retouched.

| File | State captured |
| :--- | :--- |
| `docs/assets/workstation-exercise-blocked.png` | `S1_EXERTION_COMPENSATED` — Gate 2 blocks a 147.7 bpm rate |
| `docs/assets/workstation-hard-ceiling.png` | `S4_SURGEON_ESCALATED` — 187.3 bpm, above the 180 bpm ceiling |
| `docs/assets/workstation-gate-evidence.png` | Gate evidence, delivered SBAR packet, provenance lanes |

The first two are the same scenario family at its two extremes. In the first, exercise raises the
heart rate and Gate 2 holds the alarm because effort explains it. In the second, the rate is above
the hard ceiling and nothing suppresses it. The pair is the clearest single demonstration of the
project's central claim.

## How these were taken

They were not hand-taken. The build environment has no browser, so Chromium was obtained as an npm
artifact and driven over the DevTools protocol:

1. `npm ci && npm run build` in `web/` builds the SPA.
2. `bash run_workstation.sh --offline` serves it on `:8000`.
3. A scenario is started and stepped through the API, so the state in the picture is a real case
   state, not a seeded fixture:
   ```bash
   curl -s -X POST localhost:8000/api/scenarios/exercise-false-alarm/start -d '{}'
   curl -s http://localhost:8000/api/stream/state      # confirm G2 BLOCK before capturing
   ```
4. Chromium is launched with `--remote-debugging-port` and driven with `Page.navigate` +
   `Page.captureScreenshot` at `deviceScaleFactor: 2`.

## The obstacle, recorded so it is not repeated

Chromium would not start: it needs `libnspr4.so`, `libnss3.so` and `libnssutil3.so`, none were
present, and no package archive was reachable. A localhost HTTP page never performs TLS, so the
NSS symbols are not needed at run time — only by the dynamic loader at startup. Stub libraries
therefore work, provided every stubbed symbol aborts loudly instead of returning a plausible value.
That way, if the browser ever genuinely needed NSS, the capture would fail rather than produce a
quietly wrong page. It never did.

The `--screenshot` command-line flag still hangs, which is why the DevTools protocol is used
directly. This is an environment workaround for documentation, not part of the product.
