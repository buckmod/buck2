#!/usr/bin/env bash
set -euo pipefail

version=$1
target=$2
[[ $version =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}\.[1-9][0-9]*$ ]] || exit 1
channel=$(sed -n 's/^channel = "\(.*\)"$/\1/p' rust-toolchain.toml)
rustup toolchain install "${channel:?}" --profile minimal --no-self-update
export RUSTUP_TOOLCHAIN=$channel
export BUCK2_SET_EXPLICIT_VERSION=${version:?}
BUCK2_RELEASE_TIMESTAMP=$(git log -1 --format=%cI)
export BUCK2_RELEASE_TIMESTAMP
export RUSTFLAGS='--cfg tokio_unstable -C strip=debuginfo -C codegen-units=1'
if [[ $target == aarch64-unknown-linux-gnu ]]; then
  export JEMALLOC_SYS_WITH_LG_PAGE=16
fi

cargo build --locked --release --bin buck2 --target "$target"

stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
mkdir -p "$stage/bin" "$stage/share/licenses/buck2" dist
install -m 755 "target/$target/release/buck2" "$stage/bin/buck2"
git rev-parse HEAD > "$stage/share/buck2.commit"
cp LICENSE-APACHE LICENSE-MIT NOTICE "$stage/share/licenses/buck2/"
"$stage/bin/buck2" --version | grep -F "$version"
python3 tools/buckmod/verify.py "$stage/bin/buck2"
python3 tools/buckmod/verify_commands.py "$stage/bin/buck2"
RUSTUP_TOOLCHAIN=stable python3 tools/buckmod/verify_rust.py "$stage/bin/buck2"
COPYFILE_DISABLE=1 tar -C "$stage" -cf - bin share | zstd -T0 -15 -o "dist/buck2-$target.tar.zst"
