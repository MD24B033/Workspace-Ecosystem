# DIY Cellular-Fallback Drone — Roadmap & Pricing (Draft v0.1)

> **UPDATE 30 Nov 2026: custom ESC / flight controller SCRAPPED.**
> Everything is now bought off the shelf: Holybro X500 V2 kit (with its own
> motors and ESCs) plus a Pixhawk 6C running ArduPilot. Phases 0–2 below (ESC and
> FC bring-up) and `04_esc_firmware_skeleton.c` / `05_flight_controller_notes.md`
> are kept only for reference. Current plan and costs:
> - `07_WINDOW_DOCK_AND_CELLULAR_AUTONOMY.html`: dock, cellular link, autonomous failsafe
> - `08_BUDGET.html`: itemised budget (recommended build ≈ ₹1.66 lakh) and buying order
>
> New order: buy and fly the airframe (stable manual, GPS hold, RTL) → add the Pi + LTE
> + Link Guardian → precision landing → window dock.

## Guiding principle (original; superseded by the update above)
Build the ESC and flight controller (FC) yourself for learning/control. Buy the
motors, battery, frame, and props — these are commodity items where DIY buys
you nothing but risk and cost. Don't attempt full autonomy or cellular control
until manual flight on your own hardware is proven stable and safe.

---

## Phase 0 — Research & bring-up (1–2 weeks)
- Read BLHeli_S and VESC firmware source (commutation, ZC detection, startup ramp).
- Read Betaflight or ArduPilot source for sensor fusion + PID loop structure.
- Order parts (below). Get 2x extra of every small SMD part — you will lose some.
- **Exit criteria:** you can explain six-step commutation and complementary PWM
  switching to someone else without notes.

## Phase 1 — ESC bring-up (2–4 weeks)
- Bench test: spin ONE motor, no propeller, powered from bench supply (current limited).
- Get open-loop commutation working (fixed timing table) before attempting
  sensorless back-EMF zero-cross detection.
- Add current sensing + basic overcurrent cutoff before ever attaching a prop.
- **Exit criteria:** motor spins cleanly 0–100% throttle, stops safely on fault,
  no MOSFET/gate driver heating beyond datasheet limits.

## Phase 2 — Flight controller bring-up (2–3 weeks)
- Get your STM32F405 board booting, IMU reading over SPI, basic UART telemetry out.
- Port Betaflight or ArduPilot to your custom board as a "target" — do NOT write
  your own attitude estimator yet. Get their known-good sensor fusion running
  on your hardware first.
- **Exit criteria:** stable attitude readout on a bench, matches physical tilt.

## Phase 3 — Frame + first tethered flight (1–2 weeks)
- Assemble frame (buy or 3D print — see `06_frame_model.scad`), mount motors,
  ESCs (yours), FC (yours + ported firmware).
- First power-on: props OFF, verify motor direction/mapping.
- First flight: TETHERED or over grass, low throttle, someone spotting.
  Use a bought/known-good RC link (ELRS) for this phase — do not test your
  custom comms protocol during first flights.
- **Exit criteria:** stable hover under manual RC control.

## Phase 4 — Custom local comms (BLE/WiFi/ELRS-based) (2–3 weeks)
- Implement your own control link (see `03_COMMS_PROTOCOL_SPEC.md`).
- Run it ALONGSIDE the proven RC link initially — your link only sends
  supplementary commands (e.g. mode changes) while ELRS remains primary stick input.
- Only promote your link to primary once it survives packet-loss and
  range testing with zero anomalies over multiple sessions.

## Phase 5 — Cellular fallback + autonomous hold (3–6 weeks)
- Add LTE module, implement multi-SIM failover.
- Implement "lost-link → autonomous hold/RTL" using GPS+baro, leveraging
  Betaflight/ArduPilot's existing failsafe framework rather than writing
  autonomy from scratch.
- Test failsafe extensively on the ground and in short low-altitude hops
  before trusting it at range.
- **Regulatory note (India):** BVLOS and autonomous flight beyond direct
  operator control fall under DGCA drone rules and typically need permits/
  registration (Digital Sky). Check current rules before flying this mode
  outdoors beyond visual line of sight.

---

## Bill of Materials & Pricing (per drone, qty ~4 motors/ESCs)

Prices are rough street prices in India (₹) with USD reference; will vary by
vendor (Robu.in, Robocraze, individual imports, JLCPCB, LCSC).

| Component | DIY approach | Est. cost (₹) | Est. cost ($) | Notes |
|---|---|---:|---:|---|
| Motors (x4) | Buy commodity BLDC 2300KV | 1,600–2,400 | 20–30 | Don't DIY wind |
| Battery (4S LiPo) | Buy | 1,300–2,000 | 16–25 | Don't DIY pack |
| Props (x4 + spares) | Buy | 300–500 | 4–6 | |
| Frame | 3D print or buy | 800–1,500 | 10–19 | See `.scad` file |
| **ESC (x4, DIY)** | STM32F031 + DRV8302 + FETs, per unit | 4x ~550 = 2,200 | 4x ~7 = 28 | vs ~₹2,400 for 4x bought BLHeli_S |
| **Flight controller (DIY)** | STM32F405 + ICM-42688 + BMP280 | ~1,800 | ~22 | vs ~₹1,800 for a bought F405 FC — roughly a wash |
| ELRS TX/RX module pair | Buy (SX1280-based) | 1,800–2,500 | 22–31 | Cheapest reliable "you-integrated-it" link |
| LTE module (SIM7600 or similar) | Buy | 1,800–2,800 | 22–35 | Phase 5 only |
| 2x Nano-SIM data plans | Prepaid IoT/data SIMs | ~150–300/mo each | ~2–4/mo each | Multi-carrier redundancy |
| PCB fab (ESC + FC boards, 5-10 pcs) | JLCPCB/PCBWay | 1,500–3,000 total | 18–37 total | Small boards are cheap in batches |
| Misc (connectors, wire, XT60, standoffs) | | 800–1,200 | 10–15 | |
| **Total (Phase 0–4, one drone)** | | **~14,000–18,000** | **~175–225** | Excludes cellular module |
| **+ Cellular module (Phase 5)** | | +1,800–2,800 | +22–35 | |

**Reality check on "cheap":** DIY ESC/FC costs roughly the same or slightly
more than buying equivalents once you count PCB fab and inevitable rework
boards (budget 2-3x fab runs before a board works right). The savings show up
only if you build several units after the design is proven — the value of
building it yourself is control and understanding, not first-unit price.

---

## Risk register (engineering, not security — see protocol doc for that)
| Risk | Likelihood | Mitigation |
|---|---|---|
| Sensorless ESC fails at low RPM startup | High (common failure mode) | Use proven startup ramp algorithm from BLHeli_S source, don't invent your own first |
| Custom FC firmware attitude estimator drifts/fails | High if self-written from scratch | Use ported Betaflight/ArduPilot fusion, don't roll your own initially |
| BLE/WiFi control link drops at range | High (physics, see earlier discussion) | Keep ELRS as primary link through Phase 4 |
| Cellular latency causes control lag | Certain (100-500ms RTT) | Cellular link = supervisory/waypoint only, never manual stick control |
| Custom comms protocol has a security hole | High if unaudited | See `03_COMMS_PROTOCOL_SPEC.md` loopholes/fixes section |
