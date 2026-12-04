# System Architecture (Draft v0.1)

## Block diagram (text form)

```
                         ┌─────────────────────────┐
                         │   Ground Station (phone/ │
                         │   laptop app)            │
                         └───────┬──────────┬───────┘
                                 │          │
                         ELRS TX│          │Cellular data (multi-SIM)
                                 │          │  (waypoints, mode cmds, telemetry)
                    ┌────────────▼──┐   ┌────▼─────────────┐
                    │  ELRS RX      │   │ LTE modem module  │
                    │  (SX1280)     │   │ (SIM7600 class)   │
                    └───────┬───────┘   └─────────┬─────────┘
                            │  UART/PPM             │ UART (AT cmds / PPP)
                            └───────────┬───────────┘
                                        │
                              ┌─────────▼─────────┐
                              │  Flight Controller │
                              │  STM32F405/F411    │
                              │  - IMU (ICM-42688) │
                              │  - Baro (BMP280)   │
                              │  - GPS (NEO-M8N)   │
                              │  - Sensor fusion   │
                              │  - PID loop        │
                              │  - Failsafe logic  │
                              └───┬────┬────┬────┬─┘
                                  │    │    │    │  PWM/DShot per motor
                              ┌───▼┐ ┌─▼──┐┌─▼──┐┌─▼──┐
                              │ESC1│ │ESC2││ESC3││ESC4│  (your DIY ESCs)
                              └─┬──┘ └─┬──┘└─┬──┘└─┬──┘
                                │      │     │     │
                               M1     M2    M3    M4   (BLDC motors)
```

## Link priority logic (runs on FC)
1. **ELRS link present & healthy** → primary manual control (sticks).
2. **ELRS lost, cellular link present** → accept only high-level commands
   (RTL, hold position, go-to-waypoint, land). No raw stick passthrough
   over cellular — latency makes it unsafe.
3. **Both links lost** → autonomous failsafe: hold position (GPS+baro) or
   RTL, using Betaflight/ArduPilot's existing failsafe state machine.
   This is your "AI mode" — it's really a deterministic failsafe behavior,
   not a decision-making AI, and that's the safer way to build it.
4. Link recovery at any point returns control to the highest-priority
   link currently healthy, with an explicit "control handback" packet
   (see protocol doc) — never silently hand off control.

## Power distribution
- Battery → PDB (power distribution board) → 4x ESC power rails.
- 5V/3.3V regulators off the PDB or FC for FC, RX, LTE module, GPS.
- LTE modules can pulse-draw 2A+ during transmit bursts — give it its own
  regulator with adequate capacitance, don't share the FC's 3.3V rail
  directly or you'll get IMU noise/brownouts during cellular transmit.

## Board-level splits (KiCad projects)
Recommend 3 separate PCBs rather than one monolithic board for v0.1:
1. **ESC board** (x4, identical) — MCU + gate driver + FETs + current sense.
2. **FC board** — MCU + IMU + baro + connectors for GPS/ELRS RX/LTE module/ESCs.
3. **PDB** — simple copper-pour board, battery in, 4x ESC power out, regulated
   rails out for FC/peripherals.

Keeping ESC separate from FC means a single blown FET doesn't take out your
expensive sensor board, and you can bench-test/iterate ESCs independently.

## Key layout notes for the ESC board (this is where boards commonly fail)
- Keep gate driver output traces to MOSFET gates short and equal length.
- Place current-sense shunt/op-amp away from switching noise sources.
- Use a solid ground plane; star-ground the sense circuitry back to MCU ground.
- Bulk capacitance (electrolytic) close to FET drains, ceramic decoupling
  right at the MCU/gate driver power pins.

## Key layout notes for the FC board
- IMU should be mechanically isolated (soft-mount pads or gel dampeners) from
  frame vibration — vibration is the #1 cause of "my drone's estimator is bad"
  complaints, not bad code.
- Keep IMU away from high-current traces and the LTE module antenna.
- GPS antenna needs clear sky view, away from ESC/motor noise sources.
