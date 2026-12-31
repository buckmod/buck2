extern "C" {
    fn callback() -> usize;
}

#[no_mangle]
pub extern "C" fn left() -> usize {
    10 * counter::next() + unsafe { callback() }
}
