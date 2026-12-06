#!/usr/bin/env bash
# anza-xyz/platform-tools v1.58 을 풀어 둔 폴더를 PT 로 넘긴다. 프로시저 매크로가 없어 호스트 링커가 필요 없다.
#   PT=/path/to/platform-tools ./build.sh
set -e
: "${PT:?PT 에 platform-tools 경로를 넣어 주세요}"
PT="$(cd "$PT" && pwd)"
cd "$(dirname "$0")/program"
TGT="${TGT:-$PWD/target}"
PATH="$PT/rust/bin:$PT/llvm/bin:$PATH" cargo build --release --locked --target sbpf-solana-solana --target-dir "$TGT"
cp "$TGT/sbpf-solana-solana/release/unburned.so" ../chain/unburned.so
sha256sum ../chain/unburned.so
