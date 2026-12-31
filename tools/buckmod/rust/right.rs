#[no_mangle]
pub extern "C" fn right() -> usize {
    counter::next()
}
