//! Settings of `knock_live`, in one place.
//!
//! Every value names the bench test (or the document) that sets it. The
//! first group holds the ones to tune on the mounted plate; all of it except
//! the refractory time is printed in the start-up line (`# knock_live …`), so
//! every recording says which settings produced it.

use embassy_time::Duration;
use knock_drivers::zone::Feature;

// ---------------------------------------------------------------------------
// Tuned on the plate
// ---------------------------------------------------------------------------

/// Dynamic acceleration |a − gravity| on any sensor that starts a knock, in mg.
///
/// Set by **t06** (noise) on the mounted plate: well above 5 × the median
/// dynamic RMS that t06 prints, and above what the noisiest sensor needs. 300 mg is
/// the first guess that `t05_odr_sat` and `t07_capture` use; keep the three
/// equal, so the gains measured with t07 belong to the same trigger.
pub const TRIGGER_MG: f32 = 300.0;

/// **The switch between the two zone features.** It is the Cargo feature
/// `early-rms` of this crate; do not edit it here. Without the feature it is
/// `false`: the peak, with the settings the demo runs. With
/// `--features early-rms` it is `true`: the early RMS, with its own settings.
///
/// ```sh
/// cargo run --release -p knock-app --bin knock_live                        # peak (default)
/// cargo run --release -p knock-app --bin knock_live --features early-rms   # early RMS
/// ```
///
/// [`FEATURE`], [`RATIO`] and [`GAINS`] all follow this one constant, so the
/// guard ratio and the gains of one feature cannot be combined with the
/// other by accident. No file has to be edited to compare the two.
///
/// | | without the feature (default, the demo) | `--features early-rms` (candidate) |
/// |---|---|---|
/// | A_i | peak of \|a − gravity\|, whole window | RMS of \|a − gravity\|, first [`FEATURE_SAMPLES`] samples |
/// | [`RATIO`] | 1.05 | 1.10 |
/// | [`GAINS`] | the set of 16 December 2026 | all 1.0 |
///
/// Why there is a candidate: on the assembled plate the nearest sensor is
/// loudest only at first (its peak is in samples 0…2 in 208 of the 220 knocks
/// of the T7 recordings of 16 December 2026); after about 10 ms the whole
/// plate rings and a sensor at an antinode is as loud. On those recordings,
/// without gains and without a guard, the largest early RMS named the knocked
/// sensor in 216 of 220 knocks and the largest whole-window peak in 167. That
/// is one data set and the feature was chosen on it. On the board, on
/// 17 December 2026 (90 knocks each, same session), it showed no clear
/// advantage: 78 correct, 8 uncertain and 4 wrong, against 77, 3 and 10 for
/// the peak. The peak stays the default: see `docs/app/benchmark1.md`.
pub const EARLY_RMS: bool = cfg!(feature = "early-rms");

/// Number of samples, from the trigger sample on, that the early RMS is taken
/// over: 4 samples = the first 10 ms (samples 0 … +7.5 ms at 400 Hz). Only
/// used with [`EARLY_RMS`].
///
/// From the T7 recordings of 16 December 2026: of 3, 4, 5 and 6 samples, 4
/// named the knocked sensor most often (206, 216, 213 and 214 of 220).
pub const FEATURE_SAMPLES: u8 = 4;

/// The amplitude A_i of each sensor that the zone decision compares. Set by
/// [`EARLY_RMS`]; do not edit it here.
///
/// - `Feature::Peak`: the peak of |a − gravity| over the whole window.
/// - `Feature::EarlyRms`: the RMS of |a − gravity| over the first
///   [`FEATURE_SAMPLES`] samples from the trigger on. This is the window
///   energy of proposal §4.3, restricted to the first 10 ms and expressed in
///   mg.
pub const FEATURE: Feature = if EARLY_RMS {
    Feature::EarlyRms {
        samples: FEATURE_SAMPLES,
    }
} else {
    Feature::Peak
};

/// Crosstalk guard: a knock is accepted only if the largest c_i · A_i is at
/// least this many times the second largest; otherwise `HIT:?`. 1.0 switches
/// the guard off. Each feature has its own value ([`RATIO_PEAK`],
/// [`RATIO_EARLY_RMS`]); [`EARLY_RMS`] picks it.
pub const RATIO: f32 = if EARLY_RMS {
    RATIO_EARLY_RMS
} else {
    RATIO_PEAK
};

/// Guard ratio for the peak: set on the board on 16 December 2026. Proposal
/// §5.1 expected 1.2–1.5 and this was 1.3 before the plate existed; on the
/// assembled plate a neighbour's peak is 70–95 % of the nearest sensor's, so
/// 1.3 answered `?` to most knocks.
pub const RATIO_PEAK: f32 = 1.05;

/// Guard ratio for the early RMS. 1.10 is an energy ratio of 1.21 (the ratio
/// of two RMS values is the square root of the ratio of their energies). On
/// the 220 T7 knocks of 16 December 2026 an energy guard of 1.2 gave 195
/// correct, 25 uncertain and none wrong; 1.1 gave 204, 13 and 3. On the
/// board on 17 December 2026, with this value: 78 correct, 8 uncertain and 4
/// wrong of 90.
pub const RATIO_EARLY_RMS: f32 = 1.10;

/// Gains c_0…c_8 that even out the sensors' sensitivities. Each feature has
/// its own set ([`GAINS_PEAK`], [`GAINS_EARLY_RMS`]); [`EARLY_RMS`] picks it.
pub const GAINS: [f32; 9] = if EARLY_RMS {
    GAINS_EARLY_RMS
} else {
    GAINS_PEAK
};

/// Gains for the peak, set on 16 December 2026: the output of **T7**
/// (`t07_capture` and the host's gain-solve) with I3 and I4 adjusted by hand
/// (the solver gave 0.713 and 0.954).
///
/// That T7 run did not meet its symmetry criterion (centre knocks after
/// calibration: I2/I6 = 1.246 and a corner spread of 38.7 %, where less than
/// 10 % is asked; knock-to-knock CV up to 29.3 %). The 90-knock evaluation
/// that gave 93.3 % ran with I4 = 0.954; there is no full evaluation with
/// 1.005.
pub const GAINS_PEAK: [f32; 9] = [
    1.089, 1.078, 1.125, 0.980, 1.005, 0.996, 0.878, 0.955, 1.212,
];

/// Gains for the early RMS: all 1.0 = uncalibrated. The gains of T7 were
/// solved from whole-window peaks and do not apply to it; a set for the early
/// RMS would have to be solved from early-RMS values.
pub const GAINS_EARLY_RMS: [f32; 9] = [1.0; 9];

/// Hold-off after a trigger: no new knock is accepted for this long.
///
/// Set by **T11** (`t10_piezo_time --features knock-bench/long-window`): at
/// least the measured ring-down of the plate. 300 ms is proposal §4.2's
/// first guess, as in t05 and t07.
pub const REFRACTORY: Duration = Duration::from_millis(300);

// ---------------------------------------------------------------------------
// Knock window (proposal §4.2; the same as t07)
// ---------------------------------------------------------------------------

/// Samples kept before the trigger sample (−10 ms at 400 Hz).
pub const PRE: usize = 4;

/// Samples kept from the trigger sample on (0 … +37.5 ms). This is the
/// largest part of the latency: see `docs/app/benchmark1.md`. The early RMS
/// needs only the first [`FEATURE_SAMPLES`] of them; the rest are still
/// waited for (the saturation check and `Feature::Peak` use the whole
/// window), so the latency is unchanged.
pub const POST: usize = 16;

/// If a window is still incomplete this long after the knock was detected,
/// the knock is decided with the sensors that are complete. As in t07.
pub const COLLECT_TIMEOUT: Duration = Duration::from_millis(200);

/// A sensor that answered this many readout rounds in a row with an empty
/// FIFO is not waited for when a knock is collected (a working sensor
/// delivers about 8 frames per round). Not from a test: one round of
/// tolerance.
pub const QUIET_ROUNDS: u8 = 2;

// ---------------------------------------------------------------------------
// Fault handling (the values of t05 and t13)
// ---------------------------------------------------------------------------

/// A sensor whose readout failed in this many rounds in a row is taken out
/// of the readout and probed until it answers again. A transfer that timed
/// out takes it out at once, as in t05 and **t13**. Not from a test: three
/// rounds (60 ms) ride out a single bad transfer on a loose connector.
pub const FAIL_ROUNDS: u8 = 3;

/// How often a sensor that is out of the readout is probed. As in **t13**.
pub const PROBE_INTERVAL: Duration = Duration::from_millis(500);

/// Wait before the next probe of a sensor whose probe or re-initialisation
/// hung the bus (each such attempt costs every sensor `board::I2C1_TIMEOUT`).
/// As in **t13**.
pub const PROBE_BACKOFF: Duration = Duration::from_secs(2);

/// Wait before the next attempt on a sensor that answers but failed its
/// re-initialisation. Each attempt holds the loop for about 42 ms, which a
/// knock arriving just then pays as latency. Not from a test.
pub const REINIT_RETRY: Duration = Duration::from_secs(5);

/// After a re-initialisation a sensor's frames are ignored for this long
/// (40 samples) and its baseline starts again. From **t05**, where it is a
/// guess: if a `HIT` appears right after `back in service` with nobody
/// knocking, it is too short.
pub const SETTLE: Duration = Duration::from_millis(100);

/// Independent-watchdog period. As in **t13**; `main.rs` checks at compile
/// time that it covers the longest round.
pub const WATCHDOG_TIMEOUT: Duration = Duration::from_secs(2);

/// Bus recoveries logged in full on defmt; a bus that stays stuck would
/// flood the log. As in **t13**.
pub const RECOVERIES_LOGGED: u32 = 20;

// ---------------------------------------------------------------------------
// Host link and LED (not from a test)
// ---------------------------------------------------------------------------

/// The start-up line and the status line are sent again this often while no
/// knock is being collected, so a host program attached late learns the
/// settings within this time.
pub const BANNER_EVERY: Duration = Duration::from_secs(5);

/// Shortest time between two `# status` lines sent because something changed.
pub const STATUS_MIN_GAP: Duration = Duration::from_secs(1);

/// How long LED2 stays on after a knock.
pub const LED_FLASH: Duration = Duration::from_millis(100);
