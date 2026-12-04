/*
 * DIY ESC Firmware Skeleton — Six-step trapezoidal BLDC commutation
 * Target: STM32F031/F051 class MCU + DRV8302 (or discrete IR2101) gate driver
 *
 * STATUS: SKELETON / STARTING POINT ONLY.
 * This is NOT flight-safe code. It illustrates the structure and the
 * sequencing logic that real ESC firmware (BLHeli_S, VESC) implements
 * with far more care around timing edge cases, thermal protection, and
 * fault handling. Read BLHeli_S / VESC source before extending this.
 *
 * DO NOT attach a propeller until:
 *   1. Current limiting is implemented and tested.
 *   2. Startup ramp is tuned so the motor doesn't stall/jerk violently.
 *   3. You have tested extensively with the motor mechanically free to
 *      spin but NOT under load, on a bench, away from yourself.
 */

#include <stdint.h>
#include <stdbool.h>

/* ---------------- Configuration ---------------- */
#define PWM_FREQ_HZ            24000
#define STARTUP_RAMP_STEPS     64      // open-loop steps before switching to closed-loop BEMF
#define COMMUTATION_BLANK_US   50      // blanking time after each commutation before sampling BEMF
#define OVERCURRENT_LIMIT_MA   25000   // hard cutoff, tune to your FET/motor rating
#define MIN_BEMF_MV            50      // noise floor before we trust a zero-cross reading

typedef enum {
    ESC_STATE_IDLE = 0,
    ESC_STATE_STARTUP_RAMP,
    ESC_STATE_RUNNING_CLOSED_LOOP,
    ESC_STATE_FAULT
} esc_state_t;

typedef struct {
    esc_state_t state;
    uint8_t     commutation_step;   // 0-5, six-step sequence
    uint32_t    step_period_us;     // time per commutation step (open-loop ramp)
    uint32_t    current_ma;         // latest current sense reading
    uint16_t    throttle_pct;       // 0-1000 (0.1% resolution), set by FC via DShot/PWM input
    bool        direction_ccw;
    uint32_t    fault_flags;
} esc_context_t;

static esc_context_t esc;

/* ---------------- Hardware abstraction (fill in for your board) ---------------- */
static void hw_set_pwm_phase(uint8_t phase_high, uint8_t phase_low, uint16_t duty_permille);
static void hw_float_phase(uint8_t phase);
static int32_t hw_read_bemf_mv(uint8_t floating_phase);
static uint32_t hw_read_current_ma(void);
static void hw_disable_all_gates(void); // emergency cutoff
static void delay_us(uint32_t us);

/*
 * Six-step commutation table.
 * Each step energizes two phases and leaves one floating for BEMF sensing.
 * Phases: 0=A, 1=B, 2=C
 */
typedef struct {
    uint8_t high_phase;
    uint8_t low_phase;
    uint8_t floating_phase;
    bool    zc_rising; // whether we expect a rising or falling zero-cross on this step
} commutation_step_t;

static const commutation_step_t COMM_TABLE[6] = {
    {0, 1, 2, true },
    {0, 2, 1, false},
    {1, 2, 0, true },
    {1, 0, 2, false},
    {2, 0, 1, true },
    {2, 1, 0, false},
};

/* ---------------- Fault handling ---------------- */
static void esc_trigger_fault(uint32_t flag) {
    esc.fault_flags |= flag;
    esc.state = ESC_STATE_FAULT;
    hw_disable_all_gates();
}

#define FAULT_OVERCURRENT   (1 << 0)
#define FAULT_BEMF_TIMEOUT  (1 << 1)
#define FAULT_DESYNC        (1 << 2)

/* ---------------- Current sense check (call every PWM cycle) ---------------- */
static void esc_check_current(void) {
    esc.current_ma = hw_read_current_ma();
    if (esc.current_ma > OVERCURRENT_LIMIT_MA) {
        esc_trigger_fault(FAULT_OVERCURRENT);
    }
}

/* ---------------- Open-loop startup ramp ----------------
 * Motor has no usable back-EMF at zero/low RPM, so we force commutation
 * on a timer that speeds up over STARTUP_RAMP_STEPS, then hand off to
 * closed-loop BEMF sensing once RPM is high enough for a clean signal.
 */
static void esc_startup_ramp_step(void) {
    static uint32_t ramp_index = 0;
    static uint32_t period_us = 4000; // start slow

    const commutation_step_t *step = &COMM_TABLE[esc.commutation_step];
    hw_set_pwm_phase(step->high_phase, step->low_phase, esc.throttle_pct);
    hw_float_phase(step->floating_phase);

    esc.commutation_step = (esc.commutation_step + 1) % 6;
    ramp_index++;

    if (period_us > 600) {
        period_us -= (period_us - 600) / 8; // exponential-ish speedup
    }

    delay_us(period_us);
    esc_check_current();

    if (ramp_index >= STARTUP_RAMP_STEPS) {
        esc.state = ESC_STATE_RUNNING_CLOSED_LOOP;
        ramp_index = 0;
    }
}

/* ---------------- Closed-loop BEMF-driven commutation ----------------
 * Waits for zero-cross on the floating phase, then commutates after a
 * fixed delay (typically ~30 degrees of electrical rotation past ZC).
 * This function is a simplified illustration — real firmware uses a
 * comparator + timer capture, not a polling loop, for timing accuracy.
 */
static bool esc_wait_for_zero_cross(uint8_t floating_phase, bool expect_rising, uint32_t timeout_us) {
    uint32_t elapsed = 0;
    int32_t last_mv = hw_read_bemf_mv(floating_phase);

    delay_us(COMMUTATION_BLANK_US); // ignore switching noise right after commutation

    while (elapsed < timeout_us) {
        int32_t mv = hw_read_bemf_mv(floating_phase);
        bool crossed = expect_rising ? (last_mv < 0 && mv >= 0)
                                      : (last_mv > 0 && mv <= 0);
        if (crossed && (mv > MIN_BEMF_MV || mv < -MIN_BEMF_MV)) {
            return true;
        }
        last_mv = mv;
        delay_us(10);
        elapsed += 10;
    }
    return false; // timeout — likely desync or stall
}

static void esc_closed_loop_step(void) {
    const commutation_step_t *step = &COMM_TABLE[esc.commutation_step];
    hw_set_pwm_phase(step->high_phase, step->low_phase, esc.throttle_pct);
    hw_float_phase(step->floating_phase);

    bool zc_found = esc_wait_for_zero_cross(step->floating_phase, step->zc_rising, 5000);
    if (!zc_found) {
        esc_trigger_fault(FAULT_BEMF_TIMEOUT);
        return;
    }

    /* Commutate after ~30 electrical degrees past zero-cross.
     * Real firmware computes this from the last commutation period;
     * this skeleton uses a placeholder fixed delay. */
    delay_us(300);

    esc.commutation_step = (esc.commutation_step + 1) % 6;
    esc_check_current();
}

/* ---------------- Main loop ---------------- */
void esc_init(void) {
    esc.state = ESC_STATE_IDLE;
    esc.commutation_step = 0;
    esc.throttle_pct = 0;
    esc.direction_ccw = false;
    esc.fault_flags = 0;
    /* TODO: init clocks, timers, ADC/comparator, PWM peripherals here */
}

void esc_set_throttle(uint16_t throttle_permille) {
    esc.throttle_pct = throttle_permille;
}

void esc_main_loop_tick(void) {
    switch (esc.state) {
        case ESC_STATE_IDLE:
            if (esc.throttle_pct > 0) {
                esc.state = ESC_STATE_STARTUP_RAMP;
            }
            break;
        case ESC_STATE_STARTUP_RAMP:
            esc_startup_ramp_step();
            break;
        case ESC_STATE_RUNNING_CLOSED_LOOP:
            esc_closed_loop_step();
            if (esc.throttle_pct == 0) {
                hw_disable_all_gates();
                esc.state = ESC_STATE_IDLE;
            }
            break;
        case ESC_STATE_FAULT:
            /* Stay latched until throttle is cut to zero by the FC and
             * a fault-clear condition is met. Never auto-resume spinning
             * silently after an overcurrent/desync fault. */
            if (esc.throttle_pct == 0) {
                esc.fault_flags = 0;
                esc.state = ESC_STATE_IDLE;
            }
            break;
    }
}

/* ---------------- NEXT STEPS ----------------
 * 1. Implement hw_* functions for your actual MCU/gate-driver pinout.
 * 2. Replace polling delay_us() BEMF sampling with a hardware comparator
 *    + timer input-capture interrupt — polling is too slow/jittery for
 *    real closed-loop commutation above a few thousand RPM.
 * 3. Add DShot or standard PWM input parsing to feed esc_set_throttle().
 * 4. Add temperature sensing + thermal throttling.
 * 5. Tune startup ramp timing per motor — this is the single most
 *    fiddly part to get right and the most common cause of "motor
 *    twitches but won't spin up" bugs.
 */
