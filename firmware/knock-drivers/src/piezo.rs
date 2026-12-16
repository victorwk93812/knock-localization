//! Signal helpers for the four piezo channels: pure functions and small state
//! machines, no HAL, unit-tested on the host.
//!
//! The ADC scans the channels in a fixed order, so the sample stream is
//! *interleaved*: `ch0, ch1, ch2, ch3, ch0, ch1, ...`. One group of
//! [`CHANNELS`] samples is a [`Frame`]. Samples are raw 12-bit counts
//! (0..=[`ADC_MAX`]). The front end is biased to mid-supply, but while the
//! ADC scans the inputs idle at about 1900 counts (1.53 V), below mid-scale
//! ([`MID_SCALE`], 2048): the sampling ADC loads the bias network. Nothing
//! here relies on the absolute level; baselines are measured.
//!
//! - [`frames`], [`channel`], [`deinterleave`]: split the interleaved stream.
//! - [`IdleStats`]: exact running mean / RMS noise / min / max per channel.
//! - [`SpikeCounter`]: counts one-sample spikes, see below.
//! - [`Trigger`]: "any channel stays beyond a threshold from its own baseline
//!   for [`TRIGGER_RUN`] samples in a row", with a slowly tracking baseline.
//! - [`Recorder`]: pre/post-trigger window capture into a ring, optionally
//!   decimated with peak hold; [`Window`] reads the result in time order.
//! - [`first_run`]: the same "several samples in a row" rule for a slice.
//! - [`onset`], [`onset_baseline_len`], [`onset_time_us`], [`arrival_order`]:
//!   arrival time per channel with scan-skew correction. The onset of the
//!   channel that triggered lies before the trigger; see [`ONSET_GUARD`].
//! - [`extremes`]: min / max and flat-top (clamp) detection.
//! - [`envelope`], [`ring_down`]: decay time of a knock.
//!
//! # One-sample spikes
//!
//! The inputs carry spikes exactly one sample (10 µs) wide, of both
//! polarities (numbers at [`TRIGGER_RUN`]). They are not signal from the
//! discs, and a knock lasts milliseconds, so every *decision* in this module
//! asks for several consecutive samples: the trigger ([`Trigger::push`]), the
//! onset ([`onset`]) and "did this channel respond" ([`first_run`]). The
//! decimating [`Recorder`] takes a 3-point median before its peak hold, which
//! keeps spikes out of the ring-down measurement. Values that are only
//! *reported* stay raw: [`ChannelStats`], [`extremes`], the full-rate
//! recorder and `stats::peak_abs_dev`. A reported minimum, maximum or peak
//! can therefore be a spike.

use crate::stats;

/// Number of piezo channels in one scan.
pub const CHANNELS: usize = 4;

/// Largest 12-bit ADC code (the upper rail).
pub const ADC_MAX: u16 = 4095;

/// Mid-scale of the 12-bit range, in counts: the level of the mid-rail bias
/// without sampling load, and the starting value of a baseline before one has
/// been measured. While the ADC scans, the inputs idle lower, at about 1900
/// counts (1.53 V).
pub const MID_SCALE: u16 = 2048;

/// Consecutive samples of one channel that must lie beyond the threshold, on
/// the same side of the baseline, before the [`Trigger`] fires (3 samples =
/// 30 µs at 100 kS/s). Also the run length [`onset`] asks for.
///
/// Reason: on the bench (t09 on 10 December 2026, on battery) three of the
/// four inputs carried about 500 spikes per second, each exactly one sample
/// wide (488 of 492 spikes of 15 counts or more on A0), of both polarities and
/// up to about 64 counts, with the next sample back at the noise level. A
/// trigger on single samples at 60 counts fired on them every half second: 94
/// windows in 64 s, almost none of them a knock. The input network (10 kΩ,
/// 1 nF, τ = 10 µs) cannot pass anything from the disc that rises and
/// vanishes within one sample: a 60-count spike at the pin would leave about
/// 22 counts on the next sample. A real knock stays beyond the threshold for
/// many samples. Three in a row rejects one-sample spikes, and two of them
/// side by side, and costs 20 µs of trigger delay, which the reported lag
/// ([`Fired::lag`]) takes back out of the timing.
///
/// What the rule cannot see: a signal that changes side faster than every
/// three samples (above about 17 kHz) never fires it, whatever its size. The
/// input filter's corner is 16 kHz.
pub const TRIGGER_RUN: u8 = 3;

/// Deviation from a channel's mean, in counts, above which a sample whose two
/// neighbours stay within it counts as a one-sample spike ([`SpikeCounter`],
/// and the baseline statistics of [`onset`]). 15 counts is 5 to 15 times the
/// idle RMS measured so far (1.0 to 2.9 counts).
pub const SPIKE_COUNTS: u16 = 15;

/// Entries at the end of the pre-trigger part of a full-rate window that are
/// neither baseline nor skipped by the onset search (50 samples = 0.5 ms at
/// 100 kS/s). See [`onset_baseline_len`] and [`onset`].
///
/// Reason: the [`Trigger`] fires at its threshold (60 counts in the bench
/// tests and the application), the onset rule at max(8 σ, 6 counts). On the
/// channel that triggered, the signal passes the onset level first and the
/// trigger level later, so its onset lies *before* the trigger entry, and the
/// last pre-trigger samples already hold the knock. Counted as baseline they
/// raise σ and with it the onset threshold; and a search that starts at the
/// trigger entry cannot place that onset before 0. Both errors fall on the
/// nearest disc only, so they bias every arrival-time difference.
///
/// How long the rise from the onset level to the trigger level takes was
/// measured on the seven t09 recordings of 10 December 2026 (discs tapped on
/// the bench, not knocks on the assembled plate; 216 complete windows, 60
/// with a signal that fires the present trigger). With a baseline of the
/// first 50 rows, in the 35 windows that fire at rows 98..=102 and are quiet
/// in those 50 rows (8 σ below 30 counts), the onset of the channel that
/// fires lies 0.8 to 27.7 samples before the trigger: median 3.0, 90 % within
/// 16; the 22 hard taps (peak above 1400 counts) within 17.4; the longest
/// rises belong to weak signals (peaks of 85 to 180 counts). The longest of
/// all is 38.9 samples, in a window that fires 0.2 ms late (peak 107
/// counts). 50 covers that with a quarter to spare and leaves 50 baseline
/// samples of the 100 pre-trigger entries, as many as the trigger replays in
/// this module's tests use.
///
/// What it cannot cover: a signal that needs more than 0.5 ms from the onset
/// level to the trigger level. Its first samples are then in the baseline
/// again and raise σ, and the onset is found late or not at all.
/// `testdata/t09_knock.csv` is such a signal: slow, about 85 counts, moving
/// during the whole 1 ms before the trigger (σ of its first 50 rows is 9.7
/// counts, so 8 σ is above the trigger level, and the onset comes out 59 µs
/// *after* the trigger).
pub const ONSET_GUARD: usize = 50;

/// One scan: one sample per channel, in channel order.
pub type Frame = [u16; CHANNELS];

/// Iterate over the complete frames of an interleaved buffer.
///
/// A trailing partial frame is ignored.
pub fn frames(interleaved: &[u16]) -> impl ExactSizeIterator<Item = Frame> + Clone + '_ {
    interleaved.as_chunks::<CHANNELS>().0.iter().copied()
}

/// Iterate over the samples of one channel of an interleaved buffer.
///
/// Only complete frames are used. An out-of-range `ch` yields nothing.
pub fn channel(interleaved: &[u16], ch: usize) -> impl Iterator<Item = u16> + Clone + '_ {
    frames(interleaved).filter_map(move |frame| frame.get(ch).copied())
}

/// Copy one channel of an interleaved buffer into `out`.
///
/// Returns the number of samples written: the smaller of the number of
/// complete frames and `out.len()`.
pub fn deinterleave(interleaved: &[u16], ch: usize, out: &mut [u16]) -> usize {
    let mut n = 0;
    for (dst, src) in out.iter_mut().zip(channel(interleaved, ch)) {
        *dst = src;
        n += 1;
    }
    n
}

/// Convert raw counts to millivolts for a given full-scale reference.
///
/// `counts * vref_mv / 4095`, rounded to nearest.
pub const fn counts_to_mv(counts: u16, vref_mv: u32) -> u32 {
    (counts as u32 * vref_mv + ADC_MAX as u32 / 2) / ADC_MAX as u32
}

/// Running statistics of one channel, exact in integer arithmetic.
///
/// Unlike [`stats::mean`] this does not lose precision over the hundreds of
/// thousands of samples of a multi-second idle measurement.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ChannelStats {
    n: u32,
    sum: u64,
    sum_sq: u64,
    min: u16,
    max: u16,
}

impl Default for ChannelStats {
    fn default() -> Self {
        Self::new()
    }
}

impl ChannelStats {
    /// An empty accumulator.
    pub const fn new() -> Self {
        Self {
            n: 0,
            sum: 0,
            sum_sq: 0,
            min: u16::MAX,
            max: 0,
        }
    }

    /// Add one sample. Samples beyond `u32::MAX` are ignored.
    pub fn push(&mut self, v: u16) {
        if self.n == u32::MAX {
            return;
        }
        self.n += 1;
        self.sum += u64::from(v);
        self.sum_sq += u64::from(v) * u64::from(v);
        self.min = self.min.min(v);
        self.max = self.max.max(v);
    }

    /// Number of samples seen.
    pub const fn count(&self) -> u32 {
        self.n
    }

    /// Mean in counts. `None` if empty.
    pub fn mean(&self) -> Option<f32> {
        (self.n != 0).then(|| (self.sum as f64 / f64::from(self.n)) as f32)
    }

    /// RMS deviation from the mean (population standard deviation) in counts.
    /// `None` if empty.
    pub fn std_dev(&self) -> Option<f32> {
        if self.n == 0 {
            return None;
        }
        // n·Σx² − (Σx)² is exact in u128 and never negative.
        let n = u128::from(self.n);
        let num = n * u128::from(self.sum_sq) - u128::from(self.sum) * u128::from(self.sum);
        let var = num as f64 / (n * n) as f64;
        Some(libm::sqrt(var) as f32)
    }

    /// Smallest sample. `None` if empty.
    pub fn min(&self) -> Option<u16> {
        (self.n != 0).then_some(self.min)
    }

    /// Largest sample. `None` if empty.
    pub fn max(&self) -> Option<u16> {
        (self.n != 0).then_some(self.max)
    }
}

/// Running statistics of all four channels.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct IdleStats {
    /// Per-channel accumulators, indexed by channel.
    pub ch: [ChannelStats; CHANNELS],
}

impl IdleStats {
    /// Empty accumulators.
    pub const fn new() -> Self {
        Self {
            ch: [ChannelStats::new(); CHANNELS],
        }
    }

    /// Add one frame.
    pub fn push_frame(&mut self, frame: Frame) {
        for (acc, v) in self.ch.iter_mut().zip(frame) {
            acc.push(v);
        }
    }

    /// Add every complete frame of an interleaved buffer.
    pub fn push_interleaved(&mut self, interleaved: &[u16]) {
        for frame in frames(interleaved) {
            self.push_frame(frame);
        }
    }

    /// Number of frames seen.
    pub const fn frames(&self) -> u32 {
        self.ch[0].count()
    }

    /// Per-channel means rounded to counts; [`MID_SCALE`] for an empty channel.
    pub fn means(&self) -> Frame {
        let mut out = [MID_SCALE; CHANNELS];
        for (o, acc) in out.iter_mut().zip(&self.ch) {
            if let Some(m) = acc.mean() {
                *o = libm::roundf(m) as u16;
            }
        }
        out
    }
}

/// One-sample spikes of one channel, see [`SpikeCounter`].
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct ChannelSpikes {
    /// Samples beyond the limit whose two neighbours are within it.
    pub isolated: u32,
    /// Largest deviation among the isolated ones, in counts (0 if none).
    pub largest: u16,
    /// Samples beyond the limit with a neighbour that is beyond it too: not
    /// one-sample spikes but signal, hum or a wrong reference.
    pub other: u32,
    /// Deviation of the newest sample if it is beyond the limit, else 0.
    last: u16,
    /// Whether the sample before the newest one was beyond the limit.
    before_last: bool,
}

/// Counts, per channel, the samples that deviate from a reference level by
/// more than a limit while both their neighbours do not: spikes exactly one
/// sample wide.
///
/// Feed it a continuous stream; the neighbours are remembered across calls.
/// The very first sample has no left neighbour (taken as quiet), and the last
/// sample fed is not judged, because its right neighbour is not known yet.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SpikeCounter {
    limit: u16,
    /// Per-channel results, indexed by channel.
    pub ch: [ChannelSpikes; CHANNELS],
}

impl SpikeCounter {
    /// A counter for deviations of more than `limit` counts (see
    /// [`SPIKE_COUNTS`]).
    pub const fn new(limit: u16) -> Self {
        Self {
            limit,
            ch: [ChannelSpikes {
                isolated: 0,
                largest: 0,
                other: 0,
                last: 0,
                before_last: false,
            }; CHANNELS],
        }
    }

    /// The limit in counts (a deviation must be strictly larger).
    pub const fn limit(&self) -> u16 {
        self.limit
    }

    /// Add one frame; `reference` is the level each channel is compared with
    /// (its mean).
    pub fn push_frame(&mut self, frame: Frame, reference: Frame) {
        for ((acc, sample), level) in self.ch.iter_mut().zip(frame).zip(reference) {
            let dev = sample.abs_diff(level);
            let beyond = dev > self.limit;
            // Judge the previous sample now that its right neighbour is known.
            if acc.last != 0 {
                if acc.before_last || beyond {
                    acc.other = acc.other.saturating_add(1);
                } else {
                    acc.isolated = acc.isolated.saturating_add(1);
                    acc.largest = acc.largest.max(acc.last);
                }
            }
            acc.before_last = acc.last != 0;
            acc.last = if beyond { dev } else { 0 };
        }
    }

    /// Add every complete frame of an interleaved buffer.
    pub fn push_interleaved(&mut self, interleaved: &[u16], reference: Frame) {
        for frame in frames(interleaved) {
            self.push_frame(frame, reference);
        }
    }
}

/// What [`Trigger::push`] reports when the trigger fires.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Fired {
    /// The channel that fired; with several in the same frame, the one whose
    /// newest sample deviates most.
    pub channel: usize,
    /// How many frames before the frame just pushed the run began: the run
    /// length minus one. **The trigger time is that first sample**, so the
    /// number of samples asked for does not shift any timing.
    pub lag: usize,
}

/// Threshold trigger: fires when a channel has stayed more than `threshold`
/// counts from its own baseline, on the same side of it, for a number of
/// consecutive samples ([`TRIGGER_RUN`] unless chosen otherwise).
///
/// A single sample beyond the threshold, however large, does not fire it; see
/// [`TRIGGER_RUN`] for the reason. The trigger keeps the length of each
/// channel's present run, so feed it every frame of a continuous stream
/// ([`Trigger::push`]) and call [`Trigger::reset`] after a gap.
///
/// The baseline is set from an idle measurement ([`Trigger::set_baseline`])
/// and can follow slow drift ([`Trigger::track`]).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Trigger {
    /// Baselines in 1/256 count (Q8), so slow tracking does not stall.
    baseline_q8: [i32; CHANNELS],
    threshold: u16,
    /// Consecutive samples required, at least 1.
    run: u8,
    /// Present run per channel: `+n` after `n` samples in a row above the
    /// threshold, `-n` below it, 0 within. Saturates.
    runs: [i16; CHANNELS],
}

impl Trigger {
    /// A trigger with every baseline at [`MID_SCALE`] that asks for
    /// [`TRIGGER_RUN`] consecutive samples.
    pub const fn new(threshold: u16) -> Self {
        Self::with_run(threshold, TRIGGER_RUN)
    }

    /// Like [`Trigger::new`], asking for `run` consecutive samples (0 is taken
    /// as 1). `run = 1` fires on single samples.
    pub const fn with_run(threshold: u16, run: u8) -> Self {
        Self {
            baseline_q8: [(MID_SCALE as i32) << 8; CHANNELS],
            threshold,
            run: if run == 0 { 1 } else { run },
            runs: [0; CHANNELS],
        }
    }

    /// Threshold in counts (the deviation must be strictly larger).
    pub const fn threshold(&self) -> u16 {
        self.threshold
    }

    /// Consecutive samples beyond the threshold that fire the trigger.
    pub const fn run(&self) -> u8 {
        self.run
    }

    /// Forget the runs in progress. Call when the stream is not continuous
    /// (after discarding or losing samples).
    pub fn reset(&mut self) {
        self.runs = [0; CHANNELS];
    }

    /// Set every baseline, in counts. Also forgets the runs in progress,
    /// which were measured against the old baseline.
    pub fn set_baseline(&mut self, baseline: Frame) {
        for (b, v) in self.baseline_q8.iter_mut().zip(baseline) {
            *b = i32::from(v) << 8;
        }
        self.reset();
    }

    /// Current baselines rounded to counts.
    pub fn baseline(&self) -> Frame {
        let mut out = [0; CHANNELS];
        for (o, b) in out.iter_mut().zip(self.baseline_q8) {
            *o = ((b + 128) >> 8).clamp(0, i32::from(ADC_MAX)) as u16;
        }
        out
    }

    /// Move each baseline a quarter of the way toward the mean of a *quiet*
    /// interleaved buffer. Does nothing for a buffer without a complete frame.
    ///
    /// Samples beyond the threshold are left out of the mean. A buffer counts
    /// as quiet when the trigger did not fire in it, and since single samples
    /// do not fire it, a quiet buffer can hold spikes above the threshold;
    /// leaving them out keeps them from pulling the baseline. (Spikes below
    /// the threshold are averaged in: one of 60 counts in 1024 frames moves
    /// the baseline by 0.015 count.)
    pub fn track(&mut self, quiet: &[u16]) {
        let limit = i32::from(self.threshold) << 8;
        let mut sum = [0u64; CHANNELS];
        let mut n = [0u32; CHANNELS];
        for frame in frames(quiet) {
            for (ch, (&sample, &baseline)) in frame.iter().zip(&self.baseline_q8).enumerate() {
                if ((i32::from(sample) << 8) - baseline).abs() <= limit {
                    sum[ch] += u64::from(sample);
                    n[ch] += 1;
                }
            }
        }
        for (b, (sum, n)) in self.baseline_q8.iter_mut().zip(sum.into_iter().zip(n)) {
            if n != 0 {
                let mean_q8 = ((sum << 8) / u64::from(n)) as i32;
                *b += (mean_q8 - *b) / 4;
            }
        }
    }

    /// Feed the next frame of the stream. Returns `Some` when a channel has
    /// now been beyond the threshold, on one side of its baseline, for the
    /// required number of consecutive samples.
    ///
    /// [`Fired::lag`] tells how many frames ago that run began; the trigger
    /// time is the run's first sample. While a run goes on, every further
    /// frame reports again with the same lag, so only the first report of a
    /// run points at its first sample; callers act on the first report.
    pub fn push(&mut self, frame: Frame) -> Option<Fired> {
        let limit = i32::from(self.threshold) << 8;
        let mut best: Option<(usize, u32)> = None;
        for (ch, ((&sample, &baseline), run)) in frame
            .iter()
            .zip(&self.baseline_q8)
            .zip(&mut self.runs)
            .enumerate()
        {
            // Compare in Q8 so the hot path needs no rounding of the baseline.
            let dev = (i32::from(sample) << 8) - baseline;
            *run = if dev > limit {
                (*run).max(0).saturating_add(1)
            } else if dev < -limit {
                (*run).min(0).saturating_sub(1)
            } else {
                0
            };
            let dev = dev.unsigned_abs();
            if run.unsigned_abs() >= u16::from(self.run) && best.is_none_or(|(_, d)| dev > d) {
                best = Some((ch, dev));
            }
        }
        best.map(|(channel, _)| Fired {
            channel,
            lag: usize::from(self.run) - 1,
        })
    }

    /// Feed an interleaved buffer frame by frame until the trigger fires:
    /// `(index of the frame that completed the run, what fired)`. The run
    /// began [`Fired::lag`] frames earlier, which can be in the buffer fed
    /// before this one. The frames after the firing one are not looked at.
    pub fn find(&mut self, interleaved: &[u16]) -> Option<(usize, Fired)> {
        frames(interleaved)
            .enumerate()
            .find_map(|(i, f)| self.push(f).map(|fired| (i, fired)))
    }

    /// True if no channel has a run in progress: the last frame pushed had
    /// every channel within the threshold (or nothing was pushed since
    /// [`Trigger::reset`]).
    pub fn at_rest(&self) -> bool {
        self.runs == [0; CHANNELS]
    }

    /// [`Trigger::find`] and, if nothing fired, [`Trigger::track`] in one
    /// pass over the buffer: the same return value, and the same baselines
    /// and runs afterwards, as
    ///
    /// ```ignore
    /// let fired = trigger.find(buf);
    /// if fired.is_none() { trigger.track(buf); }
    /// ```
    ///
    /// It is cheaper on quiet data, which is what a program that waits for a
    /// knock sees nearly all the time: a frame with every sample within the
    /// threshold, arriving while no run is in progress, cannot change the
    /// trigger's state, so it costs one comparison and one addition per
    /// sample and [`Trigger::push`] is not called for it. A frame with a
    /// sample beyond the threshold (a spike, or a knock) goes through
    /// [`Trigger::push`], and so do the frames after it until every run has
    /// ended.
    pub fn scan(&mut self, interleaved: &[u16]) -> Option<(usize, Fired)> {
        let limit = i32::from(self.threshold) << 8;
        // The samples `push` leaves alone and `track` averages: `lo..=hi` in
        // whole counts. `s·256 − b > limit` is `s > floor((b + limit) / 256)`,
        // and `s·256 − b < −limit` is `s < ceil((b − limit) / 256)`. Kept as
        // `lo` and `hi − lo`, so one unsigned comparison tests a sample; an
        // empty band (threshold 0, baseline between two counts) becomes one
        // that no 16-bit sample is in.
        let mut lo = [0u32; CHANNELS];
        let mut span = [0u32; CHANNELS];
        for ch in 0..CHANNELS {
            let hi = ((self.baseline_q8[ch] + limit) >> 8).min(i32::from(u16::MAX));
            let low = ((self.baseline_q8[ch] - limit + 255) >> 8).max(0);
            if low <= hi {
                lo[ch] = low as u32;
                span[ch] = (hi - low) as u32;
            } else {
                lo[ch] = 1 << 16;
            }
        }
        let within = |sample: u16, ch: usize| u32::from(sample).wrapping_sub(lo[ch]) <= span[ch];

        let mut sum = [0u64; CHANNELS];
        let mut n = [0u32; CHANNELS];
        let mut at_rest = self.at_rest();
        let mut index = 0;
        // In blocks short enough for 32-bit sums of 12-bit (or any 16-bit)
        // samples.
        for block in interleaved.chunks(CHANNELS << 15) {
            let mut block_sum = [0u32; CHANNELS];
            let mut block_n = [0u32; CHANNELS];
            for frame in frames(block) {
                let [a, b, c, d] = frame;
                if at_rest && within(a, 0) && within(b, 1) && within(c, 2) && within(d, 3) {
                    block_sum[0] = block_sum[0].wrapping_add(u32::from(a));
                    block_sum[1] = block_sum[1].wrapping_add(u32::from(b));
                    block_sum[2] = block_sum[2].wrapping_add(u32::from(c));
                    block_sum[3] = block_sum[3].wrapping_add(u32::from(d));
                } else {
                    for ch in 0..CHANNELS {
                        if within(frame[ch], ch) {
                            block_sum[ch] = block_sum[ch].wrapping_add(u32::from(frame[ch]));
                        } else {
                            // Left out of the mean.
                            block_n[ch] = block_n[ch].wrapping_sub(1);
                        }
                    }
                    if let Some(fired) = self.push(frame) {
                        return Some((index, fired));
                    }
                    at_rest = self.at_rest();
                }
                index += 1;
            }
            let frames_in_block = (block.len() / CHANNELS) as u32;
            for ch in 0..CHANNELS {
                sum[ch] += u64::from(block_sum[ch]);
                n[ch] += frames_in_block.wrapping_add(block_n[ch]);
            }
        }
        for (b, (sum, n)) in self.baseline_q8.iter_mut().zip(sum.into_iter().zip(n)) {
            if n != 0 {
                let mean_q8 = ((sum << 8) / u64::from(n)) as i32;
                *b += (mean_q8 - *b) / 4;
            }
        }
        None
    }
}

/// Pre/post-trigger window capture.
///
/// Frames are written continuously into a ring. When the caller reports a
/// trigger, the recorder keeps `pre` entries from before the trigger and
/// records `post` more (the first of them holds the trigger frame), then
/// stops; [`Recorder::window`] returns the `pre + post` entries in time order.
///
/// # Decimation
///
/// With `decim > 1` each ring entry stands for `decim` consecutive frames and
/// holds, per channel, the sample of that group that deviates most from the
/// baseline given to [`Recorder::arm`] (*peak hold*). The envelope of an
/// oscillation survives the decimation, which plain "every n-th sample" would
/// alias away.
///
/// Peak hold alone would also keep every one-sample spike (see
/// [`TRIGGER_RUN`]): at 500 spikes per second and 25 frames per entry, one
/// entry in eight would hold one. So with `decim > 1` each channel first
/// passes a 3-point median (the middle value of a sample, the one before and
/// the one after), which removes anything one sample wide and delays the
/// stream by one frame (10 µs). An entry is then still a count that was
/// sampled, but not always the largest of its group. With `decim == 1` the
/// ring holds the raw samples, spikes included.
#[derive(Debug)]
pub struct Recorder<'a> {
    ring: &'a mut [u16],
    pre: usize,
    post: usize,
    decim: usize,
    baseline: Frame,
    /// Next entry to write.
    write: usize,
    /// Entries written since `arm`, saturating at the ring capacity.
    stored: usize,
    /// Entries still to write after the trigger; `None` while waiting.
    remaining: Option<usize>,
    bin: Frame,
    bin_len: usize,
    /// The two frames before the present one, older first, for the median
    /// (`decim > 1` only); `None` before the first frame.
    last: Option<[Frame; 2]>,
}

/// Middle value of three.
fn median3(a: u16, b: u16, c: u16) -> u16 {
    a.min(b).max(a.max(b).min(c))
}

impl<'a> Recorder<'a> {
    /// Create a recorder for `pre` entries before and `post` entries from the
    /// trigger on, each entry covering `decim` frames.
    ///
    /// Returns `None` if `post` or `decim` is 0 or `storage` holds fewer than
    /// `(pre + post) * CHANNELS` samples.
    pub fn new(storage: &'a mut [u16], pre: usize, post: usize, decim: usize) -> Option<Self> {
        let needed = pre.checked_add(post)?.checked_mul(CHANNELS)?;
        if post == 0 || decim == 0 || storage.len() < needed {
            return None;
        }
        Some(Self {
            ring: &mut storage[..needed],
            pre,
            post,
            decim,
            baseline: [MID_SCALE; CHANNELS],
            write: 0,
            stored: 0,
            remaining: None,
            bin: [0; CHANNELS],
            bin_len: 0,
            last: None,
        })
    }

    /// Ring capacity in entries (`pre + post`).
    pub const fn capacity(&self) -> usize {
        self.pre + self.post
    }

    /// Entries kept from before the trigger.
    pub const fn pre(&self) -> usize {
        self.pre
    }

    /// Frames per entry.
    pub const fn decimation(&self) -> usize {
        self.decim
    }

    /// Forget everything recorded and wait for a new trigger. `baseline` is
    /// the reference for peak-hold decimation.
    pub fn arm(&mut self, baseline: Frame) {
        self.baseline = baseline;
        self.write = 0;
        self.stored = 0;
        self.remaining = None;
        self.bin_len = 0;
        self.last = None;
    }

    /// True once the trigger has been accepted (recording the post part, or
    /// finished).
    pub const fn triggered(&self) -> bool {
        self.remaining.is_some()
    }

    /// True when the window is complete. Further frames are ignored until
    /// [`Recorder::arm`].
    pub const fn is_done(&self) -> bool {
        matches!(self.remaining, Some(0))
    }

    /// Feed one frame; `hit` tells whether this frame is the trigger frame.
    ///
    /// Same as [`Recorder::push_lagged`] with a lag of 0.
    pub fn push(&mut self, frame: Frame, hit: bool) -> bool {
        self.push_lagged(frame, hit.then_some(0))
    }

    /// Feed one frame; `fired` is `Some(lag)` if the trigger fired on this
    /// frame for a run that began `lag` frames earlier ([`Fired::lag`]). The
    /// trigger entry of the window is the one that holds that earlier frame.
    ///
    /// A trigger is only accepted once `pre` entries of history exist before
    /// the trigger entry, so a completed window is always full. Returns
    /// [`Recorder::is_done`].
    ///
    /// The lag is honoured up to `post − 1` entries; beyond that the trigger
    /// entry is placed as early as the window allows.
    pub fn push_lagged(&mut self, frame: Frame, fired: Option<usize>) -> bool {
        if self.is_done() {
            return true;
        }
        let sample = if self.decim == 1 {
            frame
        } else {
            // 3-point median per channel. The very first frame stands in for
            // the two that would precede it.
            let [a, b] = self.last.unwrap_or([frame; 2]);
            self.last = Some([b, frame]);
            core::array::from_fn(|ch| median3(a[ch], b[ch], frame[ch]))
        };
        if self.bin_len == 0 {
            self.bin = sample;
        } else {
            for ((held, &sample), &base) in self.bin.iter_mut().zip(&sample).zip(&self.baseline) {
                if sample.abs_diff(base) > held.abs_diff(base) {
                    *held = sample;
                }
            }
        }
        self.bin_len += 1;
        if let Some(lag) = fired
            && self.remaining.is_none()
        {
            // Entries completed since the one that holds the trigger frame:
            // `bin_len - 1` frames of the present entry precede this frame.
            let earlier = lag.saturating_sub(self.bin_len - 1);
            let back = earlier.div_ceil(self.decim).min(self.post - 1);
            if self.stored >= self.pre + back {
                self.remaining = Some(self.post - back);
            }
        }
        if self.bin_len == self.decim {
            self.bin_len = 0;
            let at = self.write * CHANNELS;
            self.ring[at..at + CHANNELS].copy_from_slice(&self.bin);
            self.write = (self.write + 1) % self.capacity();
            self.stored = (self.stored + 1).min(self.capacity());
            if let Some(left) = self.remaining.as_mut() {
                *left -= 1;
            }
        }
        self.is_done()
    }

    /// Feed every frame of an interleaved buffer in which the trigger did
    /// not fire: the same as [`Recorder::push_lagged`] with `None` for each
    /// frame, and the same state afterwards. Returns [`Recorder::is_done`].
    ///
    /// While the recorder waits for a trigger at full rate (`decim == 1`)
    /// the frames are copied in at most two pieces, and only the newest
    /// [`Recorder::capacity`] of them: a program that waits for a knock can
    /// hand over each quiet buffer whole. Otherwise (decimating, or after
    /// the trigger) the frames are pushed one by one.
    pub fn extend_waiting(&mut self, interleaved: &[u16]) -> bool {
        if self.decim != 1 || self.remaining.is_some() {
            for frame in frames(interleaved) {
                if self.push_lagged(frame, None) {
                    break;
                }
            }
            return self.is_done();
        }
        let capacity = self.capacity();
        let count = interleaved.len() / CHANNELS;
        let Some(newest) = frames(interleaved).last() else {
            return false;
        };
        // Frames before `skip` would be overwritten by later ones.
        let skip = count.saturating_sub(capacity);
        let kept = &interleaved[skip * CHANNELS..count * CHANNELS];
        let at = (self.write + skip) % capacity;
        let first = (capacity - at).min(count - skip) * CHANNELS;
        self.ring[at * CHANNELS..at * CHANNELS + first].copy_from_slice(&kept[..first]);
        self.ring[..kept.len() - first].copy_from_slice(&kept[first..]);
        self.write = (self.write + count) % capacity;
        self.stored = self.stored.saturating_add(count).min(capacity);
        // What `push_lagged` leaves behind after the last frame.
        self.bin = newest;
        self.bin_len = 0;
        false
    }

    /// The captured window, oldest entry first. `None` until
    /// [`Recorder::is_done`].
    pub fn window(&self) -> Option<Window<'_>> {
        self.is_done().then_some(Window {
            ring: self.ring,
            start: self.write,
            len: self.capacity(),
            pre: self.pre,
        })
    }
}

/// A completed capture: `len()` entries in time order; entry [`Window::pre`]
/// contains the trigger.
#[derive(Debug, Clone, Copy)]
pub struct Window<'a> {
    ring: &'a [u16],
    start: usize,
    len: usize,
    pre: usize,
}

impl Window<'_> {
    /// Number of entries.
    pub const fn len(&self) -> usize {
        self.len
    }

    /// True for a window without entries (never produced by [`Recorder`]).
    pub const fn is_empty(&self) -> bool {
        self.len == 0
    }

    /// Index of the entry that contains the trigger frame.
    pub const fn pre(&self) -> usize {
        self.pre
    }

    /// Entry `i` (0 = oldest). `None` past the end.
    pub fn frame(&self, i: usize) -> Option<Frame> {
        if i >= self.len {
            return None;
        }
        let at = ((self.start + i) % self.len) * CHANNELS;
        let s = &self.ring[at..at + CHANNELS];
        Some([s[0], s[1], s[2], s[3]])
    }

    /// All entries in time order.
    pub fn frames(&self) -> impl Iterator<Item = Frame> + '_ {
        (0..self.len).filter_map(|i| self.frame(i))
    }

    /// Copy one channel in time order into `out` as signed samples (12-bit
    /// counts always fit), ready for the [`stats`] functions.
    ///
    /// Returns the number of samples written (`min(len, out.len())`; 0 for an
    /// out-of-range channel).
    pub fn copy_channel(&self, ch: usize, out: &mut [i16]) -> usize {
        if ch >= CHANNELS {
            return 0;
        }
        let mut n = 0;
        for (dst, frame) in out.iter_mut().zip(self.frames()) {
            *dst = frame[ch] as i16;
            n += 1;
        }
        n
    }
}

/// Index of the first sample of the first run of `run` consecutive samples, at
/// or after `start`, that all deviate from `baseline` by more than `threshold`
/// on the same side: the rule of [`Trigger`] for a slice of one channel.
///
/// A run cut short by the end of the slice does not count. `run = 0` is taken
/// as 1. `None` if there is no such run.
pub fn first_run(
    samples: &[i16],
    baseline: f32,
    threshold: f32,
    run: usize,
    start: usize,
) -> Option<usize> {
    let run = run.max(1);
    let (mut len, mut side) = (0usize, 0i8);
    for (i, &s) in samples.iter().enumerate().skip(start) {
        let dev = f32::from(s) - baseline;
        let now = if dev > threshold {
            1
        } else if dev < -threshold {
            -1
        } else {
            0
        };
        len = if now != 0 && now == side { len + 1 } else { 1 };
        side = now;
        if now != 0 && len >= run {
            return Some(i + 1 - len);
        }
    }
    None
}

/// Mean and standard deviation of a baseline, leaving out one-sample spikes:
/// samples more than [`SPIKE_COUNTS`] from the plain mean whose neighbours
/// within the baseline are not. `None` for an empty slice.
///
/// One spike of 64 counts among 100 samples of 1 count RMS would raise σ to
/// 6.5 counts and with it an 8 σ threshold from 8 to 52 counts.
fn baseline_stats(baseline: &[i16]) -> Option<(f32, f32)> {
    let rough = stats::mean(baseline)?;
    let beyond = |i: usize| {
        baseline
            .get(i)
            .is_some_and(|&s| libm::fabsf(f32::from(s) - rough) > f32::from(SPIKE_COUNTS))
    };
    // Sums of deviations from the rough mean: small numbers, exact in f32.
    let (mut n, mut sum, mut sum_sq) = (0u32, 0f32, 0f32);
    for (i, &s) in baseline.iter().enumerate() {
        let spike = beyond(i) && !(i > 0 && beyond(i - 1)) && !beyond(i + 1);
        if !spike {
            let d = f32::from(s) - rough;
            n += 1;
            sum += d;
            sum_sq += d * d;
        }
    }
    if n == 0 {
        return Some((rough, 0.0));
    }
    let shift = sum / n as f32;
    let var = (sum_sq / n as f32 - shift * shift).max(0.0);
    Some((rough + shift, libm::sqrtf(var)))
}

/// Number of entries at the start of a window with `pre` pre-trigger entries
/// that serve as the baseline of [`onset`]: the pre-trigger part without its
/// last [`ONSET_GUARD`] entries, but never less than half of it (a window
/// with a short pre-trigger part keeps `pre - pre / 2`).
///
/// 100 → 50, 30 → 15, 1 → 1, 0 → 0. The host uses the same rule
/// (`onset_baseline_len` in `host/bench/capture.py`).
pub const fn onset_baseline_len(pre: usize) -> usize {
    let half = pre / 2;
    pre - if ONSET_GUARD < half {
        ONSET_GUARD
    } else {
        half
    }
}

/// Result of [`onset`].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Onset {
    /// Index of the first sample of the run beyond the threshold.
    pub index: usize,
    /// Sub-sample position of the threshold crossing, linearly interpolated
    /// between `index - 1` and `index`; in `(index - 1, index]`.
    pub position: f32,
    /// The threshold that was used, in counts.
    pub threshold: f32,
}

/// Onset of a knock on one channel: the first sample after the baseline that
/// begins [`TRIGGER_RUN`] consecutive samples whose deviation from the
/// baseline mean exceeds `max(k_sigma · σ, min_threshold)` on the same side.
///
/// The baseline is `samples[..baseline_len]` and the search starts at
/// `baseline_len`. For a window with `pre` pre-trigger entries pass
/// [`onset_baseline_len`]`(pre)`, not `pre`: the baseline then ends
/// [`ONSET_GUARD`] entries before the trigger, and the onset of the channel
/// that triggered is found where it is, before the trigger entry
/// ([`onset_time_us`] is then negative). With `baseline_len = pre` the knock's
/// first samples are in σ and no onset can lie before the trigger.
///
/// If the samples are already beyond the threshold at `baseline_len`, the
/// onset is reported there (`position = baseline_len`): the real one is
/// earlier, inside the baseline. A slow rise inside the baseline more often
/// raises σ instead and makes the onset late; see [`ONSET_GUARD`].
///
/// Compared with [`stats::onset_index`] this has a
/// floor on the threshold (a quiet 12-bit channel can have σ well below one
/// count, and k·σ alone would then fire on a single LSB of noise),
/// sub-sample interpolation, and two guards against one-sample spikes (see
/// [`TRIGGER_RUN`]):
///
/// - a single sample beyond the threshold is not an onset (a spike between
///   the trigger and a later channel's arrival would otherwise be taken for
///   that arrival);
/// - spikes in the baseline are left out of its mean and σ (see
///   [`SPIKE_COUNTS`]), so they do not raise the threshold.
///
/// Returns `None` if `baseline_len` is 0 or not smaller than the slice
/// length, or if no such run exists (a run cut short by the end of the slice
/// does not count).
pub fn onset(
    samples: &[i16],
    baseline_len: usize,
    k_sigma: f32,
    min_threshold: f32,
) -> Option<Onset> {
    if baseline_len == 0 || baseline_len >= samples.len() {
        return None;
    }
    let (mean, sigma) = baseline_stats(&samples[..baseline_len])?;
    let threshold = (k_sigma * sigma).max(min_threshold);
    let dev = |i: usize| libm::fabsf(f32::from(samples[i]) - mean);
    let index = first_run(
        samples,
        mean,
        threshold,
        usize::from(TRIGGER_RUN),
        baseline_len,
    )?;
    let (before, after) = (dev(index - 1), dev(index));
    // `after > threshold`; if the previous sample is below the threshold the
    // crossing lies between the two.
    let fraction = if before < threshold {
        (threshold - before) / (after - before)
    } else {
        1.0
    };
    Some(Onset {
        index,
        position: (index - 1) as f32 + fraction,
        threshold,
    })
}

/// Time of an onset relative to the trigger, in microseconds, corrected for
/// the scan skew.
///
/// `position` is a (fractional) sample index in a window whose entry
/// `trigger_index` holds the trigger, `period_us` the per-channel sample
/// period, and `skew_us` the delay between consecutive channels of one scan:
/// channel `ch` is sampled `ch · skew_us` after channel 0 of the same frame.
pub fn onset_time_us(
    position: f32,
    trigger_index: usize,
    period_us: f32,
    ch: usize,
    skew_us: f32,
) -> f32 {
    (position - trigger_index as f32) * period_us + ch as f32 * skew_us
}

/// Channels sorted by arrival time, earliest first.
///
/// Returns the order and the number of valid entries in it; channels without
/// an onset (`None` or NaN) are left out. Ties keep channel order.
pub fn arrival_order(times_us: &[Option<f32>; CHANNELS]) -> ([usize; CHANNELS], usize) {
    let mut order = [0; CHANNELS];
    let mut n = 0;
    for (ch, t) in times_us.iter().enumerate() {
        let Some(t) = t.filter(|t| !t.is_nan()) else {
            continue;
        };
        // Insertion sort: find the first later arrival and shift the rest.
        let at = order[..n]
            .iter()
            .position(|&o| times_us[o].is_some_and(|other| other > t))
            .unwrap_or(n);
        order.copy_within(at..n, at + 1);
        order[at] = ch;
        n += 1;
    }
    (order, n)
}

/// Extremes of one channel of a window, with the longest runs of consecutive
/// samples that stay close to each extreme. See [`extremes`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Extremes {
    /// Smallest sample.
    pub min: i16,
    /// Largest sample.
    pub max: i16,
    /// Longest run of consecutive samples within the tolerance of `min`.
    pub min_run: usize,
    /// Longest run of consecutive samples within the tolerance of `max`.
    pub max_run: usize,
}

impl Extremes {
    /// Largest absolute deviation from `baseline`, in counts.
    pub fn peak_dev(&self, baseline: f32) -> f32 {
        libm::fabsf(f32::from(self.max) - baseline).max(libm::fabsf(f32::from(self.min) - baseline))
    }

    /// True if the top of the waveform is flat: at least `min_run` consecutive
    /// samples near the maximum, and the maximum at least `min_dev` counts
    /// above `baseline` (so an idle channel is not reported).
    pub fn flat_top_high(&self, baseline: f32, min_dev: f32, min_run: usize) -> bool {
        self.max_run >= min_run && f32::from(self.max) - baseline >= min_dev
    }

    /// Same as [`Extremes::flat_top_high`] for the bottom of the waveform.
    pub fn flat_top_low(&self, baseline: f32, min_dev: f32, min_run: usize) -> bool {
        self.min_run >= min_run && baseline - f32::from(self.min) >= min_dev
    }

    /// True if any sample sits on an ADC rail (0 or [`ADC_MAX`]).
    pub fn at_rail(&self) -> bool {
        self.min <= 0 || self.max >= ADC_MAX as i16
    }
}

/// Min, max and flat-top run lengths of a sample window.
///
/// A clamped (or railed) knock shows up as several consecutive samples within
/// `tolerance` counts of the extreme instead of a single rounded peak.
/// `None` for an empty slice.
pub fn extremes(samples: &[i16], tolerance: i16) -> Option<Extremes> {
    let min = *samples.iter().min()?;
    let max = *samples.iter().max()?;
    let tolerance = i32::from(tolerance);
    let (mut min_run, mut max_run) = (0usize, 0usize);
    let (mut lo, mut hi) = (0usize, 0usize);
    for &s in samples {
        lo = if i32::from(s) - i32::from(min) <= tolerance {
            lo + 1
        } else {
            0
        };
        hi = if i32::from(max) - i32::from(s) <= tolerance {
            hi + 1
        } else {
            0
        };
        min_run = min_run.max(lo);
        max_run = max_run.max(hi);
    }
    Some(Extremes {
        min,
        max,
        min_run,
        max_run,
    })
}

/// Envelope of a signal: the largest absolute deviation from `baseline` in
/// each group of `bin` consecutive samples, written to `out` in counts.
///
/// Returns the number of envelope points written. A trailing partial group is
/// included. Returns 0 if `bin` is 0.
pub fn envelope(samples: &[i16], baseline: f32, bin: usize, out: &mut [f32]) -> usize {
    if bin == 0 {
        return 0;
    }
    let mut n = 0;
    for (dst, group) in out.iter_mut().zip(samples.chunks(bin)) {
        *dst = stats::peak_abs_dev(group, baseline).unwrap_or(0.0);
        n += 1;
    }
    n
}

/// Outcome of [`ring_down`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RingDown {
    /// Nothing exceeded the threshold from `start` on.
    Quiet,
    /// The signal fell below the threshold for good; `last_above` is the index
    /// of the last sample beyond it.
    Settled {
        /// Index of the last sample beyond the threshold.
        last_above: usize,
    },
    /// The signal was still (or again) beyond the threshold within the last
    /// `quiet_len` samples: the window is too short to tell.
    StillRinging {
        /// Index of the last sample beyond the threshold.
        last_above: usize,
    },
}

/// Find where a knock has rung down: the last sample of `samples[start..]`
/// that deviates from `baseline` by more than `threshold`.
///
/// The result is [`RingDown::Settled`] only if at least `quiet_len` samples
/// follow that one. With peak-hold decimated input (see [`Recorder`]) each
/// sample already is the envelope of its group, so no rectification or
/// smoothing is needed.
pub fn ring_down(
    samples: &[i16],
    baseline: f32,
    threshold: f32,
    start: usize,
    quiet_len: usize,
) -> RingDown {
    let above = |s: &i16| libm::fabsf(f32::from(*s) - baseline) > threshold;
    let Some(tail) = samples.get(start..) else {
        return RingDown::Quiet;
    };
    match tail.iter().rposition(above) {
        None => RingDown::Quiet,
        Some(i) => {
            let last_above = start + i;
            if samples.len() - 1 - last_above >= quiet_len {
                RingDown::Settled { last_above }
            } else {
                RingDown::StillRinging { last_above }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn close(a: f32, b: f32) -> bool {
        (a - b).abs() <= 1e-3 * b.abs().max(1.0)
    }

    /// Interleave four per-channel sequences of equal length.
    fn interleave(chs: [&[u16]; CHANNELS]) -> Vec<u16> {
        (0..chs[0].len()).flat_map(|i| chs.map(|c| c[i])).collect()
    }

    #[test]
    fn frames_and_channels_deinterleave_in_scan_order() {
        let buf = [10, 20, 30, 40, 11, 21, 31, 41, 12, 22, 32, 42, 99, 98];
        let f: Vec<Frame> = frames(&buf).collect();
        assert_eq!(f, [[10, 20, 30, 40], [11, 21, 31, 41], [12, 22, 32, 42]]);
        assert_eq!(channel(&buf, 0).collect::<Vec<_>>(), [10, 11, 12]);
        assert_eq!(channel(&buf, 3).collect::<Vec<_>>(), [40, 41, 42]);
        // The trailing partial frame (99, 98) is never used.
        assert_eq!(channel(&buf, 1).collect::<Vec<_>>(), [20, 21, 22]);
        assert_eq!(channel(&buf, 4).count(), 0);
    }

    #[test]
    fn deinterleave_is_bounded_by_both_lengths() {
        let buf = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12];
        let mut out = [0u16; 8];
        assert_eq!(deinterleave(&buf, 2, &mut out), 3);
        assert_eq!(&out[..3], &[3, 7, 11]);
        let mut short = [0u16; 2];
        assert_eq!(deinterleave(&buf, 1, &mut short), 2);
        assert_eq!(short, [2, 6]);
        assert_eq!(deinterleave(&buf, 7, &mut out), 0);
    }

    #[test]
    fn counts_to_millivolts() {
        assert_eq!(counts_to_mv(0, 3300), 0);
        assert_eq!(counts_to_mv(4095, 3300), 3300);
        assert_eq!(counts_to_mv(2048, 3300), 1650);
    }

    #[test]
    fn channel_stats_are_exact() {
        let mut s = ChannelStats::new();
        assert_eq!(s.mean(), None);
        assert_eq!(s.std_dev(), None);
        assert_eq!(s.min(), None);
        for v in [2047u16, 2049, 2047, 2049] {
            s.push(v);
        }
        assert_eq!(s.count(), 4);
        assert!(close(s.mean().unwrap(), 2048.0));
        assert!(close(s.std_dev().unwrap(), 1.0));
        assert_eq!((s.min(), s.max()), (Some(2047), Some(2049)));
    }

    #[test]
    fn channel_stats_keep_precision_over_a_long_run() {
        // 500 000 samples alternating 2047 / 2050: f32 accumulation would
        // drift, the integer sums do not.
        let mut s = ChannelStats::new();
        for i in 0..500_000u32 {
            s.push(if i % 2 == 0 { 2047 } else { 2050 });
        }
        assert!((s.mean().unwrap() - 2048.5).abs() < 1e-3);
        assert!((s.std_dev().unwrap() - 1.5).abs() < 1e-4);
    }

    #[test]
    fn idle_stats_split_channels() {
        let buf = interleave([&[100, 102], &[200, 200], &[300, 310], &[4095, 0]]);
        let mut s = IdleStats::new();
        s.push_interleaved(&buf);
        assert_eq!(s.frames(), 2);
        assert_eq!(s.means(), [101, 200, 305, 2048]);
        assert!(close(s.ch[2].std_dev().unwrap(), 5.0));
        assert_eq!(s.ch[3].max(), Some(4095));
        assert_eq!(IdleStats::new().means(), [MID_SCALE; CHANNELS]);
    }

    /// The channel a single-sample trigger reports for one frame.
    fn single(t: &mut Trigger, frame: Frame) -> Option<usize> {
        assert_eq!(t.run(), 1);
        t.push(frame).map(|f| {
            assert_eq!(f.lag, 0);
            f.channel
        })
    }

    #[test]
    fn trigger_uses_each_channels_own_baseline() {
        let mut t = Trigger::with_run(50, 1);
        t.set_baseline([2000, 2100, 2048, 1900]);
        assert_eq!(t.baseline(), [2000, 2100, 2048, 1900]);
        // Exactly at the threshold does not fire; one more does.
        assert_eq!(single(&mut t, [2050, 2100, 2048, 1900]), None);
        assert_eq!(single(&mut t, [2051, 2100, 2048, 1900]), Some(0));
        // Negative excursions count, and 2100 is idle for ch1 only.
        assert_eq!(single(&mut t, [2000, 2100, 2048, 1849]), Some(3));
        assert_eq!(single(&mut t, [2100, 2100, 2048, 1900]), Some(0));
        // The largest deviation wins.
        assert_eq!(single(&mut t, [2060, 2300, 2048, 1900]), Some(1));
        // A run of 0 is taken as 1; the default is TRIGGER_RUN.
        assert_eq!(Trigger::with_run(50, 0).run(), 1);
        assert_eq!(Trigger::new(50).run(), TRIGGER_RUN);
        assert_eq!(Trigger::new(50).threshold(), 50);
    }

    /// One channel's samples on ch1 of an otherwise idle stream at 1900.
    fn on_ch1(samples: &[u16]) -> Vec<u16> {
        samples
            .iter()
            .flat_map(|&s| [1900, s, 1900, 1900])
            .collect()
    }

    /// A trigger at 60 counts around 1900, as on the bench.
    fn bench_trigger() -> Trigger {
        let mut t = Trigger::new(60);
        t.set_baseline([1900; 4]);
        t
    }

    #[test]
    fn trigger_ignores_one_sample_spikes_of_both_polarities() {
        // ±64 counts, as recorded; also far larger ones, on every channel, and
        // two of opposite polarity side by side.
        let mut frames_in = vec![[1900u16; 4]; 64];
        frames_in[3] = [1964, 1900, 1900, 1900];
        frames_in[7] = [1900, 1836, 1900, 1900];
        frames_in[9] = [1900, 1964, 1900, 1836];
        frames_in[20] = [4095, 1900, 0, 1900];
        frames_in[30] = [1964, 1900, 1900, 1900];
        frames_in[31] = [1836, 1900, 1900, 1900];
        frames_in[32] = [1964, 1900, 1900, 1900];
        frames_in[63] = [1900, 1900, 1900, 1964];
        let mut t = bench_trigger();
        for f in &frames_in {
            assert_eq!(t.push(*f), None);
        }
        // The single-sample rule fires on the first of them.
        let mut old = Trigger::with_run(60, 1);
        old.set_baseline([1900; 4]);
        let flat: Vec<u16> = frames_in.iter().flatten().copied().collect();
        assert_eq!(old.find(&flat).map(|(i, f)| (i, f.channel)), Some((3, 0)));
    }

    #[test]
    fn trigger_ignores_two_sample_spikes() {
        let mut t = bench_trigger();
        let buf = on_ch1(&[
            1900, 1964, 1964, 1900, 1900, 1836, 1836, 1900, 1964, 1964, 1836, 1836, 1900,
        ]);
        assert_eq!(t.find(&buf), None);
        // With a run of 2 the same stream fires at its first pair.
        let mut two = Trigger::with_run(60, 2);
        two.set_baseline([1900; 4]);
        assert_eq!(two.find(&buf), Some((2, Fired { channel: 1, lag: 1 })));
    }

    #[test]
    fn trigger_fires_on_a_burst_and_points_at_its_first_sample() {
        // Quiet up to frame 9, beyond the threshold from frame 10 on.
        let mut samples = vec![1900u16; 10];
        samples.extend([1961, 1990, 2100, 2300, 2200]);
        let buf = on_ch1(&samples);
        let mut t = bench_trigger();
        let (at, fired) = t.find(&buf).unwrap();
        // Fired by the third sample of the run; the lag leads back to the first.
        assert_eq!((at, fired), (12, Fired { channel: 1, lag: 2 }));
        assert_eq!(at - fired.lag, 10);

        // Exactly at the threshold is not beyond it: the run starts later.
        let mut t = bench_trigger();
        let buf = on_ch1(&[1900, 1960, 1961, 1962, 1963, 1964]);
        assert_eq!(t.find(&buf).map(|(i, f)| i - f.lag), Some(2));

        // A negative burst counts the same way.
        let mut t = bench_trigger();
        let buf = on_ch1(&[1900, 1900, 1839, 1700, 1600, 1500]);
        assert_eq!(t.find(&buf).map(|(i, f)| i - f.lag), Some(2));

        // Three samples beyond the threshold but not on the same side are an
        // oscillation faster than the rule can see, not a run.
        let mut t = bench_trigger();
        assert_eq!(t.find(&on_ch1(&[1900, 1964, 1964, 1836, 1836, 1964])), None);
    }

    #[test]
    fn a_spike_before_the_onset_does_not_move_the_trigger() {
        let burst = [1970u16, 2000, 2050, 2100];
        for spike in [
            // Two samples before the burst, one of each polarity.
            [1964u16, 1900],
            [1836, 1900],
            // Right before the burst, on the other side of the baseline.
            [1900, 1836],
        ] {
            let mut samples = vec![1900u16; 8];
            samples.extend(spike);
            samples.extend(burst);
            let mut t = bench_trigger();
            let (at, fired) = t.find(&on_ch1(&samples)).unwrap();
            assert_eq!((at - fired.lag, fired.channel), (10, 1), "{spike:?}");
        }
    }

    #[test]
    fn a_run_split_across_two_buffers_still_fires() {
        // Two samples of the run end the first buffer, the third starts the
        // next one.
        let first = on_ch1(&[1900, 1900, 1900, 1970, 1980]);
        let second = on_ch1(&[1990, 2000, 1900]);
        let mut t = bench_trigger();
        assert_eq!(t.find(&first), None);
        // Fired by frame 0 of the second buffer; the run began 2 frames
        // earlier, in the first.
        assert_eq!(t.find(&second), Some((0, Fired { channel: 1, lag: 2 })));

        // After a gap in the stream the earlier samples must not count.
        let mut t = bench_trigger();
        assert_eq!(t.find(&first), None);
        t.reset();
        assert_eq!(t.find(&second), None);
        // A new baseline forgets them as well.
        let mut t = bench_trigger();
        assert_eq!(t.find(&first), None);
        t.set_baseline([1900; 4]);
        assert_eq!(t.find(&second), None);
    }

    #[test]
    fn trigger_reports_the_largest_channel_and_repeats_while_the_run_lasts() {
        let mut t = bench_trigger();
        let quiet = [1900u16; 4];
        assert_eq!(t.push(quiet), None);
        assert_eq!(t.push([1970, 1900, 1900, 1700]), None);
        assert_eq!(t.push([1970, 1900, 1900, 1700]), None);
        // Both runs complete in this frame; ch3 deviates more.
        assert_eq!(
            t.push([1970, 1900, 1900, 1700]),
            Some(Fired { channel: 3, lag: 2 })
        );
        // ch3 has ended; ch0's run goes on and reports again.
        assert_eq!(
            t.push([1970, 1900, 1900, 1900]),
            Some(Fired { channel: 0, lag: 2 })
        );
        assert_eq!(t.push(quiet), None);
    }

    #[test]
    fn trigger_finds_the_first_frame() {
        let mut t = Trigger::with_run(20, 1);
        t.set_baseline([2048; 4]);
        let buf = interleave([
            &[2048, 2050, 2048, 2048],
            &[2048, 2048, 2048, 2048],
            &[2048, 2048, 2000, 1000],
            &[2048, 2048, 2048, 2048],
        ]);
        assert_eq!(t.find(&buf), Some((2, Fired { channel: 2, lag: 0 })));
        assert_eq!(t.find(&buf[..8]), None);
    }

    #[test]
    fn tracking_leaves_out_samples_beyond_the_threshold() {
        // 16 frames at 2004 with one spike of 100 counts on ch0: the spike
        // would pull the mean by 6 counts, the baseline step by 1.5.
        let mut quiet = [2004u16; 64];
        quiet[20] = 2100;
        let mut t = Trigger::new(60);
        t.set_baseline([2000; 4]);
        t.track(&quiet);
        assert_eq!(t.baseline(), [2001; 4]);
        // A channel with nothing inside the threshold keeps its baseline.
        let mut t = Trigger::new(60);
        t.set_baseline([2000, 2000, 2000, 1000]);
        t.track(&quiet);
        assert_eq!(t.baseline(), [2001, 2001, 2001, 1000]);
    }

    /// The frames of a fixture file: comment lines, then `ch0,ch1,ch2,ch3`.
    fn fixture(text: &str) -> Vec<Frame> {
        text.lines()
            .filter(|l| !l.is_empty() && !l.starts_with('#'))
            .map(|l| {
                let mut v = l.split(',').map(|v| v.parse::<u16>().unwrap());
                core::array::from_fn(|_| v.next().unwrap())
            })
            .collect()
    }

    /// Rounded mean of the first 50 frames.
    fn fixture_baseline(frames_in: &[Frame]) -> Frame {
        let mut s = IdleStats::new();
        for f in &frames_in[..50] {
            s.push_frame(*f);
        }
        s.means()
    }

    /// Feed frames to a trigger; the first report as (first frame of the run,
    /// channel).
    fn first_trigger(t: &mut Trigger, frames_in: &[Frame]) -> Option<(usize, usize)> {
        frames_in
            .iter()
            .enumerate()
            .find_map(|(i, f)| t.push(*f).map(|fired| (i - fired.lag, fired.channel)))
    }

    #[test]
    fn recorded_spikes_do_not_fire_the_trigger() {
        // 3 ms of a window that the single-sample trigger captured although
        // nobody knocked.
        let rec = fixture(include_str!("../testdata/t09_spikes.csv"));
        assert_eq!(rec.len(), 300);
        let baseline = fixture_baseline(&rec);
        assert_eq!(baseline, [1909, 1908, 1894, 1894]);

        let mut old = Trigger::with_run(60, 1);
        old.set_baseline(baseline);
        assert_eq!(first_trigger(&mut old, &rec), Some((100, 0)));

        let mut new = Trigger::new(60);
        new.set_baseline(baseline);
        assert_eq!(first_trigger(&mut new, &rec), None);
        // Not even at a quarter of the threshold: every excursion is one
        // sample wide.
        let mut low = Trigger::new(15);
        low.set_baseline(baseline);
        assert_eq!(first_trigger(&mut low, &rec), None);

        let mut spikes = SpikeCounter::new(SPIKE_COUNTS);
        for f in &rec {
            spikes.push_frame(*f, baseline);
        }
        assert_eq!(spikes.ch.map(|c| c.isolated), [4, 4, 0, 1]);
        assert_eq!(spikes.ch.map(|c| c.largest), [61, 62, 0, 56]);
        assert_eq!(spikes.ch.map(|c| c.other), [0; 4]);
    }

    #[test]
    fn a_recorded_signal_fires_the_trigger_where_it_crosses() {
        // A weak, slow, real signal on ch3 (peak about 85 counts), with
        // one-sample spikes on ch0.
        let rec = fixture(include_str!("../testdata/t09_knock.csv"));
        assert_eq!(rec.len(), 204);
        let baseline = fixture_baseline(&rec);
        assert_eq!(baseline, [1907, 1909, 1891, 1889]);

        let mut new = Trigger::new(60);
        new.set_baseline(baseline);
        // The same frame the single-sample rule picks: the signal stays up.
        assert_eq!(first_trigger(&mut new, &rec), Some((100, 3)));
        let mut old = Trigger::with_run(60, 1);
        old.set_baseline(baseline);
        assert_eq!(first_trigger(&mut old, &rec), Some((100, 3)));

        // ch3 "responded" by the same rule; ch0 with its spikes did not.
        let ch = |c: usize| rec.iter().map(|f| f[c] as i16).collect::<Vec<_>>();
        let run = usize::from(TRIGGER_RUN);
        assert_eq!(first_run(&ch(3), 1889.0, 60.0, run, 0), Some(100));
        assert_eq!(first_run(&ch(0), 1907.0, 15.0, run, 0), None);
        assert_eq!(first_run(&ch(0), 1907.0, 15.0, 1, 0), Some(89));
    }

    /// Replay a whole t09/t10 recording (the CSV `host/bench/capture.py`
    /// saves) through the trigger, window by window, and print how many
    /// windows fire with the single-sample rule and with the present one.
    ///
    /// Not part of the normal run, because recordings are not in the
    /// repository:
    ///
    /// ```text
    /// PIEZO_REPLAY_CSV=<file> cargo test -p knock-drivers \
    ///     --target x86_64-unknown-linux-gnu replay_a_recording -- --ignored --nocapture
    /// ```
    ///
    /// Each window starts with a fresh trigger whose baseline is the rounded
    /// mean of the window's first 50 rows. Rows that do not parse are skipped;
    /// where rows are missing the runs are reset, so a run never spans a gap.
    #[test]
    #[ignore = "needs PIEZO_REPLAY_CSV=<recording>"]
    fn replay_a_recording() {
        let path = std::env::var("PIEZO_REPLAY_CSV").expect("set PIEZO_REPLAY_CSV");
        let text = String::from_utf8_lossy(&std::fs::read(path).unwrap()).into_owned();
        // knock -> (sample index, frame), in file order.
        let mut windows: std::collections::BTreeMap<u32, Vec<(u32, Frame)>> = Default::default();
        let mut skipped = 0;
        for line in text.lines() {
            let line = line.trim();
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            let fields: Vec<&str> = line.split(',').collect();
            let row = (fields.len() == 7)
                .then(|| {
                    let knock = fields[0].parse::<u32>().ok()?;
                    let sample = fields[1].parse::<u32>().ok()?;
                    let mut frame = [0u16; CHANNELS];
                    for (dst, src) in frame.iter_mut().zip(&fields[3..]) {
                        *dst = src.parse::<u16>().ok().filter(|v| *v <= ADC_MAX)?;
                    }
                    Some((knock, sample, frame))
                })
                .flatten();
            match row {
                Some((knock, sample, frame)) => {
                    windows.entry(knock).or_default().push((sample, frame))
                }
                None => skipped += 1,
            }
        }
        let (mut old_fired, mut new_fired) = (0, 0);
        for (knock, rows) in &mut windows {
            rows.sort_by_key(|r| r.0);
            let frames_in: Vec<Frame> = rows.iter().map(|r| r.1).collect();
            if frames_in.len() < 50 {
                println!("window {knock}: only {} rows, left out", frames_in.len());
                continue;
            }
            let baseline = fixture_baseline(&frames_in);
            let replay = |run: u8| {
                let mut t = Trigger::with_run(60, run);
                t.set_baseline(baseline);
                let mut previous = None;
                rows.iter().find_map(|&(sample, frame)| {
                    if previous.is_some_and(|p| p + 1 != sample) {
                        t.reset();
                    }
                    previous = Some(sample);
                    t.push(frame).map(|f| (sample - f.lag as u32, f.channel))
                })
            };
            let (old, new) = (replay(1), replay(TRIGGER_RUN));
            old_fired += usize::from(old.is_some());
            new_fired += usize::from(new.is_some());
            if let Some((sample, ch)) = new {
                println!(
                    "window {knock}: fires at row {sample} on ch{ch} ({} rows; single-sample rule: {old:?})",
                    rows.len()
                );
            }
        }
        println!(
            "{} windows, {skipped} unreadable rows skipped; fired with the single-sample rule: {old_fired}, with {TRIGGER_RUN} in a row: {new_fired}",
            windows.len()
        );
    }

    #[test]
    fn spike_counter_tells_spikes_from_wider_excursions() {
        let mut c = SpikeCounter::new(15);
        assert_eq!(c.limit(), 15);
        let reference = [1900; 4];
        // ch0: two one-sample spikes (+40, −64); ch1: a three-sample bump;
        // ch2: exactly at the limit (not beyond); ch3: a spike as the very
        // first sample and one as the very last (not judged yet).
        let ch0 = [1900u16, 1940, 1900, 1900, 1836, 1900, 1900, 1900];
        let ch1 = [1900u16, 1900, 1950, 1960, 1950, 1900, 1900, 1900];
        let ch2 = [1900u16, 1915, 1885, 1900, 1900, 1900, 1900, 1900];
        let ch3 = [1930u16, 1900, 1900, 1900, 1900, 1900, 1900, 1990];
        let buf = interleave([&ch0, &ch1, &ch2, &ch3]);
        // In two parts: the neighbours carry over.
        c.push_interleaved(&buf[..20], reference);
        c.push_interleaved(&buf[20..], reference);
        assert_eq!(c.ch.map(|s| s.isolated), [2, 0, 0, 1]);
        assert_eq!(c.ch.map(|s| s.largest), [64, 0, 0, 30]);
        assert_eq!(c.ch.map(|s| s.other), [0, 3, 0, 0]);
        // The next frame settles the last sample of ch3.
        c.push_frame([1900; 4], reference);
        assert_eq!(c.ch[3].isolated, 2);
        assert_eq!(c.ch[3].largest, 90);
    }

    #[test]
    fn trigger_baseline_tracks_slow_drift() {
        let mut t = Trigger::new(50);
        t.set_baseline([2048; 4]);
        let drifted = [2060u16, 2048, 2040, 2048].repeat(64);
        for _ in 0..40 {
            t.track(&drifted);
        }
        assert_eq!(t.baseline(), [2060, 2048, 2040, 2048]);
        // One step moves a quarter of the way.
        let mut t = Trigger::new(50);
        t.set_baseline([2000; 4]);
        t.track(&[2040u16; 16]);
        assert_eq!(t.baseline(), [2010; 4]);
        t.track(&[]);
        assert_eq!(t.baseline(), [2010; 4]);
    }

    /// Frame whose channel `ch` holds `1000 * (ch + 1) + i`.
    fn numbered(i: u16) -> Frame {
        [1000 + i, 2000 + i, 3000 + i, 4000 + i]
    }

    #[test]
    fn recorder_rejects_bad_geometry() {
        let mut small = [0u16; 39];
        assert!(Recorder::new(&mut small, 4, 6, 1).is_none());
        let mut ok = [0u16; 40];
        assert!(Recorder::new(&mut ok, 4, 0, 1).is_none());
        assert!(Recorder::new(&mut ok, 4, 6, 0).is_none());
        assert!(Recorder::new(&mut ok, 4, 6, 1).is_some());
    }

    #[test]
    fn recorder_keeps_pre_and_post_around_the_trigger() {
        let mut storage = [0u16; 64];
        let mut rec = Recorder::new(&mut storage, 3, 5, 1).unwrap();
        rec.arm([2048; 4]);
        assert!(rec.window().is_none());
        // Trigger at frame 10: the ring has wrapped by then.
        let mut done_at = None;
        for i in 0..40u16 {
            if rec.push(numbered(i), i == 10) && done_at.is_none() {
                done_at = Some(i);
            }
        }
        // 5 post entries: frames 10..=14.
        assert_eq!(done_at, Some(14));
        let w = rec.window().unwrap();
        assert_eq!((w.len(), w.pre()), (8, 3));
        let got: Vec<Frame> = w.frames().collect();
        let want: Vec<Frame> = (7..15).map(numbered).collect();
        assert_eq!(got, want);
        assert_eq!(w.frame(w.pre()), Some(numbered(10)));
        assert_eq!(w.frame(8), None);

        let mut ch2 = [0i16; 16];
        assert_eq!(w.copy_channel(2, &mut ch2), 8);
        assert_eq!(&ch2[..8], &[3007, 3008, 3009, 3010, 3011, 3012, 3013, 3014]);
        assert_eq!(w.copy_channel(4, &mut ch2), 0);
    }

    #[test]
    fn recorder_ignores_triggers_before_the_history_is_full() {
        let mut storage = [0u16; 64];
        let mut rec = Recorder::new(&mut storage, 4, 2, 1).unwrap();
        rec.arm([2048; 4]);
        // Hits at frames 1 and 2 come too early (fewer than 4 stored).
        for i in 0..4u16 {
            assert!(!rec.push(numbered(i), i == 1 || i == 2));
            assert!(!rec.triggered());
        }
        assert!(!rec.push(numbered(4), true));
        assert!(rec.triggered());
        assert!(rec.push(numbered(5), false));
        let got: Vec<Frame> = rec.window().unwrap().frames().collect();
        let want: Vec<Frame> = (0..6).map(numbered).collect();
        assert_eq!(got, want);
    }

    #[test]
    fn recorder_can_be_rearmed() {
        let mut storage = [0u16; 16];
        let mut rec = Recorder::new(&mut storage, 1, 2, 1).unwrap();
        rec.arm([2048; 4]);
        for i in 0..3u16 {
            rec.push(numbered(i), i == 1);
        }
        assert!(rec.is_done());
        // Frames after completion do not disturb the window.
        assert!(rec.push(numbered(99), true));
        assert_eq!(rec.window().unwrap().frame(1), Some(numbered(1)));

        rec.arm([2048; 4]);
        assert!(!rec.is_done() && !rec.triggered());
        for i in 20..26u16 {
            rec.push(numbered(i), i == 24);
        }
        let got: Vec<Frame> = rec.window().unwrap().frames().collect();
        assert_eq!(got, [numbered(23), numbered(24), numbered(25)]);
    }

    #[test]
    fn recorder_decimates_with_peak_hold() {
        let mut storage = [0u16; 32];
        let mut rec = Recorder::new(&mut storage, 1, 2, 4).unwrap();
        rec.arm([2000; 4]);
        // Twelve frames = three entries; the trigger falls in the second.
        let mut input = [[2000u16; 4]; 12];
        // ch0: 2400 then 2500 in frames 4 and 5, and a one-sample spike in 9.
        (input[4][0], input[5][0], input[9][0]) = (2400, 2500, 2900);
        // ch1: three frames low, deepest in the middle.
        (input[4][1], input[5][1], input[6][1]) = (1700, 1400, 1600);
        // ch2: nothing but a one-sample spike.
        input[2][2] = 3000;
        // ch3: a small excursion in frames 7 and 8, the last frame of the
        // second entry and the first of the third.
        (input[7][3], input[8][3]) = (1980, 1975);
        let mut done = false;
        for (i, frame) in input.iter().enumerate() {
            done = rec.push(*frame, i == 5);
        }
        assert!(done);
        let got: Vec<Frame> = rec.window().unwrap().frames().collect();
        assert_eq!(
            got,
            [
                // The spike on ch2 is gone.
                [2000, 2000, 2000, 2000],
                // Largest deviation from 2000 per channel after the 3-point
                // median: of 2400, 2500 the median keeps 2400 (2500 has no
                // equal or larger neighbour), of 1700, 1400, 1600 it keeps
                // 1600 and 1700 and the hold takes 1600.
                [2400, 1600, 2000, 2000],
                // The median comes one frame late, so ch3's two frames both
                // land in the third entry; the spike on ch0 is gone.
                [2000, 2000, 2000, 1980],
            ]
        );
    }

    #[test]
    fn recorder_without_decimation_keeps_spikes() {
        let mut storage = [0u16; 16];
        let mut rec = Recorder::new(&mut storage, 1, 2, 1).unwrap();
        rec.arm([2000; 4]);
        rec.push([2000; 4], false);
        rec.push([2064, 2000, 2000, 2000], true);
        assert!(rec.push([2000; 4], false));
        assert_eq!(
            rec.window().unwrap().frame(1),
            Some([2064, 2000, 2000, 2000])
        );
    }

    #[test]
    fn recorder_puts_the_trigger_entry_at_the_start_of_the_run() {
        // The trigger reports at frame 12 for a run that began at frame 10.
        let mut storage = [0u16; 64];
        let mut rec = Recorder::new(&mut storage, 3, 5, 1).unwrap();
        rec.arm([2048; 4]);
        let mut done_at = None;
        for i in 0..40u16 {
            if rec.push_lagged(numbered(i), (i == 12).then_some(2)) && done_at.is_none() {
                done_at = Some(i);
            }
        }
        // The same window as a trigger at frame 10 without lag.
        assert_eq!(done_at, Some(14));
        let w = rec.window().unwrap();
        assert_eq!(w.frame(w.pre()), Some(numbered(10)));
        let got: Vec<Frame> = w.frames().collect();
        let want: Vec<Frame> = (7..15).map(numbered).collect();
        assert_eq!(got, want);
    }

    #[test]
    fn recorder_needs_history_before_the_start_of_the_run() {
        let mut storage = [0u16; 64];
        let mut rec = Recorder::new(&mut storage, 4, 3, 1).unwrap();
        rec.arm([2048; 4]);
        // Reported at frame 5 for a run from frame 3: only 3 entries precede
        // it, so it is refused. The run goes on and is reported again at
        // frame 6 (same lag): now 4 entries precede frame 4.
        for i in 0..5u16 {
            assert!(!rec.push_lagged(numbered(i), None));
        }
        assert!(!rec.push_lagged(numbered(5), Some(2)));
        assert!(!rec.triggered());
        assert!(rec.push_lagged(numbered(6), Some(2)));
        let w = rec.window().unwrap();
        assert_eq!(w.frame(w.pre()), Some(numbered(4)));
        assert_eq!(w.frame(0), Some(numbered(0)));
    }

    /// Record frames that carry their own index (`2000 + i`) with 4 frames
    /// per entry, 1 entry before the trigger and 2 from it on. Returns the
    /// index of the first frame of the trigger entry and the frame at which
    /// the window was complete.
    fn decimated_trigger_entry(fire_at: u16, lag: usize) -> (u16, u16) {
        let mut storage = [0u16; 64];
        let mut rec = Recorder::new(&mut storage, 1, 2, 4).unwrap();
        rec.arm([0; 4]);
        let mut done_at = 0;
        for i in 0..40u16 {
            if rec.push_lagged([2000 + i; 4], (i == fire_at).then_some(lag)) {
                done_at = i;
                break;
            }
        }
        let w = rec.window().unwrap();
        // With a baseline of 0 the hold keeps the largest value of an entry.
        // On rising input the median is the frame before, so that value is
        // the entry's third frame.
        let held = w.frame(w.pre()).unwrap()[0] - 2000;
        (held - 2, done_at)
    }

    #[test]
    fn recorder_applies_the_lag_across_decimated_entries() {
        // Entries cover frames 0..=3, 4..=7, 8..=11, 12..=15.
        // No lag, trigger frame 9: entry 8..=11, done after entry 12..=15.
        assert_eq!(decimated_trigger_entry(9, 0), (8, 15));
        // Run began at frame 8, reported at 10: the same entry.
        assert_eq!(decimated_trigger_entry(10, 2), (8, 15));
        // Run began at frame 7, reported at 9: the entry before.
        assert_eq!(decimated_trigger_entry(9, 2), (4, 11));
        // Run began at frame 6, reported at 8: the entry before, too.
        assert_eq!(decimated_trigger_entry(8, 2), (4, 11));
    }

    #[test]
    fn onset_interpolates_the_crossing() {
        // Baseline 2048 ± 1 (σ = 1); threshold = 8σ = 8.
        let mut s = vec![2047i16, 2049, 2047, 2049, 2047, 2049, 2047, 2049];
        s.extend([2048, 2052, 2064, 2200, 2300]);
        let o = onset(&s, 8, 8.0, 2.0).unwrap();
        assert_eq!(o.index, 10);
        assert!(close(o.threshold, 8.0));
        // Deviations 4 → 16 cross 8 a third of the way from sample 9 to 10.
        assert!(close(o.position, 9.0 + 4.0 / 12.0));
        // Same index as the plain helper when the floor is not binding.
        assert_eq!(stats::onset_index(&s, 8, 8.0), Some(10));
    }

    #[test]
    fn onset_floor_stops_single_lsb_noise() {
        // Flat baseline (σ = 0): without the floor the 1-count blip would fire.
        let s = [
            2048i16, 2048, 2048, 2048, 2049, 2048, 2047, 2060, 2100, 2150,
        ];
        assert_eq!(stats::onset_index(&s, 4, 8.0), Some(4));
        let o = onset(&s, 4, 8.0, 5.0).unwrap();
        assert_eq!(o.index, 7);
        assert!(close(o.threshold, 5.0));
        // Deviations 1 → 12 cross 5 at 4/11 of the step.
        assert!(close(o.position, 6.0 + 4.0 / 11.0));
    }

    #[test]
    fn onset_handles_negative_steps_and_edges() {
        let s = [2048i16, 2048, 2048, 1900, 1800, 1700];
        let o = onset(&s, 3, 8.0, 4.0).unwrap();
        assert_eq!(o.index, 3);
        assert!(o.position > 2.0 && o.position <= 3.0);
        assert_eq!(onset(&s, 0, 8.0, 4.0), None);
        assert_eq!(onset(&s, 6, 8.0, 4.0), None);
        assert_eq!(onset(&[2048i16; 16], 4, 8.0, 4.0), None);
        // A run cut short by the end of the window is not an onset.
        assert_eq!(onset(&s[..5], 3, 8.0, 4.0), None);
    }

    #[test]
    fn first_run_wants_consecutive_samples_on_one_side() {
        let s = [
            2000i16, 2064, 2000, 1936, 2064, 2000, 2030, 2040, 2050, 2000,
        ];
        // Single samples beyond 20 at 1, 3, 4 (3 and 4 on opposite sides); the
        // first three in a row start at 6.
        assert_eq!(first_run(&s, 2000.0, 20.0, 3, 0), Some(6));
        assert_eq!(first_run(&s, 2000.0, 20.0, 1, 0), Some(1));
        assert_eq!(first_run(&s, 2000.0, 20.0, 0, 2), Some(3));
        assert_eq!(first_run(&s, 2000.0, 20.0, 2, 0), Some(6));
        assert_eq!(first_run(&s, 2000.0, 20.0, 4, 0), None);
        // A search that starts inside a run sees only the rest of it.
        assert_eq!(first_run(&s, 2000.0, 20.0, 2, 7), Some(7));
        assert_eq!(first_run(&s, 2000.0, 20.0, 3, 7), None);
        assert_eq!(first_run(&s, 2000.0, 20.0, 3, 99), None);
        assert_eq!(first_run(&[], 2000.0, 20.0, 3, 0), None);
    }

    #[test]
    fn onset_skips_a_spike_before_the_arrival() {
        // Baseline 1900 ± 1, then quiet with a 40-count spike at index 12,
        // then the real arrival from index 16 on.
        let mut s = vec![1899i16, 1901, 1899, 1901, 1899, 1901, 1899, 1901];
        s.extend([1900, 1900, 1900, 1900, 1940, 1900, 1900, 1902]);
        s.extend([1912, 1930, 1960, 2000]);
        let o = onset(&s, 8, 8.0, 6.0).unwrap();
        assert_eq!(o.index, 16);
        assert!(close(o.threshold, 8.0));
        // Deviations 2 → 12 cross 8 at 6/10 of the step.
        assert!(close(o.position, 15.6));
        // A spike of the other polarity right before the arrival: the onset
        // is the arrival's first sample, without interpolation into the spike.
        s[15] = 1860;
        let o = onset(&s, 8, 8.0, 6.0).unwrap();
        assert_eq!((o.index, o.position), (16, 16.0));
    }

    #[test]
    fn onset_threshold_ignores_spikes_in_the_baseline() {
        // 100 samples of 1900 ± 1 with one spike of +64: σ over all of them
        // would be 6.5 counts and 8 σ = 52; without the spike σ = 1.
        let mut s: Vec<i16> = (0..100).map(|i| 1899 + 2 * (i % 2)).collect();
        s[40] = 1964;
        s.extend([1900, 1905, 1915, 1930, 1950, 1980, 2100, 2200, 2300]);
        assert!(stats::std_dev(&s[..100]).unwrap() > 6.0);
        let o = onset(&s, 100, 8.0, 6.0).unwrap();
        assert!((o.threshold - 8.0).abs() < 0.05);
        assert_eq!(o.index, 102);
        // Two samples wide is not a spike: it stays in the statistics.
        s[41] = 1964;
        let o = onset(&s, 100, 8.0, 6.0).unwrap();
        assert!(o.threshold > 60.0);
        // A spike at either end of the baseline is left out too.
        let mut s: Vec<i16> = (0..100).map(|i| 1899 + 2 * (i % 2)).collect();
        (s[0], s[99]) = (1840, 1960);
        s.extend([1900, 1905, 1915, 1930, 1950, 1980]);
        let o = onset(&s, 100, 8.0, 6.0).unwrap();
        assert!((o.threshold - 8.0).abs() < 0.05);
    }

    #[test]
    fn onset_baseline_leaves_out_the_guard() {
        assert_eq!(ONSET_GUARD, 50);
        assert_eq!(onset_baseline_len(100), 50);
        assert_eq!(onset_baseline_len(200), 150);
        // A short pre-trigger part keeps at least half of itself.
        assert_eq!(onset_baseline_len(30), 15);
        assert_eq!(onset_baseline_len(31), 16);
        assert_eq!(onset_baseline_len(1), 1);
        assert_eq!(onset_baseline_len(0), 0);
    }

    /// A window of 100 pre-trigger entries of 1900 ± 1 whose signal starts
    /// `early` entries before the trigger with `first` counts and grows by
    /// `slope` counts per entry.
    fn rising_window(early: usize, first: i16, slope: i16) -> Vec<i16> {
        let start = 100 - early;
        (0..160)
            .map(|i| {
                if i < start {
                    1899 + 2 * (i % 2) as i16
                } else {
                    1900 + first + slope * (i - start) as i16
                }
            })
            .collect()
    }

    #[test]
    fn an_onset_before_the_trigger_is_found_at_its_place() {
        // 12 counts at entry 80, 3 more per entry: 72 counts at entry 100,
        // where a 60-count trigger with its baseline at 1900 fires.
        let s = rising_window(20, 12, 3);
        assert_eq!(first_run(&s, 1900.0, 60.0, 3, 0), Some(97));
        let o = onset(&s, onset_baseline_len(100), 8.0, 6.0).unwrap();
        assert_eq!(o.index, 80);
        assert!(close(o.threshold, 8.0));
        // Deviations 1 → 12 cross 8 at 7/11 of the step from 79 to 80.
        assert!(close(o.position, 79.0 + 7.0 / 11.0));
        let t = onset_time_us(o.position, 100, 10.0, 0, 2.5);
        assert!((t - (-203.64)).abs() < 0.01);

        // The flaw this replaces: with the whole pre-trigger part as the
        // baseline the knock's own samples raise σ (here to 18 counts) and
        // the onset cannot lie before the trigger entry.
        let old = onset(&s, 100, 8.0, 6.0).unwrap();
        assert!(old.threshold > 100.0);
        assert!(old.index >= 100 && old.position > 99.0);
    }

    #[test]
    fn knock_samples_inside_the_guard_do_not_raise_sigma() {
        // The knock begins anywhere inside the guard: the threshold stays at
        // 8 σ of the quiet part, and the onset is at the knock's first entry.
        for early in [1, 5, 20, 49, 50] {
            let s = rising_window(early, 12, 3);
            let o = onset(&s, onset_baseline_len(100), 8.0, 6.0).unwrap();
            assert!(close(o.threshold, 8.0), "{early}");
            assert_eq!(o.index, 100 - early, "{early}");
        }
        // One entry earlier than the guard and it is part of the baseline;
        // it is alone there, so it is still left out as a spike.
        let s = rising_window(51, 20, 3);
        let o = onset(&s, onset_baseline_len(100), 8.0, 6.0).unwrap();
        assert!(close(o.threshold, 8.0));
        assert_eq!((o.index, o.position), (50, 50.0));
        // A rise longer than the guard is in the baseline and raises σ: the
        // onset is late. Not covered; see `ONSET_GUARD`.
        let s = rising_window(70, 12, 1);
        let o = onset(&s, onset_baseline_len(100), 8.0, 6.0).unwrap();
        assert!(o.threshold > 40.0 && o.index > 50);
    }

    #[test]
    fn a_recorded_slow_signal_is_beyond_the_guard() {
        // The limit written down at `ONSET_GUARD`: ch3 of this recording moves
        // during the whole pre-trigger part, so even the first 50 rows are
        // not a baseline, and the onset comes out after the trigger.
        let rec = fixture(include_str!("../testdata/t09_knock.csv"));
        let s: Vec<i16> = rec.iter().map(|f| f[3] as i16).collect();
        let o = onset(&s, onset_baseline_len(100), 8.0, 6.0).unwrap();
        assert!(o.threshold > 60.0);
        assert!((onset_time_us(o.position, 100, 10.0, 0, 2.5) - 59.4).abs() < 0.1);
    }

    #[test]
    fn a_spike_inside_the_guard_is_not_an_onset() {
        // Quiet until the arrival at entry 120; one-sample spikes at 60 and
        // 90 (inside the guard), two samples wide at 95..=96.
        let mut s: Vec<i16> = (0..160).map(|i| 1899 + 2 * (i % 2)).collect();
        for v in &mut s[120..] {
            *v = 2000;
        }
        (s[60], s[90], s[95], s[96]) = (1960, 1850, 1950, 1950);
        let o = onset(&s, onset_baseline_len(100), 8.0, 6.0).unwrap();
        assert_eq!(o.index, 120);
        assert!(close(o.threshold, 8.0));
        // Three in a row inside the guard are an onset: that is the rule.
        s[97] = 1950;
        let o = onset(&s, onset_baseline_len(100), 8.0, 6.0).unwrap();
        assert_eq!(o.index, 95);
    }

    #[test]
    fn a_channel_that_never_rises_has_no_onset() {
        let mut s: Vec<i16> = (0..1100).map(|i| 1899 + 2 * (i % 2)).collect();
        assert_eq!(onset(&s, onset_baseline_len(100), 8.0, 6.0), None);
        // Spikes in the baseline, in the guard and after the trigger.
        (s[20], s[70], s[99], s[100], s[500]) = (1964, 1840, 1960, 1840, 1962);
        assert_eq!(onset(&s, onset_baseline_len(100), 8.0, 6.0), None);
    }

    #[test]
    fn onset_window_matches_the_host() {
        // The same file and the same expected times as
        // `test_onset_window_matches_the_firmware` in host/tests/test_capture.py.
        let rec = fixture(include_str!("../testdata/onset_window.csv"));
        assert_eq!(rec.len(), 160);
        const PRE: usize = 100;
        let mut t = Trigger::new(60);
        t.set_baseline([1900, 1909, 1893, 1891]);
        assert_eq!(first_trigger(&mut t, &rec), Some((PRE, 0)));

        let times: Vec<Option<f32>> = (0..CHANNELS)
            .map(|c| {
                let s: Vec<i16> = rec.iter().map(|f| f[c] as i16).collect();
                onset(&s, onset_baseline_len(PRE), 8.0, 6.0)
                    .map(|o| onset_time_us(o.position, PRE, 10.0, c, 2.5))
            })
            .collect();
        // ch0: deviations 1 → 13 cross 8 at 7/12 of the step from 79 to 80.
        // ch1: mean 1909.02, σ 1.00 without the spike at row 20; deviations
        //      0.98 → 19.98 cross 8.00 at 0.369 of the step from 129 to 130;
        //      + 2.5 µs scan skew.
        // ch2: σ = 0, floor 6 counts; deviations 0 → 12 cross it half-way
        //      from 114 to 115; + 5 µs.
        let expected = [-204.17, 296.19, 150.0];
        for (c, want) in expected.iter().enumerate() {
            let got = times[c].unwrap();
            assert!((got - want).abs() < 0.02, "ch{c}: {got}");
        }
        assert_eq!(times[3], None);
        assert_eq!(
            arrival_order(&[times[0], times[1], times[2], times[3]]).0[..3],
            [0, 2, 1]
        );
    }

    #[test]
    fn onset_time_applies_the_scan_skew() {
        // 100 kS/s per channel (10 µs), 2.5 µs between channels.
        assert!(close(onset_time_us(100.0, 100, 10.0, 0, 2.5), 0.0));
        assert!(close(onset_time_us(100.0, 100, 10.0, 3, 2.5), 7.5));
        assert!(close(onset_time_us(112.5, 100, 10.0, 1, 2.5), 127.5));
        assert!(close(onset_time_us(95.0, 100, 10.0, 2, 2.5), -45.0));
        // The same physical instant seen on ch0 and ch2: ch2 crosses half a
        // sample "earlier" in index terms because it is sampled 5 µs later.
        let t0 = onset_time_us(110.5, 100, 10.0, 0, 2.5);
        let t2 = onset_time_us(110.0, 100, 10.0, 2, 2.5);
        assert!(close(t0, t2));
    }

    #[test]
    fn arrival_order_sorts_and_skips_missing() {
        let (order, n) = arrival_order(&[Some(30.0), Some(-5.0), None, Some(12.5)]);
        assert_eq!((&order[..n], n), (&[1usize, 3, 0][..], 3));
        let (order, n) = arrival_order(&[Some(1.0), Some(1.0), Some(0.5), Some(f32::NAN)]);
        assert_eq!(&order[..n], &[2, 0, 1]);
        let (_, n) = arrival_order(&[None; 4]);
        assert_eq!(n, 0);
    }

    #[test]
    fn extremes_detect_a_flat_top() {
        // A clipped positive half wave: five samples within 3 counts of 3990.
        let s = [
            2048i16, 2600, 3400, 3988, 3990, 3989, 3990, 3988, 3300, 2500, 1700, 1500, 1900,
        ];
        let e = extremes(&s, 3).unwrap();
        assert_eq!((e.min, e.max), (1500, 3990));
        assert_eq!((e.min_run, e.max_run), (1, 5));
        assert!(close(e.peak_dev(2048.0), 1942.0));
        assert!(e.flat_top_high(2048.0, 200.0, 4));
        assert!(!e.flat_top_high(2048.0, 200.0, 6));
        assert!(!e.flat_top_low(2048.0, 200.0, 4));
        assert!(!e.at_rail());
    }

    #[test]
    fn extremes_do_not_flag_an_idle_channel() {
        // Every sample is "near the extreme" on an idle channel; the minimum
        // deviation keeps that from counting as a clamp.
        let s = [2048i16, 2049, 2047, 2048, 2049, 2048];
        let e = extremes(&s, 3).unwrap();
        assert_eq!((e.min_run, e.max_run), (6, 6));
        assert!(!e.flat_top_high(2048.0, 200.0, 4));
        assert!(!e.flat_top_low(2048.0, 200.0, 4));
        assert_eq!(extremes(&[], 3), None);
    }

    #[test]
    fn extremes_report_the_rails() {
        let low = extremes(&[2048i16, 900, 0, 0, 0, 0, 700], 3).unwrap();
        assert!(low.at_rail());
        assert!(low.flat_top_low(2048.0, 200.0, 4));
        let high = extremes(&[2048i16, 4095, 2048], 3).unwrap();
        assert!(high.at_rail());
        assert!(!high.flat_top_high(2048.0, 200.0, 4));
    }

    #[test]
    fn envelope_takes_the_peak_of_each_group() {
        let s = [2048i16, 2058, 2040, 2048, 2148, 1900, 2048, 2049, 2050];
        let mut out = [0f32; 8];
        let n = envelope(&s, 2048.0, 4, &mut out);
        assert_eq!(n, 3);
        assert!(close(out[0], 10.0) && close(out[1], 148.0) && close(out[2], 2.0));
        assert_eq!(envelope(&s, 2048.0, 0, &mut out), 0);
        let mut one = [0f32; 1];
        assert_eq!(envelope(&s, 2048.0, 4, &mut one), 1);
    }

    #[test]
    fn ring_down_finds_the_last_excursion() {
        // Decaying alternation around 2048, threshold 20 counts.
        let s = [
            2048i16, 2048, 2500, 1700, 2300, 1900, 2100, 2020, 2060, 2040, 2050, 2047, 2049, 2048,
        ];
        assert_eq!(
            ring_down(&s, 2048.0, 20.0, 2, 4),
            RingDown::Settled { last_above: 7 }
        );
        // Not enough quiet samples after it to be sure.
        assert_eq!(
            ring_down(&s, 2048.0, 20.0, 2, 7),
            RingDown::StillRinging { last_above: 7 }
        );
        assert_eq!(
            ring_down(&s[..6], 2048.0, 20.0, 2, 1),
            RingDown::StillRinging { last_above: 5 }
        );
    }

    #[test]
    fn ring_down_quiet_cases() {
        let s = [2048i16, 2600, 2048, 2049, 2047];
        // The excursion lies before `start`.
        assert_eq!(ring_down(&s, 2048.0, 20.0, 2, 1), RingDown::Quiet);
        assert_eq!(ring_down(&s, 2048.0, 20.0, 9, 1), RingDown::Quiet);
        assert_eq!(ring_down(&[], 2048.0, 20.0, 0, 1), RingDown::Quiet);
    }

    /// Small deterministic generator for the equivalence tests below.
    struct Lcg(u64);

    impl Lcg {
        fn next(&mut self) -> u32 {
            self.0 = self
                .0
                .wrapping_mul(6_364_136_223_846_793_005)
                .wrapping_add(1_442_695_040_888_963_407);
            (self.0 >> 33) as u32
        }

        /// A value in `0..n`.
        fn below(&mut self, n: u32) -> u32 {
            self.next() % n
        }
    }

    /// Frames of noise around 1900 counts with one-sample spikes, pairs of
    /// them, and now and then a longer excursion, on either side.
    fn noisy_stream(rng: &mut Lcg, frames: usize) -> Vec<u16> {
        let mut out = Vec::with_capacity(frames * CHANNELS);
        let mut burst = [0u32; CHANNELS];
        let mut side = [1i32; CHANNELS];
        for _ in 0..frames {
            for ch in 0..CHANNELS {
                if burst[ch] == 0 && rng.below(40) == 0 {
                    burst[ch] = match rng.below(12) {
                        0 => 3 + rng.below(4),
                        1 | 2 => 2,
                        _ => 1,
                    };
                    side[ch] = if rng.below(2) == 0 { 1 } else { -1 };
                }
                let noise = rng.below(7) as i32 - 3;
                let mut value = 1900 + 4 * ch as i32 + noise;
                if burst[ch] > 0 {
                    burst[ch] -= 1;
                    // Around the threshold of 60, so some samples of a
                    // burst fall just inside it.
                    value += side[ch] * (55 + rng.below(12) as i32);
                }
                out.push(value as u16);
            }
        }
        out
    }

    #[test]
    fn scan_is_find_then_track() {
        let mut rng = Lcg(7);
        let mut fired_buffers = 0;
        let mut quiet_buffers = 0;
        for round in 0..400 {
            let mut reference = Trigger::new(60);
            let mut fast = Trigger::new(60);
            // A baseline with a fraction, so the band limits are not whole
            // counts after the first quiet buffer.
            reference.set_baseline([1900, 1904, 1908, 1912]);
            fast.set_baseline([1900, 1904, 1908, 1912]);
            for _ in 0..6 {
                let len = 1 + rng.below(if round % 2 == 0 { 30 } else { 300 }) as usize;
                let buf = noisy_stream(&mut rng, len);
                let expected = reference.find(&buf);
                if expected.is_none() {
                    reference.track(&buf);
                    quiet_buffers += 1;
                } else {
                    fired_buffers += 1;
                }
                assert_eq!(fast.scan(&buf), expected);
                assert_eq!(fast, reference, "state differs after a buffer");
            }
        }
        // Both outcomes were exercised.
        assert!(fired_buffers > 50, "{fired_buffers}");
        assert!(quiet_buffers > 50, "{quiet_buffers}");
    }

    #[test]
    fn scan_handles_edge_buffers() {
        let mut reference = Trigger::new(0);
        let mut fast = Trigger::new(0);
        // Threshold 0 and a fractional baseline: no sample is "within".
        for t in [&mut reference, &mut fast] {
            t.set_baseline([2048; CHANNELS]);
            t.track(&[2049, 2049, 2049, 2049]);
            t.reset();
        }
        let buf = interleave([&[2048, 2048, 2048], &[2048; 3], &[2048; 3], &[2048; 3]]);
        let expected = reference.find(&buf);
        assert_eq!(fast.scan(&buf), expected);
        assert_eq!(fast, reference);

        // Empty buffers and a partial frame change nothing.
        let mut t = Trigger::new(60);
        let before = t;
        assert_eq!(t.scan(&[]), None);
        assert_eq!(t.scan(&[4000, 4000, 4000]), None);
        assert_eq!(t, before);

        // A run that began in the previous buffer fires in this one.
        let mut t = Trigger::new(60);
        t.set_baseline([1900; CHANNELS]);
        let rise = interleave([&[1900, 2000, 2000], &[1900; 3], &[1900; 3], &[1900; 3]]);
        assert_eq!(t.scan(&rise), None);
        assert!(!t.at_rest());
        let more = interleave([&[2000, 2000], &[1900; 2], &[1900; 2], &[1900; 2]]);
        assert_eq!(t.scan(&more), Some((0, Fired { channel: 0, lag: 2 })));
    }

    #[test]
    fn at_rest_follows_the_runs() {
        let mut t = Trigger::new(60);
        t.set_baseline([1900; CHANNELS]);
        assert!(t.at_rest());
        assert_eq!(t.push([1900, 1900, 1800, 1900]), None);
        assert!(!t.at_rest());
        assert_eq!(t.push([1900; CHANNELS]), None);
        assert!(t.at_rest());
        t.push([2000, 1900, 1900, 1900]);
        t.reset();
        assert!(t.at_rest());
    }

    #[test]
    fn extend_waiting_is_push_per_frame() {
        let mut rng = Lcg(99);
        for round in 0..200 {
            let pre = rng.below(12) as usize;
            let post = 1 + rng.below(12) as usize;
            let decim = if round % 5 == 4 { 3 } else { 1 };
            let mut storage_a = vec![0u16; (pre + post) * CHANNELS];
            let mut storage_b = vec![0u16; (pre + post) * CHANNELS];
            let mut a = Recorder::new(&mut storage_a, pre, post, decim).unwrap();
            let mut b = Recorder::new(&mut storage_b, pre, post, decim).unwrap();
            a.arm([1900; CHANNELS]);
            b.arm([1900; CHANNELS]);
            // Quiet buffers of every length, shorter and longer than the ring.
            for _ in 0..4 {
                let len = rng.below(3 * (pre + post) as u32 + 2) as usize;
                let buf = noisy_stream(&mut rng, len);
                for frame in frames(&buf) {
                    a.push_lagged(frame, None);
                }
                assert!(!b.extend_waiting(&buf));
            }
            // The trigger, with a lag, then the post part in one buffer.
            let lag = rng.below(3) as usize;
            let trigger_frame = [2000, 1900, 1900, 1900];
            let accepted = a.push_lagged(trigger_frame, Some(lag)) || a.triggered();
            b.push_lagged(trigger_frame, Some(lag));
            assert_eq!(b.triggered(), a.triggered());
            let tail = noisy_stream(&mut rng, (post + 2) * decim);
            for frame in frames(&tail) {
                a.push_lagged(frame, None);
            }
            b.extend_waiting(&tail);
            assert_eq!(a.is_done(), b.is_done());
            if accepted {
                let wa: Vec<Frame> = a.window().unwrap().frames().collect();
                let wb: Vec<Frame> = b.window().unwrap().frames().collect();
                assert_eq!(wa, wb, "pre {pre} post {post} decim {decim} lag {lag}");
            }
        }
    }

    #[test]
    fn extend_waiting_keeps_the_newest_frames() {
        let mut storage = [0u16; 4 * CHANNELS];
        let mut r = Recorder::new(&mut storage, 3, 1, 1).unwrap();
        r.arm([0; CHANNELS]);
        let buf: Vec<u16> = (0..10u16).flat_map(|i| [i, i, i, i]).collect();
        assert!(!r.extend_waiting(&buf));
        assert!(!r.extend_waiting(&[]));
        assert!(r.push_lagged([10; CHANNELS], Some(0)));
        let w: Vec<Frame> = r.window().unwrap().frames().collect();
        assert_eq!(w, [[7; 4], [8; 4], [9; 4], [10; 4]]);
    }
}
