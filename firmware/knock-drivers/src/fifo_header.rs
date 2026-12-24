//! Parser for accelerometer FIFO data in header mode, made for a FIFO that
//! has overflowed.
//!
//! In header mode (`fifo_header_en` = 1) with only the accelerometer stored,
//! the BMI160 FIFO is a sequence of frames that each begin with a header
//! byte (datasheet §2.5.1.3 to §2.5.1.5):
//!
//! | Header | Frame | Bytes after the header |
//! |---|---|---|
//! | `0x84` | regular frame, accelerometer data | 6: X, Y, Z as little-endian `i16` |
//! | `0x40` | skip frame: the FIFO overflowed | 1: frames lost since the last readout (255 = that many or more) |
//! | `0x44` | sensortime frame (only on an over-read, if enabled) | 3 |
//! | `0x48` | input-config frame: a sensor setting changed | 1 |
//! | `0x80` | no frame: more was read than the FIFO held | undefined |
//!
//! The low two bits of a regular header are the interrupt tags, which this
//! project does not enable; they are ignored.
//!
//! # Why header mode
//!
//! `knock_collect` leaves the sensors alone while it waits for a knock, so
//! their FIFOs overflow and the newest frames must be recovered from a FIFO
//! that has been overwriting its oldest data. The datasheet (§2.5.2.1) says
//! that it does overwrite the oldest data, and that a skip frame is put in
//! front of the next readout; it does not say that what is left starts on a
//! frame boundary, and during a readout of a full FIFO new frames keep
//! arriving. In headerless mode nothing in the bytes would show a slip. In
//! header mode every frame shows where it starts, so [`scan`] can check each
//! one, and find the frames again after bytes it cannot read
//! ([`Scan::resyncs`]).
//!
//! A FIFO of 1024 bytes holds 143 frames of 7 bytes (357 ms at 400 Hz), not
//! the 146 that would fit: the chip starts to overwrite once the free space
//! falls below its largest frame ([`MAX_FRAME_LEN`], datasheet §2.5.2.1).
//! Seen on all nine modules on 21 December 2026.
//!
// On the board (21 December 2026) the first read of a full FIFO held one skip
// frame and 143 regular ones, without a resync or an over-read. `scan` does
// not depend on that.

use crate::Accel;

/// Header of a regular frame with accelerometer data only.
pub const HEADER_ACC: u8 = 0x84;
/// Bits of a regular header that are the interrupt tags (`fh_ext`).
pub const HEADER_TAG_MASK: u8 = 0x03;
/// Header of a skip frame.
pub const HEADER_SKIP: u8 = 0x40;
/// Header of a sensortime frame.
pub const HEADER_SENSORTIME: u8 = 0x44;
/// Header of an input-config frame.
pub const HEADER_INPUT_CONFIG: u8 = 0x48;
/// "Header" returned when the FIFO is read beyond its contents.
pub const HEADER_OVERREAD: u8 = 0x80;

/// Length of a regular accelerometer frame with its header, in bytes.
pub const FRAME_LEN: usize = 1 + Accel::WIRE_LEN;
/// Length of a skip frame with its header, in bytes.
pub const SKIP_FRAME_LEN: usize = 2;
/// Length of an input-config frame with its header, in bytes.
pub const INPUT_CONFIG_FRAME_LEN: usize = 2;

/// The largest frame of this mode, in bytes: the header, magnetometer (8),
/// gyroscope (6) and accelerometer (6). The chip's limits are counted in it,
/// whichever sensors are written to the FIFO.
pub const MAX_FRAME_LEN: usize = 1 + 8 + 6 + Accel::WIRE_LEN;

/// Regular frames a FIFO of 1024 bytes holds in this mode: it overwrites its
/// oldest data once less than [`MAX_FRAME_LEN`] is free (datasheet §2.5.2.1).
pub const CAPACITY_FRAMES: usize = (crate::bmi160::FIFO_CAPACITY - MAX_FRAME_LEN) / FRAME_LEN;

/// FIFO_LENGTH at or above which the FIFO has, or may have, overflowed: less
/// than two frames of the largest kind fit (the "FIFO full" condition of
/// datasheet §2.6.12). A count of frames taken from such a level is not a count of
/// the frames that arrived.
pub const FULL_LEVEL_BYTES: u16 = (crate::bmi160::FIFO_CAPACITY - 2 * MAX_FRAME_LEN) as u16;

/// Regular frames in a row, each where the one before ends, that [`scan`]
/// asks for before it takes up the frames again after unreadable bytes.
pub const RESYNC_FRAMES: usize = 3;

/// How a [`scan`] ended.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[cfg_attr(feature = "defmt", derive(defmt::Format))]
pub enum End {
    /// At the end of the bytes, after a whole frame.
    Whole,
    /// At a regular frame that the bytes cut short. The FIFO sends such a
    /// frame again with the next read (datasheet §2.5.2.3), so nothing is
    /// lost; the payload is the number of its bytes that were there.
    Partial(u8),
    /// At the over-read marker (or a sensortime frame, which only an
    /// over-read produces): the FIFO held less than was read.
    Overread,
    /// At bytes that are no frame, with no frames found after them. What
    /// lies between the last frame of the run and the next readout is not
    /// known.
    Broken,
}

/// The result of [`scan`]: the newest run of regular frames in a readout
/// and what else was found.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Scan<'a> {
    /// The run: whole regular frames, header included.
    run: &'a [u8],
    /// How the scan ended.
    pub end: End,
    /// Skip frames seen.
    pub skip_frames: u16,
    /// Sum of the counts of the skip frames (saturating): frames the FIFO
    /// says it lost.
    pub skipped: u16,
    /// Times the bytes were not a frame and the frames were found again
    /// further on.
    pub resyncs: u16,
    /// Regular frames from before the run, which are not in it: they are
    /// separated from it by a skip frame, an input-config frame or
    /// unreadable bytes.
    pub dropped: u16,
    /// Where the first bytes are that are no frame (the over-read marker
    /// included), counted from the start of the readout. For the log.
    pub unreadable: Option<usize>,
}

impl<'a> Scan<'a> {
    /// The frames of the run, oldest first.
    pub fn frames(&self) -> Frames<'a> {
        let (chunks, _) = self.run.as_chunks::<FRAME_LEN>();
        Frames {
            chunks: chunks.iter(),
        }
    }

    /// Number of frames in the run.
    pub const fn len(&self) -> usize {
        self.run.len() / FRAME_LEN
    }

    /// True if the run has no frames.
    pub const fn is_empty(&self) -> bool {
        self.run.is_empty()
    }

    /// True if the frame the FIFO delivers next follows the last frame of
    /// the run directly: the scan did not end in unreadable bytes.
    pub const fn continues(&self) -> bool {
        !matches!(self.end, End::Broken)
    }

    /// True if the bytes were regular frames and nothing else, from the
    /// first byte to the end: what a readout of a FIFO that has not
    /// overflowed must look like.
    pub const fn is_plain(&self) -> bool {
        self.skip_frames == 0 && self.follows_on()
    }

    /// True if the bytes were regular frames from the first of them to the
    /// end, with at most skip frames in front: the run is everything that
    /// was read, and nothing in the bytes separates it from the frames of
    /// the readout before.
    ///
    /// A skip frame in front is allowed because of how a full FIFO is read:
    /// a frame that arrives just as the read begins still meets a full FIFO
    /// and overwrites the oldest frame, and the FIFO reports that with the
    /// *next* readout. What was lost then is at the old end of the data,
    /// not between the two readouts.
    pub const fn follows_on(&self) -> bool {
        self.resyncs == 0 && self.dropped == 0 && matches!(self.end, End::Whole | End::Partial(_))
    }
}

/// Iterator over the frames of a [`Scan`]; created by [`Scan::frames`].
#[derive(Debug, Clone)]
pub struct Frames<'a> {
    chunks: core::slice::Iter<'a, [u8; FRAME_LEN]>,
}

/// The sample of one regular frame.
fn sample(frame: &[u8; FRAME_LEN]) -> Accel {
    let [_, x0, x1, y0, y1, z0, z1] = *frame;
    Accel::from_le_bytes([x0, x1, y0, y1, z0, z1])
}

impl Iterator for Frames<'_> {
    type Item = Accel;

    fn next(&mut self) -> Option<Accel> {
        self.chunks.next().map(sample)
    }

    fn size_hint(&self) -> (usize, Option<usize>) {
        self.chunks.size_hint()
    }
}

impl ExactSizeIterator for Frames<'_> {}

impl DoubleEndedIterator for Frames<'_> {
    fn next_back(&mut self) -> Option<Accel> {
        self.chunks.next_back().map(sample)
    }
}

/// True if `byte` is the header of a regular accelerometer frame.
const fn is_acc_header(byte: u8) -> bool {
    byte & !HEADER_TAG_MASK == HEADER_ACC
}

/// True if [`RESYNC_FRAMES`] whole regular frames begin at `at`, each
/// where the one before ends.
fn frames_begin_at(bytes: &[u8], at: usize) -> bool {
    at + RESYNC_FRAMES * FRAME_LEN <= bytes.len()
        && (0..RESYNC_FRAMES).all(|i| is_acc_header(bytes[at + i * FRAME_LEN]))
}

/// Look through the bytes of one FIFO readout, oldest first, and return
/// the newest run of regular frames with nothing between them.
///
/// The run is what can be placed in time: its last frame is the newest
/// frame read, and (unless [`Scan::continues`] is false) the next readout
/// goes on right after it. A skip frame, an input-config frame or bytes
/// that are no frame end a run, and a new one begins after them; the frames
/// of the earlier run are counted in [`Scan::dropped`]. After bytes that
/// are no frame, the scan goes on at the next place where
/// [`RESYNC_FRAMES`] regular frames begin.
pub fn scan(bytes: &[u8]) -> Scan<'_> {
    let mut start = 0;
    let mut pos = 0;
    let mut skip_frames = 0u16;
    let mut skipped = 0u16;
    let mut resyncs = 0u16;
    let mut dropped = 0u16;
    let mut unreadable = None;
    // A new run begins at `at`; the frames of the one before are dropped.
    let restart = |start: &mut usize, pos: usize, at: usize, dropped: &mut u16| {
        *dropped = dropped.saturating_add(((pos - *start) / FRAME_LEN) as u16);
        *start = at;
    };
    let end = loop {
        let Some(&header) = bytes.get(pos) else {
            break End::Whole;
        };
        let left = bytes.len() - pos;
        if is_acc_header(header) {
            if left < FRAME_LEN {
                break End::Partial(left as u8);
            }
            pos += FRAME_LEN;
        } else if header == HEADER_SKIP && left >= SKIP_FRAME_LEN {
            skip_frames = skip_frames.saturating_add(1);
            skipped = skipped.saturating_add(u16::from(bytes[pos + 1]));
            restart(&mut start, pos, pos + SKIP_FRAME_LEN, &mut dropped);
            pos += SKIP_FRAME_LEN;
        } else if header == HEADER_INPUT_CONFIG && left >= INPUT_CONFIG_FRAME_LEN {
            restart(&mut start, pos, pos + INPUT_CONFIG_FRAME_LEN, &mut dropped);
            pos += INPUT_CONFIG_FRAME_LEN;
        } else if header == HEADER_OVERREAD || header == HEADER_SENSORTIME {
            unreadable = unreadable.or(Some(pos));
            break End::Overread;
        } else {
            unreadable = unreadable.or(Some(pos));
            match (pos + 1..bytes.len()).find(|&at| frames_begin_at(bytes, at)) {
                Some(at) => {
                    resyncs = resyncs.saturating_add(1);
                    restart(&mut start, pos, at, &mut dropped);
                    pos = at;
                }
                None => break End::Broken,
            }
        }
    };
    Scan {
        run: &bytes[start..pos],
        end,
        skip_frames,
        skipped,
        resyncs,
        dropped,
        unreadable,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A regular frame whose X is `x` (Y = −1, Z = 2048).
    fn frame(x: i16) -> [u8; FRAME_LEN] {
        let [x0, x1] = x.to_le_bytes();
        [HEADER_ACC, x0, x1, 0xFF, 0xFF, 0x00, 0x08]
    }

    /// The frames `xs`, one after the other.
    fn frames(xs: core::ops::Range<i16>) -> Vec<u8> {
        xs.flat_map(frame).collect()
    }

    fn xs(scan: &Scan<'_>) -> Vec<i16> {
        scan.frames().map(|a| a.x).collect()
    }

    #[test]
    fn header_values_are_the_datasheets() {
        // fh_mode = 0b10 (regular), fh_parm = 0b0001 (accelerometer),
        // fh_ext = 0.
        assert_eq!(HEADER_ACC, (0b10 << 6) | (0b0001 << 2));
        // fh_mode = 0b01 (control), fh_parm = 0, 1, 2.
        assert_eq!(HEADER_SKIP, 0b01 << 6);
        assert_eq!(HEADER_SENSORTIME, (0b01 << 6) | (0b0001 << 2));
        assert_eq!(HEADER_INPUT_CONFIG, (0b01 << 6) | (0b0010 << 2));
        assert_eq!(FRAME_LEN, 7);
        assert_eq!(MAX_FRAME_LEN, 21);
        // As seen on the board.
        assert_eq!(CAPACITY_FRAMES, 143);
        assert_eq!(FULL_LEVEL_BYTES, 982);
        // The level of a full FIFO is recognised as one.
        assert!(CAPACITY_FRAMES * FRAME_LEN >= usize::from(FULL_LEVEL_BYTES));
    }

    #[test]
    fn plain_frames_are_one_run() {
        let bytes = frames(0..12);
        let scan = scan(&bytes);
        assert_eq!(scan.len(), 12);
        assert_eq!(xs(&scan), (0..12).collect::<Vec<i16>>());
        assert_eq!(scan.end, End::Whole);
        assert!(scan.is_plain() && scan.continues());
        assert_eq!(
            scan.frames().next(),
            Some(Accel::new(0, -1, 2048)),
            "the data bytes follow the header"
        );
        assert_eq!(scan.frames().next_back().map(|a| a.x), Some(11));
        assert_eq!(scan.frames().len(), 12);
    }

    #[test]
    fn nothing_read_is_an_empty_plain_scan() {
        let scan = scan(&[]);
        assert!(scan.is_empty() && scan.is_plain() && scan.continues());
        assert_eq!(scan.end, End::Whole);
    }

    #[test]
    fn a_skip_frame_in_front_is_counted_and_left_out() {
        // A FIFO that overflowed: the skip frame first, then 143 frames.
        let mut bytes = vec![HEADER_SKIP, 0xFF];
        bytes.extend(frames(100..243));
        assert_eq!(bytes.len(), 1003);
        let scan = scan(&bytes);
        assert_eq!(scan.len(), CAPACITY_FRAMES);
        assert_eq!(xs(&scan), (100..243).collect::<Vec<i16>>());
        assert_eq!((scan.skip_frames, scan.skipped), (1, 255));
        assert_eq!((scan.resyncs, scan.dropped), (0, 0));
        assert_eq!(scan.end, End::Whole);
        assert!(scan.continues());
        assert!(!scan.is_plain());
        // Nothing separates the run from an earlier readout.
        assert!(scan.follows_on());
    }

    #[test]
    fn a_skip_frame_in_the_middle_starts_a_new_run() {
        let mut bytes = frames(0..5);
        bytes.extend([HEADER_SKIP, 9]);
        bytes.extend(frames(14..20));
        let scan = scan(&bytes);
        assert_eq!(xs(&scan), (14..20).collect::<Vec<i16>>());
        assert_eq!((scan.skip_frames, scan.skipped, scan.dropped), (1, 9, 5));
        assert!(scan.continues());
        assert!(!scan.follows_on());
        // Two skip frames add up, and the sum saturates.
        let mut bytes = vec![HEADER_SKIP, 200, HEADER_SKIP, 100];
        bytes.extend(frames(0..2));
        let scan = super::scan(&bytes);
        assert_eq!((scan.skip_frames, scan.skipped, scan.len()), (2, 300, 2));
    }

    #[test]
    fn an_input_config_frame_starts_a_new_run() {
        let mut bytes = frames(0..3);
        bytes.extend([HEADER_INPUT_CONFIG, 0x01]);
        bytes.extend(frames(3..7));
        let scan = scan(&bytes);
        assert_eq!(xs(&scan), (3..7).collect::<Vec<i16>>());
        assert_eq!((scan.dropped, scan.resyncs, scan.skip_frames), (3, 0, 0));
        assert!(!scan.is_plain());
    }

    #[test]
    fn a_frame_cut_short_ends_the_run_cleanly() {
        let mut bytes = frames(0..4);
        bytes.extend(&frame(4)[..3]);
        let scan = scan(&bytes);
        assert_eq!(scan.len(), 4);
        assert_eq!(scan.end, End::Partial(3));
        // The FIFO sends that frame again: the next readout continues.
        assert!(scan.continues() && scan.is_plain());
    }

    #[test]
    fn the_overread_marker_ends_the_run() {
        let mut bytes = frames(0..4);
        bytes.extend([HEADER_OVERREAD, 0x00, 0x80, 0x00, 0x80, 0x00, 0x80]);
        let scan = scan(&bytes);
        assert_eq!(scan.len(), 4);
        assert_eq!(scan.end, End::Overread);
        assert!(scan.continues());
        assert!(!scan.is_plain() && !scan.follows_on());
        // A sensortime frame is only sent on an over-read.
        let mut bytes = frames(0..2);
        bytes.extend([HEADER_SENSORTIME, 1, 2, 3, HEADER_OVERREAD]);
        assert_eq!(super::scan(&bytes).end, End::Overread);
    }

    #[test]
    fn frames_are_found_again_after_a_damaged_start() {
        // The first frame lost its first four bytes (as if the FIFO had
        // overwritten it while it was being read).
        let whole = frames(0..30);
        let bytes = &whole[4..];
        let scan = scan(bytes);
        assert_eq!(xs(&scan), (1..30).collect::<Vec<i16>>());
        assert_eq!((scan.resyncs, scan.dropped), (1, 0));
        assert_eq!(scan.end, End::Whole);
        assert!(scan.continues());
        assert!(!scan.is_plain() && !scan.follows_on());
    }

    #[test]
    fn frames_are_found_again_after_a_slip_in_the_middle() {
        // Two bytes missing in the middle: the frames before the slip are
        // not connected to those after it.
        let mut bytes = frames(0..10);
        bytes.extend(&frames(10..40)[2..]);
        let scan = scan(&bytes);
        assert_eq!(xs(&scan), (11..40).collect::<Vec<i16>>());
        assert_eq!((scan.resyncs, scan.dropped), (1, 10));
    }

    #[test]
    fn data_that_looks_like_a_header_does_not_hold_a_resync() {
        // Garbage, then frames whose X low byte is 0x84 in every frame: a
        // false start one byte into each frame fails at the third check or
        // breaks soon after, and the scan ends on the true frames.
        let mut bytes = vec![0x13, 0x37];
        bytes.extend((0..20).flat_map(|_| frame(0x0084)));
        let scan = scan(&bytes);
        assert_eq!(scan.end, End::Whole);
        assert!(scan.frames().all(|a| a == Accel::new(0x0084, -1, 2048)));
        assert_eq!(scan.len(), 20);
    }

    #[test]
    fn garbage_at_the_end_breaks_the_connection() {
        let mut bytes = frames(0..10);
        bytes.extend([0x00, 0x11, 0x22]);
        let scan = scan(&bytes);
        assert_eq!(scan.len(), 10);
        assert_eq!(scan.end, End::Broken);
        assert!(!scan.continues());
        // Fewer than RESYNC_FRAMES frames after the garbage are not taken.
        bytes.extend(frames(10..12));
        let scan = super::scan(&bytes);
        assert_eq!((scan.len(), scan.end), (10, End::Broken));
        bytes.extend(frames(12..13));
        let scan = super::scan(&bytes);
        assert_eq!(xs(&scan), vec![10, 11, 12]);
        assert_eq!((scan.end, scan.resyncs, scan.dropped), (End::Whole, 1, 10));
    }

    #[test]
    fn a_second_read_that_begins_with_junk_is_not_usable() {
        // The fault of 23 December 2026: every readout of one sensor held
        // bytes that are no frame, then whole frames to its end ("Whole
        // after 11 frames, 1 resyncs"). The junk itself was not recorded;
        // these bytes are made up.
        let mut bytes = vec![0x13, 0x37, 0x00, 0xFF];
        bytes.extend(frames(0..11));
        let scan = scan(&bytes);
        assert_eq!((scan.len(), scan.end), (11, End::Whole));
        assert_eq!((scan.resyncs, scan.dropped), (1, 0));
        assert_eq!(scan.unreadable, Some(0));
        // As a first read it would do, as a second it does not.
        assert!(scan.continues() && !scan.follows_on());
    }

    #[test]
    fn the_first_unreadable_byte_is_reported() {
        let plain = frames(0..5);
        assert_eq!(scan(&plain).unreadable, None);
        assert_eq!(scan(&plain[..33]).unreadable, None, "a frame cut short");
        // After a skip frame and five frames; the second place is not it.
        let mut bytes = vec![HEADER_SKIP, 1];
        bytes.extend(&plain);
        bytes.push(0x00);
        bytes.extend(&plain);
        bytes.push(0x11);
        let found = scan(&bytes);
        assert_eq!((found.unreadable, found.end), (Some(37), End::Broken));
        let mut bytes = plain.clone();
        bytes.push(HEADER_OVERREAD);
        assert_eq!(scan(&bytes).unreadable, Some(35));
    }

    #[test]
    fn interrupt_tags_in_a_regular_header_are_ignored() {
        let mut bytes = frames(0..3);
        bytes[FRAME_LEN] |= 0x01;
        bytes[2 * FRAME_LEN] |= 0x02;
        let scan = scan(&bytes);
        assert_eq!(xs(&scan), vec![0, 1, 2]);
        assert!(scan.is_plain());
    }

    #[test]
    fn a_control_header_as_the_last_byte_is_not_a_frame() {
        // A skip frame needs its count byte.
        let mut bytes = frames(0..4);
        bytes.push(HEADER_SKIP);
        let scan = scan(&bytes);
        assert_eq!((scan.len(), scan.end), (4, End::Broken));
        assert_eq!(scan.skip_frames, 0);
    }
}
