//! Settings of `knock_live`, in one place.
//!
//! Every value names the bench test (or the document) that sets it. The first
//! four are the ones to tune on the mounted plate; they are printed in the
//! start-up line (`# knock_live …`), so every recording says which settings
//! produced it.

use embassy_time::Duration;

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

/// Crosstalk guard: a knock is accepted only if the largest c_i · A_i is at
/// least this many times the second largest; otherwise `HIT:?`.
///
/// Tuned on data: the `FEAT` lines of knocks at known zones (or t07 captures
/// from **T7**). Proposal §5.1 expects 1.2–1.5. 1.0 switches the guard off.
pub const RATIO: f32 = 1.3;

/// Gains c_0…c_8 that even out the sensors' sensitivities.
///
/// Set by **T7** (`t07_capture` and the host's gain-solve, which prints this
/// line ready to paste). All 1.0 = uncalibrated.
pub const GAINS: [f32; 9] = [1.0; 9];

/// Hold-off after a trigger: no new knock is accepted for this long.
///
/// Set by **T11** (`t10_piezo_time --features knock-bench/long-window`): at
/// least the measured ring-down of the plate. 300 ms is proposal §4.2's
/// first guess, as in t05 and t07.
pub const REFRACTORY: Duration = Duration::from_millis(300);

// ---------------------------------------------------------------------------
// Knock window (proposal §4.2; the same as t07, so T7's gains apply)
// ---------------------------------------------------------------------------

/// Samples kept before the trigger sample (−10 ms at 400 Hz).
pub const PRE: usize = 4;

/// Samples kept from the trigger sample on (0 … +37.5 ms). This is the
/// largest part of the latency: see `docs/app/benchmark1.md`.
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
