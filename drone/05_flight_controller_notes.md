# Flight Controller Notes (Draft v0.1)

## Why not write attitude estimation from scratch on day one
Sensor fusion (combining gyro + accel + mag + baro into a stable attitude
estimate) has decades of accumulated edge-case handling in Betaflight/ArduPilot/
PX4 — things like gyro bias drift compensation, vibration filtering (dynamic
notch filters tuned per-frame), and accelerometer trust-weighting during
aggressive maneuvers. A first-attempt homebrew complementary/Kalman filter
will likely work fine sitting on a bench and then behave badly the moment
real vibration and current-draw noise show up in flight. That's a genuine
safety risk (uncommanded flips), not just a quality issue — this is the one
part of the project I'd actually recommend not doing fully from scratch until
you've flown on proven firmware first.

## Recommended path
1. **Port Betaflight or ArduPilot to your custom board** as an "unsupported
   target" (both projects document this process — search "Betaflight custom
   target" or "ArduPilot custom board port"). This mainly means writing a
   pinout/resource file, not touching the control loop code.
2. Fly on their stock PID loop + sensor fusion first. Get comfortable.
3. Once stable, start replacing individual subsystems with your own code
   one at a time, e.g.:
   - Your own PID tuning/rate loop, keeping their sensor drivers.
   - Your own failsafe state machine (see protocol doc), hooking into
     their existing RC-loss detection hooks rather than replacing RX
     handling entirely.
   - Eventually, your own attitude estimator, tested extensively against
     the stock one in parallel (log both, compare, don't switch over until
     they agree closely across many flights).

## Hooking in your custom comms link
- Both Betaflight and ArduPilot support custom "telemetry" and "RC input"
  driver slots. Your ELRS receiver can plug in as a standard CRSF/ELRS RX
  (both firmwares already support ELRS natively — you may not need custom
  code here at all).
- For the cellular supervisory link: implement it as a MAVLink-speaking
  companion process if you go ArduPilot (ArduPilot's ecosystem is built
  around MAVLink for exactly this kind of high-level command channel —
  waypoints, mode changes, RTL — sent from a companion computer or ground
  station). This avoids reinventing waypoint/mode-command handling.
- If you go Betaflight instead (simpler codebase, more DIY-friendly, but
  less built-in autonomy support), your cellular link will need to hook
  into Betaflight's MSP (MultiWii Serial Protocol) or you'll need to add
  your own command handler — more work, more control.

## Failsafe hookup
- Both firmwares already have a link-loss failsafe stage (hold/land/RTL) —
  wire your cellular "still connected" heartbeat as an *additional* input
  to that failsafe decision, not a replacement. I.e.: ELRS loss alone →
  their existing failsafe; ELRS loss AND cellular loss → your extended
  "autonomous hold" behavior (which can literally just be their RTL/hold
  mode triggered by your code, rather than a new autonomy stack).

## GPS/geofence
- ArduPilot has built-in geofencing (`FENCE_ENABLE` params) — use it rather
  than writing your own from scratch; it's tested against the failure modes
  in the protocol doc (loophole #8).

## Suggested first real test matrix (do in this order)
1. Bench: props off, verify motor mapping/direction matches configurator.
2. Bench: props off, full-range throttle test, verify no ESC faults.
3. Outdoor, props on, tethered or over soft grass: hover on stock firmware,
   stock ELRS link only.
4. Same, with your custom link running passively (logging only, not
   controlling anything yet) — verify packet loss/range in real conditions.
5. Promote custom link to handle mode-changes only, ELRS still does sticks.
6. Only after many clean sessions: test lost-link failsafe behavior at
   low altitude, spotter present, over a safe area.
7. Cellular link testing follows the same "log only → supervisory only →
   trusted" progression, and should happen last.
