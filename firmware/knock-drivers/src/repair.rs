//! When to set a sensor up again whose FIFO data are unusable.
//!
//! A sensor can answer every transfer and still deliver FIFO contents that
//! are not frames (seen on the board in December 2026: one sensor, every
//! readout, until the board was restarted; the cause is not known). It is
//! neither silent nor out, so nothing else repairs it. [`RepairTracker`]
//! decides when it is due to be set up again. It does no bus work and reads
//! no clock:
//!
//! ```text
//! readout(usable)     after every readout of the sensor
//! due(now)            while the bus may be used: set it up again?
//! set_up(now)         it was set up again (for whatever reason)
//! ```
//!
//! A repair is due after `limit` unusable readouts in a row, and not within
//! `retry_us` of the last time the sensor was set up. A repair that does not
//! help is therefore repeated at most once per `retry_us`, and only after
//! another unusable readout has shown that it did not help.

/// The unusable readouts of one sensor, and when its next repair is due.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[cfg_attr(feature = "defmt", derive(defmt::Format))]
pub struct RepairTracker {
    /// Unusable readouts in a row that make a repair due (at least 1).
    limit: u32,
    /// Shortest time from one set-up to the next repair, in µs.
    retry_us: u64,
    /// Unusable readouts since the last usable one.
    in_a_row: u32,
    /// Those of them since the sensor was last set up.
    since_set_up: u32,
    /// No repair before this time, in µs.
    not_before_us: u64,
}

impl RepairTracker {
    /// A sensor with no unusable readout. `limit` = 0 is taken as 1.
    pub const fn new(limit: u32, retry_us: u64) -> Self {
        Self {
            limit: if limit == 0 { 1 } else { limit },
            retry_us,
            in_a_row: 0,
            since_set_up: 0,
            not_before_us: 0,
        }
    }

    /// Record one readout. A usable one ends the episode; if there was one,
    /// the number of unusable readouts it had is returned.
    pub const fn readout(&mut self, usable: bool) -> Option<u32> {
        if usable {
            let ended = self.in_a_row;
            self.in_a_row = 0;
            self.since_set_up = 0;
            if ended > 0 { Some(ended) } else { None }
        } else {
            self.in_a_row = self.in_a_row.saturating_add(1);
            self.since_set_up = self.since_set_up.saturating_add(1);
            None
        }
    }

    /// True if the sensor should be set up again at `now_us`.
    pub const fn due(&self, now_us: u64) -> bool {
        self.since_set_up >= self.limit && now_us >= self.not_before_us
    }

    /// The sensor was set up again at `now_us`. It counts as unusable until
    /// a readout has shown that it helped.
    pub const fn set_up(&mut self, now_us: u64) {
        self.since_set_up = 0;
        self.not_before_us = now_us.saturating_add(self.retry_us);
    }

    /// Unusable readouts since the last usable one.
    pub const fn in_a_row(&self) -> u32 {
        self.in_a_row
    }

    /// True if the last readout was unusable.
    pub const fn is_unusable(&self) -> bool {
        self.in_a_row > 0
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const SECOND: u64 = 1_000_000;
    const RETRY: u64 = 5 * SECOND;

    fn tracker() -> RepairTracker {
        RepairTracker::new(1, RETRY)
    }

    /// One knock per second for `knocks` seconds; `usable(repairs, knock)`
    /// says what the readout brings. Returns the knocks after which the
    /// sensor was repaired.
    fn run(
        tracker: &mut RepairTracker,
        knocks: u64,
        usable: impl Fn(usize, u64) -> bool,
    ) -> Vec<u64> {
        let mut repairs = Vec::new();
        for knock in 1..=knocks {
            tracker.readout(usable(repairs.len(), knock));
            if tracker.due(knock * SECOND) {
                tracker.set_up(knock * SECOND);
                repairs.push(knock);
            }
        }
        repairs
    }

    #[test]
    fn a_sensor_without_a_fault_is_never_repaired() {
        let mut t = tracker();
        assert!(!t.due(0) && !t.is_unusable());
        assert!(run(&mut t, 1449, |_, _| true).is_empty());
        assert_eq!(t, tracker());
    }

    #[test]
    fn a_single_fault_is_repaired_once() {
        let mut t = tracker();
        assert_eq!(run(&mut t, 100, |_, knock| knock != 7), [7]);
        assert!(!t.is_unusable());
    }

    #[test]
    fn a_repair_that_works_ends_the_fault() {
        let mut t = tracker();
        // Unusable from knock 3 on until it is set up again.
        assert_eq!(
            run(&mut t, 100, |repairs, knock| knock < 3 || repairs > 0),
            [3]
        );
        assert!(!t.is_unusable());
    }

    #[test]
    fn a_repair_that_does_not_help_is_retried_with_the_back_off() {
        let mut t = tracker();
        assert_eq!(run(&mut t, 20, |_, _| false), [1, 6, 11, 16]);
        assert!(t.is_unusable());
        assert_eq!(t.in_a_row(), 20);
        // The third attempt helps.
        let mut t = tracker();
        assert_eq!(run(&mut t, 50, |repairs, _| repairs >= 3), [1, 6, 11]);
    }

    #[test]
    fn a_repair_is_not_repeated_before_a_readout_has_judged_it() {
        let mut t = tracker();
        t.readout(false);
        assert!(t.due(0));
        t.set_up(0);
        // However long nobody knocks.
        assert!(!t.due(100 * RETRY));
        assert!(t.is_unusable(), "not shown to work yet");
        t.readout(false);
        assert!(!t.due(RETRY - 1));
        assert!(t.due(RETRY));
    }

    #[test]
    fn a_usable_readout_resets_the_count() {
        let mut t = RepairTracker::new(3, RETRY);
        t.readout(false);
        t.readout(false);
        assert_eq!(t.readout(true), Some(2));
        assert_eq!(t.readout(true), None);
        t.readout(false);
        t.readout(false);
        assert!(!t.due(SECOND));
        t.readout(false);
        assert!(t.due(SECOND));
        // A repair that is due is dropped if the data come back by themselves.
        t.readout(true);
        assert!(!t.due(SECOND));
    }

    #[test]
    fn two_sensors_at_once_are_judged_separately() {
        let (mut a, mut b) = (tracker(), tracker());
        a.readout(false);
        b.readout(false);
        assert!(a.due(SECOND) && b.due(SECOND));
        a.set_up(SECOND);
        assert!(!a.due(SECOND) && b.due(SECOND));
        b.set_up(SECOND);
        // The repair helps a, not b.
        a.readout(true);
        b.readout(false);
        assert!(!a.is_unusable() && b.is_unusable());
        assert!(!a.due(SECOND + RETRY) && b.due(SECOND + RETRY));
    }

    #[test]
    fn a_limit_of_zero_is_one_and_the_time_saturates() {
        let mut t = RepairTracker::new(0, u64::MAX);
        assert!(!t.due(0));
        t.readout(false);
        assert!(t.due(0));
        t.set_up(1);
        t.readout(false);
        assert!(!t.due(u64::MAX - 1));
    }
}
