//! Collection mode (`knock_collect`): the text lines of the raw-window
//! protocol and the pure pieces of its acquisition.
//!
//! Per knock the firmware sends the raw accelerometer window of every sensor
//! and the raw piezo window of all four discs. The lines implement
//! [`core::fmt::Display`] and print without the terminating `\n`, so the
//! firmware formats them straight into its line buffer and the tests here
//! pin the exact text.
//!
//! ```text
//! # knock_collect 0.1.0 thr_counts=60 thr_mg=300.0 imu_pre=4 imu_post=16 imu_hz=400 piezo_pre=100 piezo_post=1000 piezo_hz=100000
//! # status sensors=111111111 state=armed knocks=0 i2c_errors=0 bus_recoveries=0 reinits=0 pauses=0 tx_failed=0
//! # ready
//! K:1,P2,81234
//! I:0,-4,-10830,12,-31,1002
//! P:-100,1908,1907,1894,1893
//! E:1,180,1100,ok
//! ```
//!
//! - [`Banner`], [`Ready`], [`Knock`], [`ImuRow`], [`PiezoRow`], [`End`]: the
//!   lines; [`Source`] and [`Flags`] are fields of them.
//! - [`Status`], [`Acquisition`], [`Fifos`], [`Timing`]: the four
//!   `# status` lines.
//! - [`StreamClock`]: MCU time of a piezo frame, and how late a buffer of
//!   the stream was read.
//! - [`imu_window`]: cut one sensor's window around a trigger time out of
//!   its sample history, with that sensor's sample period.
//! - [`RateEstimate`]: a sensor's sample period, from frames counted
//!   between two readouts.
//! - [`raw_to_mg`]: accelerometer LSB to whole mg.

use core::fmt;

use crate::knock::{self, SampleRing, WindowError};
use crate::piezo::{CHANNELS, Frame};
use crate::{Accel, bmi160};

/// Accelerometer output data rate in Hz, as printed in the settings line.
pub const IMU_HZ: u32 = 400;

/// Piezo sample rate per channel in Hz, as printed in the settings line.
pub const PIEZO_HZ: u32 = 100_000;

/// Number of accelerometers.
pub const SENSORS: usize = 9;

/// Convert a raw sample at ±16 g to whole milli-g, rounded to the nearest
/// (halves away from zero). Gravity is included: nothing is subtracted.
pub const fn raw_to_mg(raw: i16) -> i32 {
    let scaled = raw as i32 * 1000;
    let half = bmi160::LSB_PER_G_16G / 2;
    if scaled >= 0 {
        (scaled + half) / bmi160::LSB_PER_G_16G
    } else {
        (scaled - half) / bmi160::LSB_PER_G_16G
    }
}

/// The settings line, sent at start-up and every few seconds while idle:
///
/// ```text
/// # knock_collect 0.1.0 thr_counts=60 thr_mg=300.0 imu_pre=4 imu_post=16 imu_hz=400 piezo_pre=100 piezo_post=1000 piezo_hz=100000
/// ```
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Banner<'a> {
    /// Firmware version.
    pub version: &'a str,
    /// Piezo trigger threshold in ADC counts from the channel's baseline.
    pub thr_counts: u16,
    /// Accelerometer trigger threshold in mg of dynamic acceleration.
    pub thr_mg: f32,
    /// Accelerometer samples before the trigger sample.
    pub imu_pre: usize,
    /// Accelerometer samples from the trigger sample on.
    pub imu_post: usize,
    /// Piezo frames before the trigger frame.
    pub piezo_pre: usize,
    /// Piezo frames from the trigger frame on.
    pub piezo_post: usize,
}

/// Longest version string for which [`Banner`] stays within
/// [`BANNER_LINE_MAX`].
pub const VERSION_MAX: usize = 16;

/// Longest [`Banner`] line in bytes, without the terminator, for a version
/// of at most [`VERSION_MAX`] bytes, a threshold below 100 000 mg and
/// window lengths below 100 000.
pub const BANNER_LINE_MAX: usize = 160;

impl Banner<'_> {
    /// True if the settings can be used and printed: the version fits, the
    /// thresholds are above zero (and the accelerometer's at most 16 g), and
    /// both windows have a post-trigger part and are shorter than 100 000
    /// samples.
    pub const fn is_valid(&self) -> bool {
        self.version.len() <= VERSION_MAX
            && self.thr_counts > 0
            && self.thr_mg > 0.0
            && self.thr_mg <= 16_000.0
            && self.imu_post > 0
            && self.piezo_post > 0
            && self.imu_pre < 100_000
            && self.imu_post < 100_000
            && self.piezo_pre < 100_000
            && self.piezo_post < 100_000
    }
}

impl fmt::Display for Banner<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "# knock_collect {} thr_counts={} thr_mg={:.1} imu_pre={} imu_post={} imu_hz={} piezo_pre={} piezo_post={} piezo_hz={}",
            self.version,
            self.thr_counts,
            self.thr_mg,
            self.imu_pre,
            self.imu_post,
            IMU_HZ,
            self.piezo_pre,
            self.piezo_post,
            PIEZO_HZ
        )
    }
}

/// `# ready`: the firmware is armed (again).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Ready;

impl fmt::Display for Ready {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("# ready")
    }
}

/// What triggered a knock.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[cfg_attr(feature = "defmt", derive(defmt::Format))]
pub enum Source {
    /// Piezo channel 0…3: printed `P0`…`P3`.
    Piezo(u8),
    /// Accelerometer 0…8: printed `I0`…`I8`. Part of the line format;
    /// `knock_collect` does not send it any more (it does not read the
    /// accelerometers while it waits for a knock).
    Imu(u8),
}

impl fmt::Display for Source {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Source::Piezo(ch) => write!(f, "P{ch}"),
            Source::Imu(k) => write!(f, "I{k}"),
        }
    }
}

/// `K:<n>,<src>,<t_ms>`: knock `n` begins.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Knock {
    /// Knock number, from 1.
    pub n: u32,
    /// What triggered.
    pub src: Source,
    /// MCU time of the trigger in milliseconds since start.
    pub t_ms: u64,
}

/// Longest [`Knock`] line in bytes, without the terminator.
pub const KNOCK_LINE_MAX: usize = 36;

impl fmt::Display for Knock {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "K:{},{},{}", self.n, self.src, self.t_ms)
    }
}

/// `I:<sensor>,<sample>,<t_us>,<x_mg>,<y_mg>,<z_mg>`: one accelerometer
/// sample of a knock window.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ImuRow {
    /// Sensor 0…8.
    pub sensor: u8,
    /// Sample number in the window: `−pre … post − 1`, 0 = the sample
    /// nearest to the trigger time.
    pub sample: i32,
    /// Reconstructed time of the sample relative to the trigger time, in µs.
    pub t_us: i64,
    /// X, Y, Z in mg, gravity included.
    pub mg: [i32; 3],
}

/// Longest [`ImuRow`] line in bytes, without the terminator.
pub const IMU_ROW_LINE_MAX: usize = 60;

impl ImuRow {
    /// Row `index` (from 0) of a window cut by [`imu_window`].
    pub const fn new(sensor: u8, window: &ImuWindow, index: usize, raw: Accel) -> Self {
        let sample = index as i32 - window.pre as i32;
        // Rounded to the nearest µs.
        let offset_ns = sample as i64 * window.period_ns as i64;
        Self {
            sensor,
            sample,
            t_us: window.t0_us + (offset_ns + 500).div_euclid(1000),
            mg: [raw_to_mg(raw.x), raw_to_mg(raw.y), raw_to_mg(raw.z)],
        }
    }
}

impl fmt::Display for ImuRow {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "I:{},{},{},{},{},{}",
            self.sensor, self.sample, self.t_us, self.mg[0], self.mg[1], self.mg[2]
        )
    }
}

/// `P:<sample>,<a0>,<a1>,<a2>,<a3>`: one piezo frame of a knock window, in
/// ADC counts.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PiezoRow {
    /// Frame number in the window: `−pre … post − 1`, 0 = the trigger frame.
    pub sample: i32,
    /// Channels A0…A3 in counts.
    pub counts: Frame,
}

/// Longest [`PiezoRow`] line in bytes, without the terminator.
pub const PIEZO_ROW_LINE_MAX: usize = 37;

impl PiezoRow {
    /// Row `index` (from 0) of a window with `pre` frames before the
    /// trigger frame.
    pub const fn new(index: usize, pre: usize, counts: Frame) -> Self {
        Self {
            sample: index as i32 - pre as i32,
            counts,
        }
    }

    /// True if a channel sits on an ADC rail (0 or 4095 counts).
    pub fn at_rail(&self) -> bool {
        self.counts
            .iter()
            .any(|&c| c == 0 || c >= crate::piezo::ADC_MAX)
    }
}

impl fmt::Display for PiezoRow {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let c = &self.counts;
        write!(f, "P:{},{},{},{},{}", self.sample, c[0], c[1], c[2], c[3])
    }
}

/// The flags of an [`End`] line: what was not as it should be for this
/// knock. Printed as `ok`, or as the words of the set flags joined by `+`,
/// always in the order of the constants below.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Flags(u16);

impl Flags {
    /// Nothing to report: printed `ok`.
    pub const OK: Flags = Flags(0);
    /// `adc_lost`: piezo samples were lost (the ADC buffer overran) while
    /// the firmware was armed, at some time since the previous knock's `E`
    /// line, or during this knock's piezo window. In the second case
    /// `no_piezo` is set as well.
    pub const ADC_LOST: Flags = Flags(1 << 0);
    /// `fifo_overflow`: the FIFO contents of at least one accelerometer
    /// could not be used for this knock: their framing was broken, so the
    /// frames could not be placed in time. (The word is from the time when
    /// a full FIFO was discarded; a full FIFO is now the normal case and is
    /// not flagged.)
    pub const FIFO_OVERFLOW: Flags = Flags(1 << 1);
    /// `imu_missing`: at least one accelerometer is out of the readout (not
    /// answering, or not usable) and has no rows.
    pub const IMU_MISSING: Flags = Flags(1 << 2);
    /// `imu_short`: at least one accelerometer that is in the readout has no
    /// complete window, and so no rows.
    pub const IMU_SHORT: Flags = Flags(1 << 3);
    /// `imu_clip`: an axis reached 15.5 g in a window that was sent.
    pub const IMU_CLIP: Flags = Flags(1 << 4);
    /// `no_piezo`: there are no piezo rows: piezo samples were lost during
    /// the window.
    pub const NO_PIEZO: Flags = Flags(1 << 5);
    /// `piezo_clip`: a piezo sample is on an ADC rail (0 or 4095).
    pub const PIEZO_CLIP: Flags = Flags(1 << 6);
    /// `tx_error`: a line of this knock could not be sent. The row counts
    /// of the `E` line count the rows that were sent.
    pub const TX_ERROR: Flags = Flags(1 << 7);

    /// Every flag with its word, in printing order.
    pub const WORDS: [(Flags, &'static str); 8] = [
        (Flags::ADC_LOST, "adc_lost"),
        (Flags::FIFO_OVERFLOW, "fifo_overflow"),
        (Flags::IMU_MISSING, "imu_missing"),
        (Flags::IMU_SHORT, "imu_short"),
        (Flags::IMU_CLIP, "imu_clip"),
        (Flags::NO_PIEZO, "no_piezo"),
        (Flags::PIEZO_CLIP, "piezo_clip"),
        (Flags::TX_ERROR, "tx_error"),
    ];

    /// Add the flags of `other`.
    pub const fn insert(&mut self, other: Flags) {
        self.0 |= other.0;
    }

    /// Add the flags of `other` if `condition` holds.
    pub const fn insert_if(&mut self, condition: bool, other: Flags) {
        if condition {
            self.0 |= other.0;
        }
    }

    /// True if every flag of `other` is set.
    pub const fn contains(&self, other: Flags) -> bool {
        self.0 & other.0 == other.0
    }

    /// True if no flag is set.
    pub const fn is_ok(&self) -> bool {
        self.0 == 0
    }
}

impl fmt::Display for Flags {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        if self.is_ok() {
            return f.write_str("ok");
        }
        let mut first = true;
        for (flag, word) in Flags::WORDS {
            if self.contains(flag) {
                if !first {
                    f.write_str("+")?;
                }
                f.write_str(word)?;
                first = false;
            }
        }
        Ok(())
    }
}

/// `E:<n>,<imu_rows>,<piezo_rows>,<flags>`: knock `n` is complete.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct End {
    /// Knock number, as in the knock's `K` line.
    pub n: u32,
    /// `I` rows sent for this knock.
    pub imu_rows: u32,
    /// `P` rows sent for this knock.
    pub piezo_rows: u32,
    /// What was not as it should be.
    pub flags: Flags,
}

/// Longest [`End`] line in bytes, without the terminator.
pub const END_LINE_MAX: usize = 120;

impl fmt::Display for End {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "E:{},{},{},{}",
            self.n, self.imu_rows, self.piezo_rows, self.flags
        )
    }
}

/// What the firmware is doing, for the first `# status` line.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[cfg_attr(feature = "defmt", derive(defmt::Format))]
pub enum State {
    /// Waiting for the piezo inputs to stay quiet: `settling`.
    Settling,
    /// Armed and waiting for a knock: `armed`.
    Armed,
    /// The piezo acquisition is not running: `no_adc`.
    NoAdc,
}

impl fmt::Display for State {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            State::Settling => "settling",
            State::Armed => "armed",
            State::NoAdc => "no_adc",
        })
    }
}

/// First status line: the sensors, the state and the fault counters.
///
/// ```text
/// # status sensors=111101111 state=armed knocks=12 i2c_errors=3 bus_recoveries=0 reinits=1 pauses=1 tx_failed=0
/// ```
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Status {
    /// Per sensor I0…I8: in the readout.
    pub in_readout: [bool; SENSORS],
    /// What the firmware is doing.
    pub state: State,
    /// Knocks sent so far.
    pub knocks: u32,
    /// Sensor readouts that failed.
    pub i2c_errors: u32,
    /// Bus recoveries after a transfer that timed out.
    pub bus_recoveries: u32,
    /// Re-initialisations that put a sensor back in the readout.
    pub reinits: u32,
    /// Times the firmware left the armed state for something other than a
    /// knock (`# paused …` lines).
    pub pauses: u32,
    /// Lines that could not be sent.
    pub tx_failed: u32,
}

/// Longest status line of any of the four kinds, in bytes, without the
/// terminator.
pub const STATUS_LINE_MAX: usize = 191;

impl fmt::Display for Status {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("# status sensors=")?;
        for in_readout in self.in_readout {
            f.write_str(if in_readout { "1" } else { "0" })?;
        }
        write!(
            f,
            " state={} knocks={} i2c_errors={} bus_recoveries={} reinits={} pauses={} tx_failed={}",
            self.state,
            self.knocks,
            self.i2c_errors,
            self.bus_recoveries,
            self.reinits,
            self.pauses,
            self.tx_failed
        )
    }
}

/// Second status line: what the two acquisitions lost, and the sample
/// period of each accelerometer. The counts are since start.
///
/// ```text
/// # status acq adc_lost=0 adc_overruns=0 imu_short=0 top_ups=0 rate_rejected=0 period_us=2500,2573,2548,2500,2470,2500,2500,2531,2500
/// ```
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Acquisition {
    /// ADC buffer overruns while armed or during a knock's piezo window.
    pub adc_lost: u32,
    /// ADC buffer overruns in any state (while armed, during a window, and
    /// while waiting for the inputs to settle).
    pub adc_overruns: u32,
    /// Windows of sensors in the readout that were incomplete, over all
    /// knocks.
    pub imu_short: u32,
    /// Extra reads of a sensor whose window was not complete after its
    /// readout.
    pub top_ups: u32,
    /// Measurements of a sensor's sample period that were not used (FIFO
    /// full, or the result too far from 2.5 ms).
    pub rate_rejected: u32,
    /// Per sensor I0…I8: the sample period the windows are placed with, in
    /// ns ([`RateEstimate::period_ns`]); printed in whole µs.
    pub period_ns: [u32; SENSORS],
}

impl Acquisition {
    /// Nothing lost, every sensor at the nominal period.
    pub const fn new() -> Self {
        Self {
            adc_lost: 0,
            adc_overruns: 0,
            imu_short: 0,
            top_ups: 0,
            rate_rejected: 0,
            period_ns: [NOMINAL_PERIOD_NS; SENSORS],
        }
    }
}

impl Default for Acquisition {
    fn default() -> Self {
        Self::new()
    }
}

/// Write `values` separated by commas.
fn comma_list(f: &mut fmt::Formatter<'_>, values: impl Iterator<Item = u32>) -> fmt::Result {
    for (i, value) in values.enumerate() {
        if i > 0 {
            f.write_str(",")?;
        }
        write!(f, "{value}")?;
    }
    Ok(())
}

impl fmt::Display for Acquisition {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "# status acq adc_lost={} adc_overruns={} imu_short={} top_ups={} rate_rejected={} period_us=",
            self.adc_lost, self.adc_overruns, self.imu_short, self.top_ups, self.rate_rejected
        )?;
        // Capped so that the line keeps its length whatever is in it.
        comma_list(
            f,
            self.period_ns
                .iter()
                .map(|&ns| (ns.saturating_add(500) / 1000).min(9999)),
        )
    }
}

/// Third status line: what the accelerometer readouts after the knocks
/// found in the FIFOs. The counts are since start; `frames` and `tail` are
/// those of the last knock, per sensor I0…I8.
///
/// ```text
/// # status fifo broken=0 resyncs=0 skips=27 overreads=0 frames=143,143,143,143,143,143,143,143,143 tail=12,12,13,12,12,12,12,13,12 unusable=000000000
/// ```
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Fifos {
    /// Sensor readouts whose frames could not be placed in time: the bytes
    /// ended in something that is no frame, or a read after the first was
    /// not plain frames.
    pub broken: u32,
    /// Times a readout held bytes that are no frame and the frames were
    /// found again after them.
    pub resyncs: u32,
    /// Readouts that held a skip frame (the FIFO had overflowed: the
    /// normal case for the first read of a sensor after a knock).
    pub skips: u32,
    /// Readouts that ended in the over-read marker (the FIFO held less
    /// than its level said).
    pub overreads: u32,
    /// Frames in the newest run of the first read (the FIFO as the knock
    /// left it; a full FIFO holds 143). 0 before the first knock, and for
    /// a sensor that was not read.
    pub frames: [u16; SENSORS],
    /// Frames of the second read (those that arrived during the first).
    pub tail: [u16; SENSORS],
    /// Per sensor: its last readout could not be used (counted in `broken`).
    /// Stays set after the sensor was set up again until a readout is
    /// usable.
    pub unusable: [bool; SENSORS],
}

impl fmt::Display for Fifos {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "# status fifo broken={} resyncs={} skips={} overreads={} frames=",
            self.broken, self.resyncs, self.skips, self.overreads
        )?;
        // A FIFO holds 143 frames; capped at three digits for the length
        // of the line.
        comma_list(f, self.frames.iter().map(|&n| u32::from(n.min(999))))?;
        f.write_str(" tail=")?;
        comma_list(f, self.tail.iter().map(|&n| u32::from(n.min(999))))?;
        f.write_str(" unusable=")?;
        for unusable in self.unusable {
            f.write_str(if unusable { "1" } else { "0" })?;
        }
        Ok(())
    }
}

/// A duration that is watched for its largest value: since the previous
/// status line and since start, in µs.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Peak {
    /// Largest value since the previous status line.
    pub recent: u32,
    /// Largest value since start.
    pub ever: u32,
}

impl Peak {
    /// Nothing seen yet.
    pub const fn new() -> Self {
        Self { recent: 0, ever: 0 }
    }

    /// Record one value in µs (saturating at `u32::MAX`).
    pub const fn record(&mut self, us: u64) {
        let us = if us > u32::MAX as u64 {
            u32::MAX
        } else {
            us as u32
        };
        if us > self.recent {
            self.recent = us;
        }
        if us > self.ever {
            self.ever = us;
        }
    }

    /// Start a new reporting period: `recent` goes back to 0.
    pub const fn restart(&mut self) {
        self.recent = 0;
    }
}

impl fmt::Display for Peak {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}/{}", self.recent, self.ever)
    }
}

/// Fourth status line: the largest times of the armed loop and of the
/// readout after a knock, each as `<since the previous status line>/<since
/// start>` in µs.
///
/// ```text
/// # status timing late_us=1612/3950 unread_us=10480/13100 proc_us=1110/1330 readout_us=268400/271900 align_us=1498 copy_us=1004
/// ```
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Timing {
    /// Age of the newest piezo sample of a buffer when the buffer had been
    /// read ([`StreamClock::chunk_read`]); the time the read itself takes
    /// is part of it. The ADC buffer overruns when this reaches one buffer
    /// period (10 240 µs).
    pub late: Peak,
    /// Time between two completed reads of the piezo stream: the longest
    /// time the ADC buffer went unread.
    pub unread: Peak,
    /// Time to look through one buffer for the trigger and store it, after
    /// it has been read.
    pub proc: Peak,
    /// Time to read the accelerometer FIFOs of all sensors after a knock
    /// (blocking I2C, while the firmware is not armed).
    pub readout: Peak,
    /// Age of the newest piezo sample at the first read after the stream
    /// was last restarted: the part of `late` that is always there.
    pub align_us: u32,
    /// Time one read of the stream takes when the data is already there
    /// (the copy out of the ADC buffer), measured once at start-up.
    pub copy_us: u32,
}

impl Timing {
    /// Start a new reporting period.
    pub const fn restart(&mut self) {
        self.late.restart();
        self.unread.restart();
        self.proc.restart();
        self.readout.restart();
    }
}

impl fmt::Display for Timing {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "# status timing late_us={} unread_us={} proc_us={} readout_us={} align_us={} copy_us={}",
            self.late, self.unread, self.proc, self.readout, self.align_us, self.copy_us
        )
    }
}

/// Nominal sample period of the accelerometers (400 Hz), in ns.
pub const NOMINAL_PERIOD_NS: u32 = (knock::SAMPLE_PERIOD_US * 1000) as u32;

/// A measurement of a sensor's sample period is used only if it is within
/// this many percent of the nominal period (and one frame, for the frame
/// that may fall on either side of each end). The modules on the bench ran
/// between 2.9 % slow and 1.2 % fast, and t04 and t05 accept 4 %.
pub const RATE_ACCEPT_PERCENT: u64 = 5;

/// A measurement over fewer frames than this is not used: one frame more
/// or less would change it by more than 2.5 %.
pub const RATE_MIN_FRAMES: u32 = 40;

/// Once more frames than this have been counted, the counts are halved, so
/// the estimate follows a slow change (temperature) and the newest
/// measurements keep some weight. 4000 frames are 10 s of measuring.
pub const RATE_MEMORY_FRAMES: u32 = 4000;

/// One sensor's sample period, measured against the MCU's clock.
///
/// FIFO frames carry no time stamps and each module's oscillator runs up
/// to a few percent off 400 Hz. A frame that is `n` frames older than the
/// newest one is therefore not `n × 2.5 ms` older, and `knock_collect`
/// counts back more than a hundred frames from a readout to the knock.
///
/// The period comes from counting: a FIFO that was emptied (or read to its
/// end) at one moment and holds `frames` frames `span_us` later has received
/// that many in that time, give or take one, as long as it did not
/// overflow. [`RateEstimate::add`] sums such measurements; the error of the
/// sum is that of its ends, about 0.4 frames RMS per measurement, so 0.35 %
/// after one measurement of 300 ms and 0.15 % after five.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct RateEstimate {
    frames: u32,
    span_us: u64,
}

impl RateEstimate {
    /// No measurement yet: the nominal period.
    pub const fn new() -> Self {
        Self {
            frames: 0,
            span_us: 0,
        }
    }

    /// Add a measurement: `frames` frames arrived in `span_us`. Returns
    /// false, and changes nothing, if it has fewer than
    /// [`RATE_MIN_FRAMES`] frames or is further than
    /// [`RATE_ACCEPT_PERCENT`] and one frame from the nominal rate.
    pub const fn add(&mut self, frames: u32, span_us: u64) -> bool {
        if frames < RATE_MIN_FRAMES {
            return false;
        }
        let nominal_us = frames as u64 * knock::SAMPLE_PERIOD_US;
        let allowed_us = nominal_us * RATE_ACCEPT_PERCENT / 100 + knock::SAMPLE_PERIOD_US;
        if span_us.abs_diff(nominal_us) > allowed_us {
            return false;
        }
        self.frames += frames;
        self.span_us += span_us;
        if self.frames > RATE_MEMORY_FRAMES {
            self.frames /= 2;
            self.span_us /= 2;
        }
        true
    }

    /// True once a measurement has been taken.
    pub const fn is_measured(&self) -> bool {
        self.frames != 0
    }

    /// Frames the estimate rests on (halved now and then, see
    /// [`RATE_MEMORY_FRAMES`]).
    pub const fn frames(&self) -> u32 {
        self.frames
    }

    /// The sample period in ns: measured, or [`NOMINAL_PERIOD_NS`] before
    /// the first measurement.
    pub const fn period_ns(&self) -> u32 {
        if self.frames == 0 {
            NOMINAL_PERIOD_NS
        } else {
            (self.span_us * 1000 / self.frames as u64) as u32
        }
    }
}

/// MCU time of the frames of a continuous piezo stream that is read in
/// buffers of a fixed number of frames.
///
/// The ADC and the MCU's time base run from the same oscillator, so once
/// one frame's time is known every other follows from counting frames. The
/// known one is the first: the stream is started (older samples discarded)
/// at a known MCU time, [`StreamClock::start`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StreamClock {
    start_us: u64,
    chunk_frames: u32,
    frame_us: u32,
    chunks: u64,
}

impl StreamClock {
    /// A stream whose first frame is sampled at `start_us`, read in buffers
    /// of `chunk_frames` frames of `frame_us` µs each.
    pub const fn start(start_us: u64, chunk_frames: u32, frame_us: u32) -> Self {
        Self {
            start_us,
            chunk_frames,
            frame_us,
            chunks: 0,
        }
    }

    /// Duration of one buffer in µs.
    pub const fn chunk_us(&self) -> u64 {
        self.chunk_frames as u64 * self.frame_us as u64
    }

    /// Buffers read so far.
    pub const fn chunks(&self) -> u64 {
        self.chunks
    }

    /// The next buffer has been read completely at `now_us`. Returns how old
    /// its end is: `now_us` minus the time at which the frame after its
    /// last one is sampled (0 if the read seems to have finished early).
    ///
    /// The reader has lost samples once this reaches the time the ADC's own
    /// buffer holds beyond one read.
    pub const fn chunk_read(&mut self, now_us: u64) -> u64 {
        self.chunks += 1;
        now_us.saturating_sub(self.start_us + self.chunks * self.chunk_us())
    }

    /// MCU time in µs at which frame `index` of the buffer read last was
    /// sampled (its channel 0). `index` may be negative: frames of the
    /// buffer before. `None` before the first buffer, or for a frame from
    /// before the start of the stream.
    pub const fn frame_time_us(&self, index: i64) -> Option<u64> {
        if self.chunks == 0 {
            return None;
        }
        let frame = (self.chunks - 1) as i64 * self.chunk_frames as i64 + index;
        if frame < 0 {
            return None;
        }
        Some(self.start_us + frame as u64 * self.frame_us as u64)
    }
}

/// Where a window cut by [`imu_window`] lies.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ImuWindow {
    /// Sample number (`seq`) of window sample 0 in the sensor's ring.
    pub center: u64,
    /// Samples before sample 0.
    pub pre: usize,
    /// Reconstructed time of sample 0 relative to the trigger time, in µs
    /// (within half a sample period of 0).
    pub t0_us: i64,
    /// The sample period the window was placed with, in ns.
    pub period_ns: u32,
}

/// Cut one sensor's knock window out of its sample history.
///
/// The newest sample of the ring is taken to have the time of the ring's
/// last stamp ([`SampleRing::stamp`]: when the FIFO level of the readout
/// that brought it was read), and the others are `period_ns` apart, counted
/// back from it. Sample 0 is the sample whose time is nearest to
/// `trigger_us` (the earlier one if two are equally near); `out` receives
/// `pre` samples before it and `out.len() − pre` from it on.
///
/// `period_ns` is that sensor's sample period ([`RateEstimate::period_ns`]).
/// It matters: the trigger sample lies up to 130 samples before the newest,
/// and a period that is 3 % off would put the window 4 samples away.
///
/// Errors: [`WindowError::NotYet`] if the window reaches past the newest
/// sample (read the FIFO again), [`WindowError::TooOld`] if it starts
/// before the oldest sample held, or the ring is empty.
pub fn imu_window<const N: usize>(
    ring: &SampleRing<N>,
    trigger_us: u64,
    pre: usize,
    period_ns: u32,
    out: &mut [Accel],
) -> Result<ImuWindow, WindowError> {
    let newest = ring.total().checked_sub(1).ok_or(WindowError::TooOld)?;
    let anchor_us = ring.time_of(newest).ok_or(WindowError::TooOld)?;
    let period = i64::from(period_ns.max(1));
    // How far the trigger lies before the newest sample (negative: after).
    let back_ns = (anchor_us as i64 - trigger_us as i64) * 1000;
    let steps = (back_ns + period / 2).div_euclid(period);
    let center = if steps >= 0 {
        newest
            .checked_sub(steps as u64)
            .ok_or(WindowError::TooOld)?
    } else {
        newest + steps.unsigned_abs()
    };
    knock::extract_window(ring, center, pre, out)?;
    Ok(ImuWindow {
        center,
        pre,
        t0_us: (back_ns - steps * period + 500).div_euclid(1000),
        period_ns,
    })
}

// One row per channel in a piezo line.
const _: () = assert!(CHANNELS == 4);

#[cfg(test)]
mod tests {
    use super::*;

    const BANNER: Banner<'static> = Banner {
        version: "0.1.0",
        thr_counts: 60,
        thr_mg: 300.0,
        imu_pre: 4,
        imu_post: 16,
        piezo_pre: 100,
        piezo_post: 1000,
    };

    #[test]
    fn banner_is_the_documented_line() {
        assert_eq!(
            BANNER.to_string(),
            "# knock_collect 0.1.0 thr_counts=60 thr_mg=300.0 imu_pre=4 imu_post=16 imu_hz=400 piezo_pre=100 piezo_post=1000 piezo_hz=100000"
        );
        assert!(BANNER.is_valid());
    }

    #[test]
    fn banner_validity_and_length() {
        let longest = Banner {
            version: "0123456789abcdef",
            thr_counts: u16::MAX,
            thr_mg: 16_000.0,
            imu_pre: 99_999,
            imu_post: 99_999,
            piezo_pre: 99_999,
            piezo_post: 99_999,
        };
        assert!(longest.is_valid());
        assert!(longest.to_string().len() <= BANNER_LINE_MAX);

        let bad = |change: fn(&mut Banner<'static>)| {
            let mut b = BANNER;
            change(&mut b);
            !b.is_valid()
        };
        assert!(bad(|b| b.version = "0123456789abcdefg"));
        assert!(bad(|b| b.thr_counts = 0));
        assert!(bad(|b| b.thr_mg = 0.0));
        assert!(bad(|b| b.thr_mg = f32::NAN));
        assert!(bad(|b| b.thr_mg = 16_000.5));
        assert!(bad(|b| b.imu_post = 0));
        assert!(bad(|b| b.piezo_post = 0));
        assert!(bad(|b| b.piezo_pre = 100_000));
    }

    #[test]
    fn ready_line() {
        assert_eq!(Ready.to_string(), "# ready");
    }

    #[test]
    fn knock_line() {
        let k = Knock {
            n: 1,
            src: Source::Piezo(2),
            t_ms: 81_234,
        };
        assert_eq!(k.to_string(), "K:1,P2,81234");
        let k = Knock {
            n: 37,
            src: Source::Imu(8),
            t_ms: 5,
        };
        assert_eq!(k.to_string(), "K:37,I8,5");
        let longest = Knock {
            n: u32::MAX,
            src: Source::Imu(8),
            t_ms: u64::MAX,
        };
        assert!(longest.to_string().len() <= KNOCK_LINE_MAX);
    }

    #[test]
    fn mg_is_rounded_to_nearest() {
        assert_eq!(raw_to_mg(0), 0);
        assert_eq!(raw_to_mg(2048), 1000);
        assert_eq!(raw_to_mg(-2048), -1000);
        // 1 LSB = 0.488 mg, 2 LSB = 0.977 mg, 3 LSB = 1.465 mg.
        assert_eq!(raw_to_mg(1), 0);
        assert_eq!(raw_to_mg(2), 1);
        assert_eq!(raw_to_mg(3), 1);
        assert_eq!(raw_to_mg(-1), 0);
        assert_eq!(raw_to_mg(-2), -1);
        // 1024 LSB = 500 mg exactly; 1025 → 500.49; 1023 → 499.51.
        assert_eq!(raw_to_mg(1024), 500);
        assert_eq!(raw_to_mg(1023), 500);
        assert_eq!(raw_to_mg(-1023), -500);
        assert_eq!(raw_to_mg(i16::MAX), 16_000);
        assert_eq!(raw_to_mg(i16::MIN), -16_000);
    }

    #[test]
    fn imu_rows_number_and_time_the_samples() {
        let window = ImuWindow {
            center: 40,
            pre: 4,
            t0_us: -830,
            period_ns: NOMINAL_PERIOD_NS,
        };
        let first = ImuRow::new(0, &window, 0, Accel::new(25, -64, 2052));
        assert_eq!(first.to_string(), "I:0,-4,-10830,12,-31,1002");
        let zero = ImuRow::new(3, &window, 4, Accel::new(0, 0, 2048));
        assert_eq!(zero.to_string(), "I:3,0,-830,0,0,1000");
        let last = ImuRow::new(8, &window, 19, Accel::new(-2048, 4096, i16::MIN));
        assert_eq!(last.to_string(), "I:8,15,36670,-1000,2000,-16000");

        let longest = ImuRow {
            sensor: 8,
            sample: -99_999,
            t_us: i64::MIN / 4,
            mg: [-16_000; 3],
        };
        assert!(longest.to_string().len() <= IMU_ROW_LINE_MAX);

        // A module 3 % slow: the rows are 2575 µs apart.
        let slow = ImuWindow {
            period_ns: 2_575_000,
            ..window
        };
        assert_eq!(ImuRow::new(0, &slow, 0, Accel::default()).t_us, -11_130);
        assert_eq!(ImuRow::new(0, &slow, 19, Accel::default()).t_us, 37_795);
        // Rounded to the nearest µs on both sides of sample 0.
        let odd = ImuWindow {
            period_ns: 2_500_400,
            t0_us: 0,
            ..window
        };
        assert_eq!(ImuRow::new(0, &odd, 3, Accel::default()).t_us, -2_500);
        assert_eq!(ImuRow::new(0, &odd, 2, Accel::default()).t_us, -5_001);
        assert_eq!(ImuRow::new(0, &odd, 6, Accel::default()).t_us, 5_001);
    }

    #[test]
    fn piezo_rows() {
        let first = PiezoRow::new(0, 100, [1908, 1907, 1894, 1893]);
        assert_eq!(first.to_string(), "P:-100,1908,1907,1894,1893");
        let trigger = PiezoRow::new(100, 100, [1975, 1907, 1894, 1893]);
        assert_eq!(trigger.to_string(), "P:0,1975,1907,1894,1893");
        let last = PiezoRow::new(1099, 100, [0, 4095, 7, 12]);
        assert_eq!(last.to_string(), "P:999,0,4095,7,12");
        assert!(!first.at_rail());
        assert!(last.at_rail());
        assert!(PiezoRow::new(0, 0, [1, 2, 3, 4095]).at_rail());
        assert!(PiezoRow::new(0, 0, [1, 2, 0, 4094]).at_rail());
        assert!(!PiezoRow::new(0, 0, [1, 2, 3, 4094]).at_rail());

        let longest = PiezoRow::new(0, 99_999, [4095; 4]);
        assert!(longest.to_string().len() <= PIEZO_ROW_LINE_MAX);
    }

    #[test]
    fn flags_print_in_a_fixed_order() {
        assert_eq!(Flags::OK.to_string(), "ok");
        assert_eq!(Flags::default().to_string(), "ok");
        let mut flags = Flags::OK;
        flags.insert(Flags::NO_PIEZO);
        assert_eq!(flags.to_string(), "no_piezo");
        flags.insert(Flags::ADC_LOST);
        assert_eq!(flags.to_string(), "adc_lost+no_piezo");
        flags.insert_if(false, Flags::IMU_CLIP);
        flags.insert_if(true, Flags::IMU_SHORT);
        assert_eq!(flags.to_string(), "adc_lost+imu_short+no_piezo");
        assert!(flags.contains(Flags::IMU_SHORT));
        assert!(!flags.contains(Flags::IMU_CLIP));
        assert!(!flags.is_ok());

        let mut all = Flags::OK;
        for (flag, _) in Flags::WORDS {
            all.insert(flag);
        }
        assert_eq!(
            all.to_string(),
            "adc_lost+fifo_overflow+imu_missing+imu_short+imu_clip+no_piezo+piezo_clip+tx_error"
        );
        // Each word once, no separators inside a word.
        for (i, (flag, word)) in Flags::WORDS.iter().enumerate() {
            assert_eq!(flag.to_string(), *word);
            assert!(!word.contains(['+', ',', ' ']));
            assert!(
                Flags::WORDS[..i]
                    .iter()
                    .all(|(f, w)| f != flag && w != word)
            );
        }
    }

    #[test]
    fn end_line() {
        let e = End {
            n: 1,
            imu_rows: 180,
            piezo_rows: 1100,
            flags: Flags::OK,
        };
        assert_eq!(e.to_string(), "E:1,180,1100,ok");
        let mut flags = Flags::IMU_SHORT;
        flags.insert(Flags::IMU_CLIP);
        let e = End {
            n: 12,
            imu_rows: 160,
            piezo_rows: 1100,
            flags,
        };
        assert_eq!(e.to_string(), "E:12,160,1100,imu_short+imu_clip");

        let mut all = Flags::OK;
        for (flag, _) in Flags::WORDS {
            all.insert(flag);
        }
        let longest = End {
            n: u32::MAX,
            imu_rows: u32::MAX,
            piezo_rows: u32::MAX,
            flags: all,
        };
        assert!(longest.to_string().len() <= END_LINE_MAX);
    }

    #[test]
    fn status_lines() {
        let mut in_readout = [true; SENSORS];
        in_readout[4] = false;
        let status = Status {
            in_readout,
            state: State::Armed,
            knocks: 12,
            i2c_errors: 3,
            bus_recoveries: 0,
            reinits: 1,
            pauses: 1,
            tx_failed: 0,
        };
        assert_eq!(
            status.to_string(),
            "# status sensors=111101111 state=armed knocks=12 i2c_errors=3 bus_recoveries=0 reinits=1 pauses=1 tx_failed=0"
        );
        assert_eq!(
            Acquisition::new().to_string(),
            "# status acq adc_lost=0 adc_overruns=0 imu_short=0 top_ups=0 rate_rejected=0 period_us=2500,2500,2500,2500,2500,2500,2500,2500,2500"
        );
        let mut acq = Acquisition {
            imu_short: 2,
            top_ups: 1,
            ..Acquisition::default()
        };
        // Rounded to whole µs.
        acq.period_ns[1] = 2_573_499;
        acq.period_ns[4] = 2_469_500;
        assert_eq!(
            acq.to_string(),
            "# status acq adc_lost=0 adc_overruns=0 imu_short=2 top_ups=1 rate_rejected=0 period_us=2500,2573,2500,2500,2470,2500,2500,2500,2500"
        );
        assert_eq!(
            Fifos::default().to_string(),
            "# status fifo broken=0 resyncs=0 skips=0 overreads=0 frames=0,0,0,0,0,0,0,0,0 tail=0,0,0,0,0,0,0,0,0 unusable=000000000"
        );
        let mut fifos = Fifos {
            skips: 27,
            frames: [143; SENSORS],
            tail: [12; SENSORS],
            ..Fifos::default()
        };
        fifos.frames[8] = 142;
        fifos.tail[2] = 13;
        fifos.unusable[5] = true;
        assert_eq!(
            fifos.to_string(),
            "# status fifo broken=0 resyncs=0 skips=27 overreads=0 frames=143,143,143,143,143,143,143,143,142 tail=12,12,13,12,12,12,12,12,12 unusable=000001000"
        );
        let mut timing = Timing::default();
        timing.late.record(3950);
        timing.unread.record(13_100);
        timing.proc.record(1330);
        timing.readout.record(271_900);
        timing.restart();
        timing.late.record(1612);
        timing.unread.record(10_480);
        timing.proc.record(1110);
        timing.readout.record(268_400);
        timing.align_us = 1498;
        timing.copy_us = 1004;
        assert_eq!(
            timing.to_string(),
            "# status timing late_us=1612/3950 unread_us=10480/13100 proc_us=1110/1330 readout_us=268400/271900 align_us=1498 copy_us=1004"
        );
    }

    #[test]
    fn status_lines_stay_within_the_limit() {
        let status = Status {
            in_readout: [true; SENSORS],
            state: State::Settling,
            knocks: u32::MAX,
            i2c_errors: u32::MAX,
            bus_recoveries: u32::MAX,
            reinits: u32::MAX,
            pauses: u32::MAX,
            tx_failed: u32::MAX,
        };
        assert!(status.to_string().len() <= STATUS_LINE_MAX);
        let acq = Acquisition {
            adc_lost: u32::MAX,
            adc_overruns: u32::MAX,
            imu_short: u32::MAX,
            top_ups: u32::MAX,
            rate_rejected: u32::MAX,
            period_ns: [u32::MAX; SENSORS],
        };
        assert!(acq.to_string().len() <= STATUS_LINE_MAX);
        assert!(
            acq.to_string()
                .ends_with("period_us=9999,9999,9999,9999,9999,9999,9999,9999,9999")
        );
        let fifos = Fifos {
            broken: u32::MAX,
            resyncs: u32::MAX,
            skips: u32::MAX,
            overreads: u32::MAX,
            frames: [u16::MAX; SENSORS],
            tail: [u16::MAX; SENSORS],
            unusable: [true; SENSORS],
        };
        assert!(fifos.to_string().len() <= STATUS_LINE_MAX);
        let mut timing = Timing::default();
        for peak in [
            &mut timing.late,
            &mut timing.unread,
            &mut timing.proc,
            &mut timing.readout,
        ] {
            peak.record(u64::MAX);
        }
        timing.align_us = u32::MAX;
        timing.copy_us = u32::MAX;
        assert_eq!(timing.late.ever, u32::MAX);
        assert!(timing.to_string().len() <= STATUS_LINE_MAX);
        assert_eq!(State::NoAdc.to_string(), "no_adc");
    }

    #[test]
    fn stream_clock_times_frames_and_lateness() {
        // Stream started at 1 000 000 µs, buffers of 1024 frames of 10 µs.
        let mut clock = StreamClock::start(1_000_000, 1024, 10);
        assert_eq!(clock.chunk_us(), 10_240);
        assert_eq!(clock.frame_time_us(0), None);

        // First buffer read 500 µs after its last frame.
        assert_eq!(clock.chunk_read(1_010_740), 500);
        assert_eq!(clock.frame_time_us(0), Some(1_000_000));
        assert_eq!(clock.frame_time_us(1023), Some(1_010_230));
        assert_eq!(clock.frame_time_us(-1), None);

        // Second buffer read late by 3 ms; frame times do not move.
        assert_eq!(clock.chunk_read(1_023_480), 3000);
        assert_eq!(clock.frame_time_us(0), Some(1_010_240));
        assert_eq!(clock.frame_time_us(-2), Some(1_010_220));
        assert_eq!(clock.frame_time_us(512), Some(1_015_360));
        assert_eq!(clock.chunks(), 2);

        // A read that finishes "early" (clock granularity) is not negative.
        assert_eq!(clock.chunk_read(1_030_700), 0);
    }

    /// A ring with `n` samples whose x is the sample number, the newest
    /// stamped at `newest_us`.
    fn ring_with(n: u64, newest_us: u64) -> SampleRing<64> {
        let mut ring = SampleRing::new();
        for seq in 0..n {
            ring.push(Accel::new(seq as i16, 0, 2048));
        }
        ring.stamp(newest_us);
        ring
    }

    #[test]
    fn imu_window_is_centred_on_the_nearest_sample() {
        // 40 samples, sample 39 at 100 000 µs: sample s at 2500 s + 2500.
        let ring = ring_with(40, 100_000);
        let mut out = [Accel::default(); 20];

        // Trigger at 51 000 µs: nearest is sample 19 (50 000), 1000 early.
        let w = imu_window(&ring, 51_000, 4, NOMINAL_PERIOD_NS, &mut out).unwrap();
        assert_eq!(w.center, 19);
        assert_eq!(w.pre, 4);
        assert_eq!(w.t0_us, -1000);
        let xs: Vec<i16> = out.iter().map(|a| a.x).collect();
        assert_eq!(xs, (15..35).collect::<Vec<i16>>());
        // The rows carry sample numbers −4…15 and times 2500 µs apart.
        let rows: Vec<ImuRow> = out
            .iter()
            .enumerate()
            .map(|(i, a)| ImuRow::new(2, &w, i, *a))
            .collect();
        assert_eq!(rows[0].sample, -4);
        assert_eq!(rows[0].t_us, -11_000);
        assert_eq!(rows[4].sample, 0);
        assert_eq!(rows[4].t_us, -1000);
        assert_eq!(rows[19].sample, 15);
        assert_eq!(rows[19].t_us, 36_500);

        // Exactly between two samples: the earlier one (as `seq_at` rounds).
        let w = imu_window(&ring, 51_250, 4, NOMINAL_PERIOD_NS, &mut out).unwrap();
        assert_eq!((w.center, w.t0_us), (19, -1250));
        let w = imu_window(&ring, 51_251, 4, NOMINAL_PERIOD_NS, &mut out).unwrap();
        assert_eq!((w.center, w.t0_us), (20, 1249));
    }

    #[test]
    fn imu_window_reports_what_is_missing() {
        let ring = ring_with(40, 100_000);
        let mut out = [Accel::default(); 20];
        // Post-trigger samples not there yet: sample 24 is the last centre
        // with 16 samples from it on.
        assert!(imu_window(&ring, 62_500, 4, NOMINAL_PERIOD_NS, &mut out).is_ok());
        assert_eq!(
            imu_window(&ring, 65_000, 4, NOMINAL_PERIOD_NS, &mut out),
            Err(WindowError::NotYet)
        );
        // A trigger after the newest sample.
        assert_eq!(
            imu_window(&ring, 150_000, 4, NOMINAL_PERIOD_NS, &mut out),
            Err(WindowError::NotYet)
        );
        // Pre-trigger samples from before the history began.
        assert_eq!(
            imu_window(&ring, 7_500, 4, NOMINAL_PERIOD_NS, &mut out),
            Err(WindowError::TooOld)
        );
        assert!(imu_window(&ring, 12_500, 4, NOMINAL_PERIOD_NS, &mut out).is_ok());
        // A trigger before sample 0, and an empty ring.
        assert_eq!(
            imu_window(&ring, 0, 4, NOMINAL_PERIOD_NS, &mut out),
            Err(WindowError::TooOld)
        );
        let empty: SampleRing<64> = SampleRing::new();
        assert_eq!(
            imu_window(&empty, 50_000, 4, NOMINAL_PERIOD_NS, &mut out),
            Err(WindowError::TooOld)
        );

        // History overwritten: 100 samples through a ring of 64.
        let ring = ring_with(100, 250_000);
        // Oldest held is sample 36; sample 39 is at 100 000 µs, and a
        // window around it would start at sample 35, which is gone.
        assert_eq!(
            imu_window(&ring, 100_000, 4, NOMINAL_PERIOD_NS, &mut out),
            Err(WindowError::TooOld)
        );
        assert!(imu_window(&ring, 102_500, 4, NOMINAL_PERIOD_NS, &mut out).is_ok());
    }

    #[test]
    fn imu_window_after_a_later_readout_keeps_its_place() {
        // The window is chosen by time, so reading more samples (a new
        // stamp) does not move it.
        let mut ring = ring_with(30, 75_000);
        let mut out = [Accel::default(); 20];
        assert_eq!(
            imu_window(&ring, 51_000, 4, NOMINAL_PERIOD_NS, &mut out),
            Err(WindowError::NotYet)
        );
        for seq in 30..45 {
            ring.push(Accel::new(seq, 0, 2048));
        }
        ring.stamp(112_500);
        let w = imu_window(&ring, 51_000, 4, NOMINAL_PERIOD_NS, &mut out).unwrap();
        assert_eq!((w.center, w.t0_us), (19, -1000));
        assert_eq!(out[4].x, 19);
    }

    /// What `knock_collect` does after a knock, for one sensor: a ring
    /// filled from a FIFO readout whose newest frame is stamped, the
    /// trigger far back. Sample `seq` was really taken at
    /// `first_us + seq × true_period_ns`.
    fn readout_ring(n: u64, first_us: u64, true_period_ns: u64) -> (SampleRing<192>, u64) {
        let mut ring = SampleRing::new();
        for seq in 0..n {
            ring.push(Accel::new(seq as i16, 0, 2048));
        }
        let newest_us = first_us + (n - 1) * true_period_ns / 1000;
        ring.stamp(newest_us);
        (ring, newest_us)
    }

    #[test]
    fn a_window_far_back_needs_the_sensors_own_period() {
        // A module 2.9 % slow (2575 µs), 158 frames read, the newest at the
        // stamp. The knock was at the time of sample 27: 131 samples back.
        let true_period_ns = 2_575_000;
        let (ring, _) = readout_ring(158, 1_000_000, true_period_ns);
        let trigger_us = 1_000_000 + 27 * 2575;
        let mut out = [Accel::default(); 20];

        // With the nominal period the window lands 4 samples early.
        let w = imu_window(&ring, trigger_us, 4, NOMINAL_PERIOD_NS, &mut out).unwrap();
        assert_eq!(w.center, 23);
        // With the measured one it is where the knock was.
        let w = imu_window(&ring, trigger_us, 4, 2_575_000, &mut out).unwrap();
        assert_eq!((w.center, w.t0_us, w.period_ns), (27, 0, 2_575_000));
        assert_eq!(out[0].x, 23);
        assert_eq!(out[19].x, 42);
        // A period measured 0.35 % off (one measurement) is still within
        // half a sample over that distance.
        let w = imu_window(&ring, trigger_us, 4, 2_584_000, &mut out).unwrap();
        assert_eq!(w.center, 27);
        assert!(w.t0_us.abs() <= 1250, "{}", w.t0_us);

        // A fast module (1.2 %), the same distance: nominal is 2 late.
        let (ring, _) = readout_ring(158, 1_000_000, 2_470_000);
        let trigger_us = 1_000_000 + 27 * 2470;
        let w = imu_window(&ring, trigger_us, 4, NOMINAL_PERIOD_NS, &mut out).unwrap();
        assert_eq!(w.center, 29);
        let w = imu_window(&ring, trigger_us, 4, 2_470_000, &mut out).unwrap();
        assert_eq!((w.center, w.t0_us), (27, 0));
    }

    #[test]
    fn a_window_is_placed_from_the_newest_frame_of_a_readout() {
        // The first read of an overflowed FIFO (143 frames) and the second
        // (12 frames) in one ring; the stamp belongs to the newest of them.
        let (mut ring, _) = readout_ring(143, 2_000_000, 2_500_000);
        let mut out = [Accel::default(); 20];
        // The trigger at sample 10: its window is within the first read.
        assert!(imu_window(&ring, 2_025_000, 4, NOMINAL_PERIOD_NS, &mut out).is_ok());
        for seq in 143..155 {
            ring.push(Accel::new(seq, 0, 2048));
        }
        ring.stamp(2_000_000 + 154 * 2500);
        let w = imu_window(&ring, 2_025_000, 4, NOMINAL_PERIOD_NS, &mut out).unwrap();
        assert_eq!((w.center, w.t0_us), (10, 0));
        // The stamp is up to one period late (the newest frame is older
        // than the level read): the window moves by at most one sample.
        ring.stamp(2_000_000 + 154 * 2500 + 2499);
        let w = imu_window(&ring, 2_025_000, 4, NOMINAL_PERIOD_NS, &mut out).unwrap();
        assert_eq!((w.center, w.t0_us), (9, -1));
        // A trigger whose pre-trigger samples the FIFO had already
        // overwritten: sample 3 would need sample −1.
        assert_eq!(
            imu_window(&ring, 2_007_500, 4, NOMINAL_PERIOD_NS, &mut out),
            Err(WindowError::TooOld)
        );
        // A trigger whose last samples have not been read yet.
        assert_eq!(
            imu_window(
                &ring,
                2_000_000 + 142 * 2500,
                4,
                NOMINAL_PERIOD_NS,
                &mut out
            ),
            Err(WindowError::NotYet)
        );
    }

    #[test]
    fn rate_estimate_starts_nominal_and_sums_measurements() {
        let mut rate = RateEstimate::new();
        assert!(!rate.is_measured());
        assert_eq!(rate.period_ns(), NOMINAL_PERIOD_NS);
        assert_eq!(RateEstimate::default(), rate);

        // 300 ms on a module 2.9 % slow: 116 or 117 frames.
        assert!(rate.add(116, 300_000));
        assert!(rate.is_measured());
        assert_eq!(rate.period_ns(), 2_586_206);
        assert!(rate.add(117, 300_000));
        assert_eq!(rate.frames(), 233);
        assert_eq!(rate.period_ns(), 2_575_107);
        // The error of the sum is that of its ends.
        for _ in 0..4 {
            assert!(rate.add(116, 299_000));
            assert!(rate.add(117, 301_000));
        }
        assert!(rate.period_ns().abs_diff(2_575_000) < 500);
    }

    #[test]
    fn rate_estimate_rejects_what_cannot_be_a_rate() {
        let mut rate = RateEstimate::new();
        // Too few frames.
        assert!(!rate.add(RATE_MIN_FRAMES - 1, 97_500));
        assert!(rate.add(RATE_MIN_FRAMES, 100_000));
        let before = rate;
        // A FIFO that was full, read as if it had counted: 143 frames in
        // 600 ms.
        assert!(!rate.add(143, 600_000));
        // A sensor that stopped: 40 frames in 300 ms.
        assert!(!rate.add(40, 300_000));
        // 6 % fast and 6 % slow.
        assert!(!rate.add(120, 282_000));
        assert!(!rate.add(120, 321_000));
        assert_eq!(rate, before);
        // 4 % either way is a module.
        assert!(rate.add(120, 288_000));
        assert!(rate.add(120, 312_000));
        // One frame either way at 5 %: the ends.
        assert!(rate.add(120, 300_000 + 15_000 + 2_500));
        assert!(!rate.add(120, 300_000 + 15_000 + 2_501));
    }

    #[test]
    fn rate_estimate_forgets_slowly() {
        let mut rate = RateEstimate::new();
        for _ in 0..33 {
            assert!(rate.add(120, 300_000));
        }
        assert_eq!(rate.frames(), 3960);
        assert!(rate.add(120, 300_000));
        // Halved: the period stays.
        assert_eq!(rate.frames(), 2040);
        assert_eq!(rate.period_ns(), NOMINAL_PERIOD_NS);
        // The module warms up and runs 1 % slower: the estimate follows.
        for _ in 0..40 {
            assert!(rate.add(120, 303_000));
        }
        assert!(rate.frames() <= RATE_MEMORY_FRAMES);
        assert!(rate.period_ns() > 2_517_000, "{}", rate.period_ns());
    }
}
