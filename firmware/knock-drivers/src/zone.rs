//! Benchmark 1: which zone was knocked, and the text lines that say so.
//!
//! The input is one value per sensor: the amplitude A_i of the knock window
//! in mg, or `None` for a sensor that is absent or delivered no complete
//! window. [`Feature`] says which amplitude: the RMS of the dynamic
//! acceleration over the first samples from the trigger on
//! ([`crate::knock::early_rms`]), or its peak over the whole window
//! ([`crate::knock::peak_dynamic`]). From there:
//!
//! - [`apply_gains`]: c_i · A_i with the calibrated gains (T7);
//! - [`classify`]: zone = argmax(c_i · A_i) with the crosstalk guard
//!   (proposal §5.1): the knock is accepted only if the largest value is at
//!   least `ratio` times the second largest;
//! - [`saturated`]: flags a window in which an axis reached 15.5 g;
//! - [`Banner`], [`Hit`], [`Feat`], [`SaturatedNote`]: the lines of the live
//!   protocol. They implement [`core::fmt::Display`] and print the line
//!   without its terminating `\n`, so the firmware formats them straight
//!   into its line buffer and the tests here pin the exact text.
//!
//! Zone ID = sensor ID (I0…I8), as in proposal §2.
//!
//! # Line protocol
//!
//! ```text
//! # knock_live 0.1.0 thr_mg=300.0 ratio=1.05 gains=1.0890,1.0780,1.1250,0.9800,1.0050,0.9960,0.8780,0.9550,1.2120 feature=peak
//! HIT:3
//! FEAT:12,101.2,80.4,512.9,1630.5,498.0,77.3,nan,95.1,240.6,nan,nan,nan,nan,nan,nan,nan,nan
//! # knock 12 saturated on I3
//! ```
//!
//! - `thr_mg` has one decimal, `ratio` two, each gain four.
//! - `feature=early_rms samples=<N>`: A_i is the RMS over the first N samples
//!   from the trigger on. `feature=peak` (without `samples=`): A_i is the peak
//!   over the whole window. A line that ends after the gains is from firmware
//!   older than this field, which used the peak.
//! - `HIT:<zone>` is `0`…`8`, or `?` when no zone was chosen (the guard
//!   rejected the knock, or no sensor delivered a window).
//! - `FEAT:<n>,<A0>,…,<A8>,<t0>,…,<t3>,<P0>,…,<P3>`: `n` is the knock number
//!   from 1; `A_i` is c_i · A_i in mg with one decimal, `nan` for a sensor
//!   without a value; the eight piezo fields are always `nan` here.

use core::fmt;

use crate::{Accel, bmi160, knock};

/// Number of zones, and of accelerometers: one sensor per zone.
pub const ZONES: usize = 9;

/// Number of piezo fields at the end of a `FEAT` line (`t0`…`t3`, `P0`…`P3`).
pub const PIEZO_FIELDS: usize = 8;

/// An axis at or beyond this value counts as saturated: 15.5 g in LSB at the
/// ±16 g range (the same limit as `t05_odr_sat`).
pub const SATURATION_LSB: i32 = 31 * bmi160::LSB_PER_G_16G / 2;

/// One value per sensor; `None` for a sensor without a value.
pub type Peaks = [Option<f32>; ZONES];

/// Which amplitude A_i of a sensor's knock window the decision compares.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[cfg_attr(feature = "defmt", derive(defmt::Format))]
pub enum Feature {
    /// Peak of the dynamic acceleration over the whole window
    /// ([`knock::peak_dynamic`]).
    Peak,
    /// RMS of the dynamic acceleration over the first `samples` samples from
    /// the trigger sample on ([`knock::early_rms`]). This is the window
    /// energy of proposal §4.3, restricted to those samples and expressed as
    /// an amplitude.
    EarlyRms {
        /// Number of samples, counted from the trigger sample; at least 1.
        samples: u8,
    },
}

impl Feature {
    /// A_i of one window in LSB; `pre` is the number of pre-trigger samples
    /// at the start of `window` (the gravity baseline is their mean).
    pub fn measure(&self, window: &[Accel], pre: usize) -> f32 {
        match *self {
            Feature::Peak => knock::peak_dynamic(window, pre),
            Feature::EarlyRms { samples } => knock::early_rms(window, pre, usize::from(samples)),
        }
    }

    /// True unless it asks for the RMS of no samples.
    pub const fn is_valid(&self) -> bool {
        !matches!(self, Feature::EarlyRms { samples: 0 })
    }
}

/// The feature as it stands in the start-up line: `feature=peak`, or
/// `feature=early_rms samples=<N>`.
impl fmt::Display for Feature {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Feature::Peak => f.write_str("feature=peak"),
            Feature::EarlyRms { samples } => write!(f, "feature=early_rms samples={samples}"),
        }
    }
}

/// Scale every peak by its sensor's gain: c_i · A_i.
///
/// A product that is not a finite number (a gain that is NaN or infinite)
/// becomes `None`, so it can neither win the decision nor be printed as a
/// number.
pub fn apply_gains(peaks: &Peaks, gains: &[f32; ZONES]) -> Peaks {
    let mut scaled = [None; ZONES];
    for ((out, peak), gain) in scaled.iter_mut().zip(peaks).zip(gains) {
        *out = peak.map(|a| a * gain).filter(|v| v.is_finite());
    }
    scaled
}

/// Outcome of the zone decision for one knock.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[cfg_attr(feature = "defmt", derive(defmt::Format))]
pub enum Decision {
    /// The knock is in this zone (0…8).
    Zone(u8),
    /// The crosstalk guard rejected the knock: the largest value (`first`)
    /// is less than `ratio` times the second largest (`second`).
    Uncertain {
        /// Sensor with the largest value.
        first: u8,
        /// Sensor with the second largest value.
        second: u8,
    },
    /// No sensor has a value above zero.
    NoSignal,
}

/// Choose the zone: the sensor with the largest value, accepted if that value
/// is at least `ratio` times the second largest.
///
/// - Sensors without a value (`None`) take no part. A value of zero or below
///   counts as no signal, as in [`knock::argmax`].
/// - A single sensor with a signal is accepted: there is nothing to compare
///   it with.
/// - Among equal values the lower sensor number comes first, so two equal
///   largest values are `Uncertain { first, second }` in that order whenever
///   `ratio` is above 1, and `Zone(first)` at `ratio` = 1.
pub fn classify(scaled: &Peaks, ratio: f32) -> Decision {
    let mut values = [0.0f32; ZONES];
    for (value, peak) in values.iter_mut().zip(scaled) {
        *value = peak.unwrap_or(0.0);
    }
    let Some(first) = knock::argmax(&values) else {
        return Decision::NoSignal;
    };
    let largest = values[first];
    values[first] = 0.0;
    match knock::argmax(&values) {
        None => Decision::Zone(first as u8),
        Some(second) if largest >= ratio * values[second] => Decision::Zone(first as u8),
        // Also reached with a ratio that is NaN: the comparison is false.
        Some(second) => Decision::Uncertain {
            first: first as u8,
            second: second as u8,
        },
    }
}

/// True if any axis of any sample in `window` is at or beyond 15.5 g
/// ([`SATURATION_LSB`]): the peak of that sensor is clipped and its A_i is
/// too small.
pub fn saturated(window: &[Accel]) -> bool {
    window.iter().any(|sample| {
        sample
            .to_array()
            .into_iter()
            .any(|axis| i32::from(axis).abs() >= SATURATION_LSB)
    })
}

/// Smallest gain [`Banner::is_valid`] accepts.
pub const GAIN_MIN: f32 = 0.01;
/// Largest gain [`Banner::is_valid`] accepts.
pub const GAIN_MAX: f32 = 100.0;
/// Largest trigger threshold [`Banner::is_valid`] accepts, in mg (full scale).
pub const THRESHOLD_MG_MAX: f32 = 16_000.0;
/// Largest guard ratio [`Banner::is_valid`] accepts.
pub const RATIO_MAX: f32 = 10.0;
/// Longest version text [`Banner::is_valid`] accepts, in bytes.
pub const VERSION_LEN_MAX: usize = 16;

/// Longest start-up line in bytes, without the terminator, for settings that
/// pass [`Banner::is_valid`]: the fixed text, the version, `16000.0`, `10.00`,
/// nine gains of the form `100.0000` with eight commas, and the longest
/// feature.
pub const BANNER_LINE_MAX: usize = "# knock_live  thr_mg= ratio= gains=".len()
    + VERSION_LEN_MAX
    + "16000.0".len()
    + "10.00".len()
    + ZONES * "100.0000".len()
    + (ZONES - 1)
    + " feature=early_rms samples=255".len();

/// Longest `FEAT` line in bytes, without the terminator, for gains up to
/// [`GAIN_MAX`]: a ten-digit knock number, nine values of the form
/// `5542500.0` (the largest possible peak, 65535·√3 LSB = 55.4 g, times
/// [`GAIN_MAX`]) and eight `nan`, each field with its comma.
pub const FEAT_LINE_MAX: usize =
    "FEAT:".len() + 10 + ZONES * ",5542500.0".len() + PIEZO_FIELDS * ",nan".len();

/// Longest `# knock <n> saturated on …` line in bytes, without the
/// terminator: a ten-digit knock number and all nine sensors.
pub const SATURATED_LINE_MAX: usize = "# knock  saturated on".len() + 10 + ZONES * " I0".len();

/// The start-up line with the settings in use:
///
/// ```text
/// # knock_live <version> thr_mg=<f> ratio=<f> gains=<c0>,<c1>,…,<c8> feature=early_rms samples=<N>
/// # knock_live <version> thr_mg=<f> ratio=<f> gains=<c0>,<c1>,…,<c8> feature=peak
/// ```
///
/// The feature comes last: up to the gains the line is the one that firmware
/// without this field sent.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Banner<'a> {
    /// Firmware version, without spaces (for example `0.1.0`).
    pub version: &'a str,
    /// Trigger threshold in mg; printed with one decimal.
    pub threshold_mg: f32,
    /// Crosstalk-guard ratio; printed with two decimals.
    pub ratio: f32,
    /// Gains c_0…c_8; printed with four decimals.
    pub gains: &'a [f32; ZONES],
    /// Which amplitude the decision compares.
    pub feature: Feature,
}

impl Banner<'_> {
    /// True if the settings are usable and their line is at most
    /// [`BANNER_LINE_MAX`] bytes long: a version of 1 to
    /// [`VERSION_LEN_MAX`] bytes without spaces, 0 < threshold ≤
    /// [`THRESHOLD_MG_MAX`], 1 ≤ ratio < [`RATIO_MAX`], every gain in
    /// [`GAIN_MIN`]…[`GAIN_MAX`], and a feature with at least one sample.
    /// `const`, so the firmware checks its settings at compile time.
    pub const fn is_valid(&self) -> bool {
        let version = self.version.as_bytes();
        if version.is_empty() || version.len() > VERSION_LEN_MAX {
            return false;
        }
        let mut i = 0;
        while i < version.len() {
            if !version[i].is_ascii_graphic() {
                return false;
            }
            i += 1;
        }
        // The comparisons are false for NaN, which is therefore rejected.
        if !(self.threshold_mg > 0.0 && self.threshold_mg <= THRESHOLD_MG_MAX) {
            return false;
        }
        if !(self.ratio >= 1.0 && self.ratio < RATIO_MAX) {
            return false;
        }
        let mut k = 0;
        while k < ZONES {
            if !(self.gains[k] >= GAIN_MIN && self.gains[k] <= GAIN_MAX) {
                return false;
            }
            k += 1;
        }
        self.feature.is_valid()
    }
}

impl fmt::Display for Banner<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "# knock_live {} thr_mg={:.1} ratio={:.2} gains=",
            self.version, self.threshold_mg, self.ratio
        )?;
        for (k, gain) in self.gains.iter().enumerate() {
            if k != 0 {
                f.write_str(",")?;
            }
            write!(f, "{gain:.4}")?;
        }
        write!(f, " {}", self.feature)
    }
}

/// The decision line: `HIT:<zone>` with the zone number, or `HIT:?` when no
/// zone was chosen ([`Decision::Uncertain`] and [`Decision::NoSignal`]).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Hit(pub Decision);

impl fmt::Display for Hit {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self.0 {
            Decision::Zone(zone) => write!(f, "HIT:{zone}"),
            Decision::Uncertain { .. } | Decision::NoSignal => f.write_str("HIT:?"),
        }
    }
}

/// The feature line of one knock:
///
/// ```text
/// FEAT:<n>,<A0>,…,<A8>,<t0>,<t1>,<t2>,<t3>,<P0>,<P1>,<P2>,<P3>
/// ```
///
/// `A_i` is `scaled[i]` in mg with one decimal, or `nan` for `None` (and for
/// a value that is not a finite number). The eight piezo fields are `nan`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Feat<'a> {
    /// Knock number, counted from 1.
    pub n: u32,
    /// c_i · A_i in mg per sensor.
    pub scaled: &'a Peaks,
}

impl fmt::Display for Feat<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "FEAT:{}", self.n)?;
        for value in self.scaled {
            match value {
                Some(v) if v.is_finite() => write!(f, ",{v:.1}")?,
                _ => f.write_str(",nan")?,
            }
        }
        for _ in 0..PIEZO_FIELDS {
            f.write_str(",nan")?;
        }
        Ok(())
    }
}

/// The comment line for a knock that saturated at least one sensor:
///
/// ```text
/// # knock <n> saturated on I<k>
/// # knock <n> saturated on I<k> I<m>      (several sensors, in order)
/// ```
///
/// Only meaningful if at least one flag is set; check with
/// [`SaturatedNote::any`] before sending it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SaturatedNote<'a> {
    /// Knock number, counted from 1.
    pub n: u32,
    /// Per sensor: true if its window reached the limit ([`saturated`]).
    pub sensors: &'a [bool; ZONES],
}

impl SaturatedNote<'_> {
    /// True if at least one sensor is flagged.
    pub fn any(&self) -> bool {
        self.sensors.iter().any(|flag| *flag)
    }
}

impl fmt::Display for SaturatedNote<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "# knock {} saturated on", self.n)?;
        for (k, _) in self.sensors.iter().enumerate().filter(|(_, flag)| **flag) {
            write!(f, " I{k}")?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const UNITY: [f32; ZONES] = [1.0; ZONES];
    const EARLY: Feature = Feature::EarlyRms { samples: 4 };

    /// All nine sensors present with the given values.
    fn all(values: [f32; ZONES]) -> Peaks {
        values.map(Some)
    }

    #[test]
    fn gains_scale_each_sensor_and_keep_absent_ones_absent() {
        let mut peaks = all([100.0; ZONES]);
        peaks[4] = None;
        let gains = [1.0, 2.0, 0.5, 1.25, 3.0, 1.0, 1.0, 1.0, 0.1];
        let scaled = apply_gains(&peaks, &gains);
        assert_eq!(scaled[0], Some(100.0));
        assert_eq!(scaled[1], Some(200.0));
        assert_eq!(scaled[2], Some(50.0));
        assert_eq!(scaled[3], Some(125.0));
        assert_eq!(scaled[4], None, "an absent sensor stays absent");
        assert_eq!(scaled[8], Some(10.0));
    }

    #[test]
    fn a_gain_that_is_not_a_number_removes_the_sensor() {
        let mut gains = UNITY;
        gains[2] = f32::NAN;
        gains[5] = f32::INFINITY;
        let scaled = apply_gains(&all([100.0; ZONES]), &gains);
        assert_eq!(scaled[2], None);
        assert_eq!(scaled[5], None);
        assert_eq!(scaled[0], Some(100.0));
    }

    #[test]
    fn gains_can_change_the_winner() {
        let mut peaks = all([10.0; ZONES]);
        peaks[2] = Some(500.0);
        peaks[6] = Some(300.0);
        assert_eq!(
            classify(&apply_gains(&peaks, &UNITY), 1.3),
            Decision::Zone(2)
        );
        let mut gains = UNITY;
        gains[6] = 2.5; // 750 against 500
        assert_eq!(
            classify(&apply_gains(&peaks, &gains), 1.3),
            Decision::Zone(6)
        );
    }

    #[test]
    fn largest_value_wins_when_it_is_clear() {
        let scaled = all([50.0, 80.0, 60.0, 900.0, 300.0, 40.0, 30.0, 20.0, 250.0]);
        assert_eq!(classify(&scaled, 1.3), Decision::Zone(3));
    }

    #[test]
    fn guard_at_and_around_the_ratio() {
        // 1.5 and these values are exact in binary: 150 = 1.5 x 100.
        let mut scaled = all([10.0; ZONES]);
        scaled[1] = Some(100.0);

        scaled[7] = Some(150.0);
        assert_eq!(classify(&scaled, 1.5), Decision::Zone(7), "exactly at");
        scaled[7] = Some(150.1);
        assert_eq!(classify(&scaled, 1.5), Decision::Zone(7), "just above");
        scaled[7] = Some(149.9);
        assert_eq!(
            classify(&scaled, 1.5),
            Decision::Uncertain {
                first: 7,
                second: 1
            },
            "just below"
        );

        // The project's 1.3 is not exact in binary; the limit is whatever
        // `ratio * second` gives in f32.
        let limit = 1.3f32 * 100.0;
        scaled[7] = Some(limit);
        assert_eq!(classify(&scaled, 1.3), Decision::Zone(7));
        scaled[7] = Some(130.1);
        assert_eq!(classify(&scaled, 1.3), Decision::Zone(7));
        scaled[7] = Some(129.9);
        assert_eq!(
            classify(&scaled, 1.3),
            Decision::Uncertain {
                first: 7,
                second: 1
            }
        );
    }

    #[test]
    fn ties_are_uncertain_with_the_lower_sensor_first() {
        let mut scaled = all([10.0; ZONES]);
        scaled[5] = Some(400.0);
        scaled[2] = Some(400.0);
        assert_eq!(
            classify(&scaled, 1.3),
            Decision::Uncertain {
                first: 2,
                second: 5
            }
        );
        // With the guard switched off (ratio 1) the lower sensor wins.
        assert_eq!(classify(&scaled, 1.0), Decision::Zone(2));
        // The second largest value itself may be a tie.
        scaled[2] = Some(900.0);
        scaled[8] = Some(400.0);
        assert_eq!(classify(&scaled, 1.3), Decision::Zone(2));
        assert_eq!(
            classify(&scaled, 3.0),
            Decision::Uncertain {
                first: 2,
                second: 5
            }
        );
    }

    #[test]
    fn absent_sensors_take_no_part() {
        // The two largest are absent: the decision is among the rest.
        let mut scaled = all([50.0, 60.0, 70.0, 80.0, 400.0, 90.0, 100.0, 110.0, 120.0]);
        assert_eq!(classify(&scaled, 1.3), Decision::Zone(4));
        scaled[4] = None;
        assert_eq!(
            classify(&scaled, 1.3),
            Decision::Uncertain {
                first: 8,
                second: 7
            }
        );
        scaled[7] = None;
        scaled[6] = None;
        // 120 against 90: 1.33.
        assert_eq!(classify(&scaled, 1.3), Decision::Zone(8));
    }

    #[test]
    fn a_single_present_sensor_is_accepted() {
        let mut scaled: Peaks = [None; ZONES];
        scaled[6] = Some(12.5);
        assert_eq!(classify(&scaled, 1.3), Decision::Zone(6));
        // Present sensors that measured nothing do not block it either.
        scaled[0] = Some(0.0);
        scaled[1] = Some(0.0);
        assert_eq!(classify(&scaled, 1.3), Decision::Zone(6));
    }

    #[test]
    fn no_signal_when_all_absent_or_zero() {
        assert_eq!(classify(&[None; ZONES], 1.3), Decision::NoSignal);
        assert_eq!(classify(&all([0.0; ZONES]), 1.3), Decision::NoSignal);
        let mut scaled: Peaks = [None; ZONES];
        scaled[3] = Some(f32::NAN);
        assert_eq!(classify(&scaled, 1.3), Decision::NoSignal);
    }

    #[test]
    fn a_ratio_that_is_not_a_number_rejects() {
        let mut scaled = all([10.0; ZONES]);
        scaled[4] = Some(900.0);
        assert_eq!(
            classify(&scaled, f32::NAN),
            Decision::Uncertain {
                first: 4,
                second: 0
            }
        );
    }

    #[test]
    fn saturation_flag_is_set_at_15_5_g_on_any_axis() {
        assert_eq!(SATURATION_LSB, 31_744);
        let rest = Accel::new(0, 0, 2048);
        let mut window = [rest; 20];
        assert!(!saturated(&window));
        assert!(!saturated(&[]));

        window[7] = Accel::new(0, 31_743, 0);
        assert!(!saturated(&window), "one LSB below the limit");
        window[7] = Accel::new(0, 31_744, 0);
        assert!(saturated(&window), "at the limit");
        window[7] = Accel::new(-31_744, 0, 0);
        assert!(saturated(&window), "negative direction");
        window[7] = Accel::new(0, 0, i16::MIN);
        assert!(saturated(&window), "-32768 has no positive counterpart");
        window[7] = Accel::new(0, 0, i16::MAX);
        assert!(saturated(&window));

        // A large vector whose axes all stay below the limit is not flagged.
        window[7] = Accel::new(20_000, 20_000, 20_000);
        assert!(!saturated(&window));
    }

    #[test]
    fn hit_line_format() {
        for zone in 0..ZONES as u8 {
            assert_eq!(Hit(Decision::Zone(zone)).to_string(), format!("HIT:{zone}"));
        }
        assert_eq!(Hit(Decision::Zone(0)).to_string(), "HIT:0");
        assert_eq!(Hit(Decision::Zone(8)).to_string(), "HIT:8");
        assert_eq!(
            Hit(Decision::Uncertain {
                first: 3,
                second: 4
            })
            .to_string(),
            "HIT:?"
        );
        assert_eq!(Hit(Decision::NoSignal).to_string(), "HIT:?");
    }

    #[test]
    fn feat_line_format() {
        let scaled: Peaks = [
            Some(101.25),
            Some(80.44),
            Some(512.96),
            Some(1630.5),
            Some(498.0),
            Some(77.349),
            None,
            Some(0.0),
            Some(240.6),
        ];
        assert_eq!(
            Feat {
                n: 12,
                scaled: &scaled
            }
            .to_string(),
            "FEAT:12,101.2,80.4,513.0,1630.5,498.0,77.3,nan,0.0,240.6,nan,nan,nan,nan,nan,nan,nan,nan"
        );
    }

    #[test]
    fn feat_line_with_no_sensor_is_all_nan() {
        let line = Feat {
            n: 1,
            scaled: &[None; ZONES],
        }
        .to_string();
        assert_eq!(
            line,
            "FEAT:1,nan,nan,nan,nan,nan,nan,nan,nan,nan,nan,nan,nan,nan,nan,nan,nan,nan"
        );
        assert_eq!(line.split(',').count(), 1 + ZONES + PIEZO_FIELDS);
    }

    #[test]
    fn feat_line_never_prints_a_non_finite_number() {
        let mut scaled = all([1.0; ZONES]);
        scaled[0] = Some(f32::NAN);
        scaled[1] = Some(f32::INFINITY);
        let line = Feat {
            n: 3,
            scaled: &scaled,
        }
        .to_string();
        assert!(line.starts_with("FEAT:3,nan,nan,1.0,"), "{line}");
    }

    #[test]
    fn feat_line_stays_within_its_maximum() {
        // The largest peak there can be: every axis from one rail to the
        // other, 65535 LSB x sqrt(3), times the largest gain.
        let peak_mg = bmi160::raw_to_mg_16g_f32(65_535.0 * libm::sqrtf(3.0));
        let scaled = apply_gains(&all([peak_mg; ZONES]), &[GAIN_MAX; ZONES]);
        let line = Feat {
            n: u32::MAX,
            scaled: &scaled,
        }
        .to_string();
        assert_eq!(line.len(), FEAT_LINE_MAX, "{line}");
        assert_eq!(FEAT_LINE_MAX, 137);
    }

    #[test]
    fn banner_line_format() {
        let gains = [1.0, 0.8731, 1.25, 1.0, 2.0, 0.99996, 1.0, 1.10004, 1.0];
        assert_eq!(
            Banner {
                version: "0.1.0",
                threshold_mg: 300.0,
                ratio: 1.3,
                gains: &gains,
                feature: Feature::Peak,
            }
            .to_string(),
            "# knock_live 0.1.0 thr_mg=300.0 ratio=1.30 gains=1.0000,0.8731,1.2500,1.0000,2.0000,1.0000,1.0000,1.1000,1.0000 feature=peak"
        );
        assert_eq!(
            Banner {
                version: "0.1.0",
                threshold_mg: 300.0,
                ratio: 1.1,
                gains: &UNITY,
                feature: EARLY,
            }
            .to_string(),
            "# knock_live 0.1.0 thr_mg=300.0 ratio=1.10 gains=1.0000,1.0000,1.0000,1.0000,1.0000,1.0000,1.0000,1.0000,1.0000 feature=early_rms samples=4"
        );
    }

    #[test]
    fn banner_line_of_the_settings_of_16_december_2026() {
        let gains = [
            1.089, 1.078, 1.125, 0.980, 1.005, 0.996, 0.878, 0.955, 1.212,
        ];
        assert_eq!(
            Banner {
                version: "0.1.0",
                threshold_mg: 300.0,
                ratio: 1.05,
                gains: &gains,
                feature: Feature::Peak,
            }
            .to_string(),
            "# knock_live 0.1.0 thr_mg=300.0 ratio=1.05 gains=1.0890,1.0780,1.1250,0.9800,1.0050,0.9960,0.8780,0.9550,1.2120 feature=peak"
        );
    }

    #[test]
    fn banner_line_starts_like_the_one_without_a_feature() {
        // Up to the gains the line is unchanged, so a program that reads the
        // older line finds every field where it was.
        let line = Banner {
            version: "0.1.0",
            threshold_mg: 300.0,
            ratio: 1.3,
            gains: &UNITY,
            feature: EARLY,
        }
        .to_string();
        let old = "# knock_live 0.1.0 thr_mg=300.0 ratio=1.30 gains=1.0000,1.0000,1.0000,1.0000,1.0000,1.0000,1.0000,1.0000,1.0000";
        assert_eq!(line.strip_prefix(old), Some(" feature=early_rms samples=4"));
    }

    #[test]
    fn banner_line_stays_within_its_maximum() {
        let banner = Banner {
            version: "0.10.12-demo.day",
            threshold_mg: THRESHOLD_MG_MAX,
            ratio: 9.999, // prints as 10.00
            gains: &[GAIN_MAX; ZONES],
            feature: Feature::EarlyRms { samples: u8::MAX },
        };
        assert!(banner.is_valid());
        let line = banner.to_string();
        assert_eq!(line.len(), BANNER_LINE_MAX, "{line}");
        assert_eq!(BANNER_LINE_MAX, 173);
        let peak = Banner {
            feature: Feature::Peak,
            ..banner
        };
        assert!(peak.to_string().len() < BANNER_LINE_MAX);
    }

    #[test]
    fn banner_validity() {
        let ok = Banner {
            version: "0.1.0",
            threshold_mg: 300.0,
            ratio: 1.3,
            gains: &UNITY,
            feature: EARLY,
        };
        assert!(ok.is_valid());
        assert!(Banner { ratio: 1.0, ..ok }.is_valid());
        assert!(
            Banner {
                feature: Feature::Peak,
                ..ok
            }
            .is_valid()
        );
        assert!(
            !Banner {
                feature: Feature::EarlyRms { samples: 0 },
                ..ok
            }
            .is_valid()
        );

        assert!(!Banner { version: "", ..ok }.is_valid());
        assert!(
            !Banner {
                version: "0.1.0 demo",
                ..ok
            }
            .is_valid()
        );
        assert!(
            !Banner {
                version: "0.1.0-much-too-long",
                ..ok
            }
            .is_valid()
        );
        for threshold_mg in [0.0, -1.0, 16_000.5, f32::NAN] {
            assert!(!Banner { threshold_mg, ..ok }.is_valid());
        }
        for ratio in [0.99, 10.0, f32::NAN] {
            assert!(!Banner { ratio, ..ok }.is_valid());
        }
        for bad in [0.0, -1.0, 0.009, 100.5, f32::NAN, f32::INFINITY] {
            let mut gains = UNITY;
            gains[8] = bad;
            assert!(
                !Banner {
                    gains: &gains,
                    ..ok
                }
                .is_valid(),
                "gain {bad}"
            );
        }
    }

    #[test]
    fn saturated_line_format() {
        let mut sensors = [false; ZONES];
        assert!(
            !SaturatedNote {
                n: 1,
                sensors: &sensors
            }
            .any()
        );
        sensors[3] = true;
        let one = SaturatedNote {
            n: 12,
            sensors: &sensors,
        };
        assert!(one.any());
        assert_eq!(one.to_string(), "# knock 12 saturated on I3");
        sensors[0] = true;
        sensors[8] = true;
        assert_eq!(
            SaturatedNote {
                n: 13,
                sensors: &sensors
            }
            .to_string(),
            "# knock 13 saturated on I0 I3 I8"
        );
        let line = SaturatedNote {
            n: u32::MAX,
            sensors: &[true; ZONES],
        }
        .to_string();
        assert_eq!(line.len(), SATURATED_LINE_MAX, "{line}");
    }

    #[test]
    fn feature_measures_what_it_names() {
        let rest = Accel::new(0, 0, 2048);
        let mut window = [rest; 20];
        window[4] = Accel::new(0, 0, 2048 + 800);
        window[5] = Accel::new(0, 0, 2048 - 600);
        window[12] = Accel::new(0, 0, 2048 + 4000);
        assert_eq!(
            Feature::Peak.measure(&window, 4),
            knock::peak_dynamic(&window, 4)
        );
        assert!((Feature::Peak.measure(&window, 4) - 4000.0).abs() < 1e-3);
        assert_eq!(EARLY.measure(&window, 4), knock::early_rms(&window, 4, 4));
        assert!((EARLY.measure(&window, 4) - 500.0).abs() < 1e-3);
        assert_eq!(Feature::Peak.to_string(), "feature=peak");
        assert_eq!(EARLY.to_string(), "feature=early_rms samples=4");
        assert!(Feature::Peak.is_valid() && EARLY.is_valid());
        assert!(!Feature::EarlyRms { samples: 0 }.is_valid());
    }

    /// A sensor far from the knock that rings up late is the loudest of the
    /// whole window, but not of its first samples.
    #[test]
    fn a_late_peak_on_another_sensor_does_not_win_the_early_feature() {
        const PRE: usize = 4;
        let rest = Accel::new(5, -3, 2048);
        let mut windows = [[rest; 20]; ZONES];
        // I2 is next to the knock: 1200 and 900 LSB in the first two samples.
        windows[2][PRE] = Accel::new(5, -3, 2048 + 1200);
        windows[2][PRE + 1] = Accel::new(5, -3, 2048 - 900);
        // I6 is across the plate: little at first, 2000 LSB 25 ms later.
        windows[6][PRE + 1] = Accel::new(5, -3, 2048 + 300);
        windows[6][PRE + 10] = Accel::new(5, -3, 2048 + 2000);
        // I8 has no window.
        let measure = |feature: Feature| -> Peaks {
            core::array::from_fn(|k| (k != 8).then(|| feature.measure(&windows[k], PRE)))
        };
        let early = measure(EARLY);
        assert_eq!(early[8], None);
        assert_eq!(classify(&early, 1.1), Decision::Zone(2));
        assert_eq!(classify(&measure(Feature::Peak), 1.05), Decision::Zone(6));
        // Without I2 the early feature has only I6 left with a signal.
        let mut without = early;
        without[2] = None;
        assert_eq!(classify(&without, 1.1), Decision::Zone(6));
    }

    /// The windows of `testdata/t07_windows.csv` as (zone knocked, windows of
    /// I0…I8); the values are mg, used here as if they were LSB (both
    /// features are linear in the unit).
    fn t07_windows() -> Vec<(usize, [[Accel; 20]; ZONES])> {
        let rows: Vec<Vec<i16>> = include_str!("../testdata/t07_windows.csv")
            .lines()
            .filter(|l| !l.is_empty() && !l.starts_with('#'))
            .map(|l| l.split(',').map(|v| v.parse().unwrap()).collect())
            .collect();
        assert_eq!(rows.len(), 36 * ZONES);
        rows.chunks(ZONES)
            .map(|knock| {
                let zone = knock[0][0] as usize;
                let windows = core::array::from_fn(|k| {
                    let row = &knock[k];
                    assert_eq!((row[0] as usize, row[1] as usize, row.len()), (zone, k, 62));
                    core::array::from_fn(|i| {
                        Accel::new(row[2 + 3 * i], row[3 + 3 * i], row[4 + 3 * i])
                    })
                });
                (zone, windows)
            })
            .collect()
    }

    /// Real knocks, 2 cm beside each sensor (T7 of 16 December 2026). The
    /// same file and the same numbers as `test_t07_windows_match_the_firmware`
    /// in host/tests/test_capture.py.
    #[test]
    fn t07_windows_early_rms_and_peak() {
        const PRE: usize = 4;
        let knocks = t07_windows();
        assert_eq!(knocks.len(), 36);
        let measure = |windows: &[[Accel; 20]; ZONES], feature: Feature| -> Peaks {
            core::array::from_fn(|k| Some(feature.measure(&windows[k], PRE)))
        };

        // The first knock (beside I0), per sensor.
        let early = measure(&knocks[0].1, EARLY);
        let peak = measure(&knocks[0].1, Feature::Peak);
        let want_early = [
            1615.83, 1323.75, 646.48, 334.88, 605.41, 316.37, 365.95, 1569.87, 970.76,
        ];
        let want_peak = [
            2186.59, 2132.52, 984.17, 1244.79, 1295.08, 886.27, 541.19, 2362.44, 1733.20,
        ];
        for k in 0..ZONES {
            assert!((early[k].unwrap() - want_early[k]).abs() < 0.02, "I{k}");
            assert!((peak[k].unwrap() - want_peak[k]).abs() < 0.02, "I{k}");
        }

        // Largest value wins, no gains, no guard.
        let wrong = |feature: Feature| -> Vec<(usize, usize, u8)> {
            knocks
                .iter()
                .enumerate()
                .filter_map(|(i, (zone, windows))| {
                    match classify(&measure(windows, feature), 1.0) {
                        Decision::Zone(z) if usize::from(z) == *zone => None,
                        Decision::Zone(z) => Some((i, *zone, z)),
                        other => panic!("knock {i}: {other:?}"),
                    }
                })
                .collect()
        };
        // (knock in the file, zone knocked, zone named)
        assert_eq!(wrong(EARLY), [(4, 1, 7)]);
        assert_eq!(
            wrong(Feature::Peak),
            [
                (0, 0, 7),
                (1, 0, 7),
                (4, 1, 7),
                (5, 1, 7),
                (7, 1, 7),
                (13, 3, 5),
                (16, 4, 5),
                (20, 5, 3),
                (22, 5, 3)
            ]
        );

        // With the guard of the early RMS, 1.10: the one wrong knock and four
        // right ones become uncertain.
        let (mut right, mut unsure) = (0, 0);
        for (zone, windows) in &knocks {
            match classify(&measure(windows, EARLY), 1.10) {
                Decision::Zone(z) => {
                    assert_eq!(usize::from(z), *zone);
                    right += 1;
                }
                Decision::Uncertain { .. } => unsure += 1,
                Decision::NoSignal => panic!("no signal"),
            }
        }
        assert_eq!((right, unsure), (31, 5));
    }

    /// The firmware's path for one knock: windows → A_i in mg → gains →
    /// decision → lines.
    #[test]
    fn from_windows_to_lines() {
        const PRE: usize = 4;
        let rest = Accel::new(12, -7, 2048);
        // Peak above rest on z, in LSB; `None`: the sensor has no window.
        let peaks_lsb: [Option<i16>; ZONES] = [
            Some(205),
            Some(205),
            Some(410),
            Some(4096),
            Some(2048),
            Some(205),
            None,
            Some(205),
            Some(1024),
        ];
        let mut peaks_mg: Peaks = [None; ZONES];
        let mut clipped = [false; ZONES];
        for (k, peak) in peaks_lsb.iter().enumerate() {
            let Some(peak) = peak else { continue };
            let mut window = [rest; 20];
            window[PRE + 1] = Accel::new(12, -7, 2048 + peak);
            window[PRE + 2] = Accel::new(12, -7, 2048 - peak / 2);
            peaks_mg[k] = Some(bmi160::raw_to_mg_16g_f32(knock::peak_dynamic(&window, PRE)));
            clipped[k] = saturated(&window);
        }
        assert_eq!(clipped, [false; ZONES]);

        // 2000 mg on I3 against 1000 mg on I4.
        let scaled = apply_gains(&peaks_mg, &UNITY);
        let decision = classify(&scaled, 1.3);
        assert_eq!(Hit(decision).to_string(), "HIT:3");
        assert_eq!(
            Feat {
                n: 1,
                scaled: &scaled
            }
            .to_string(),
            "FEAT:1,100.1,100.1,200.2,2000.0,1000.0,100.1,nan,100.1,500.0,nan,nan,nan,nan,nan,nan,nan,nan"
        );

        // A gain of 1.6 on I4 brings it to 1600 mg: 2000 / 1600 = 1.25.
        let mut gains = UNITY;
        gains[4] = 1.6;
        let scaled = apply_gains(&peaks_mg, &gains);
        let decision = classify(&scaled, 1.3);
        assert_eq!(
            decision,
            Decision::Uncertain {
                first: 3,
                second: 4
            }
        );
        assert_eq!(Hit(decision).to_string(), "HIT:?");
        assert_eq!(classify(&scaled, 1.2), Decision::Zone(3));
        assert_eq!(
            Feat {
                n: 2,
                scaled: &scaled
            }
            .to_string(),
            "FEAT:2,100.1,100.1,200.2,2000.0,1600.0,100.1,nan,100.1,500.0,nan,nan,nan,nan,nan,nan,nan,nan"
        );
    }
}
