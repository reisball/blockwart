//! Run the real API and scheduler under the Rust test harness. Only the test
//! executable can use a controlled source clock. Authentication and TLS keep
//! real time. Each restart opens the same disposable SurrealKV directory.
use super::*;
use std::sync::OnceLock;

static CLOCK: OnceLock<PathBuf> = OnceLock::new();

pub(super) fn clock() -> chrono::DateTime<chrono::Utc> {
    let Some(path) = CLOCK.get() else {
        return chrono::Utc::now();
    };
    let seconds = std::fs::read_to_string(path)
        .unwrap()
        .trim()
        .parse()
        .unwrap();
    chrono::DateTime::from_timestamp(seconds, 0).unwrap()
}

#[test]
fn deadlines() {
    let mut source = Source::default();
    let disabled = source.schedule(true, 500);
    assert!(!disabled.due && !disabled.overdue && disabled.blocked_reason.is_none());
    source.seconds = 300;
    let immediate = source.schedule(false, 500);
    assert!(immediate.ready() && !immediate.overdue && immediate.due_at.is_none());
    source.next = 501;
    let early = source.schedule(true, 500);
    assert!(!early.due && early.blocked_reason == Some("safe_locked"));
    let due = source.schedule(true, 501);
    assert!(due.overdue && !due.ready() && due.due_at == Some(501));
    assert!(source.schedule(false, 501).ready());
}

#[test]
fn restart_and_unlock() {
    if let Some(path) = std::env::var_os("BW_TEST_SOURCE_CLOCK") {
        CLOCK.set(PathBuf::from(path)).unwrap();
        crate::serve(None).unwrap();
        return;
    }
    let status = std::process::Command::new("python3")
        .arg("tests/schedule.py")
        .arg(std::env::current_exe().unwrap())
        .status()
        .unwrap();
    assert!(status.success());
}
