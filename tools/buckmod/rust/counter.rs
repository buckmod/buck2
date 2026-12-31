use std::sync::atomic::{AtomicUsize, Ordering};

static NEXT: AtomicUsize = AtomicUsize::new(0);

#[no_mangle]
pub extern "C" fn next() -> usize {
    let n = NEXT.fetch_add(1, Ordering::Relaxed);
    std::hint::black_box(format!("counter {n}"));
    n
}

#[test]
fn increments() {
    assert_eq!(next(), 0);
    assert_eq!(next(), 1);
}
