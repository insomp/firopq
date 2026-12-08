#!/bin/sh
# Runs inside the Ubuntu builder. All Git inputs are public, immutable revisions.
set -eu
export LC_ALL=C
jobs=2
firopq=d62ab8b5f9c4b2cf3620e31f87e0b0048fa9f4c9
firo=05f23848a3a40e508186788cd8bb6fe72ccf329c
spark=00fca205e534bafa2fc96429fac014c0724c6ef0
bloom=dc348a1d8eacd739b6afbba37bd535acd6138988aba8d5c23d03d01aaa0073d5
oqs=97f6b86b1b6d109cfd43cf276ae39c2e776aed80

# The host has verified both private repository commits and the Firo gitlink.
# BuildKit exposes the prepared source only for this RUN instruction.
(cd /run/pinned-inputs && sha256sum --check firo.tar.sha256)
mkdir -p build
tar -xf /run/pinned-inputs/firo.tar -C build
git init --object-format=sha256 bloom-lrs
git -C bloom-lrs remote add origin https://github.com/reubenyap/bloom-lrs.git
git -C bloom-lrs fetch --depth=1 origin "$bloom"
git -C bloom-lrs checkout --detach FETCH_HEAD
test "$(git -C bloom-lrs rev-parse HEAD)" = "$bloom"
python3 build/firo/src/libsparkpq/experiments/native_bloom/prepare.py bloom-lrs --check

git init build/oqs-source
git -C build/oqs-source remote add origin https://github.com/open-quantum-safe/liboqs.git
git -C build/oqs-source fetch --depth=1 origin "$oqs"
git -C build/oqs-source checkout --detach FETCH_HEAD
test "$(git -C build/oqs-source rev-parse HEAD)" = "$oqs"
cmake -S build/oqs-source -B build/oqs-build -DCMAKE_BUILD_TYPE=Release \
    -DOQS_BUILD_ONLY_LIB=ON -DOQS_USE_OPENSSL=OFF -DOQS_MINIMAL_BUILD=KEM_ml_kem_768 \
    -DBUILD_SHARED_LIBS=OFF -DCMAKE_INSTALL_PREFIX="$PWD/build/oqs-install"
cmake --build build/oqs-build --parallel "$jobs"
cmake --install build/oqs-build

make -C build/firo/depends NO_QT=1 -j"$jobs"
target=$(build/firo/depends/config.guess)
cmake -S build/firo -B build/core -G Ninja \
    --toolchain "$PWD/build/firo/depends/$target/toolchain.cmake" \
    -DCMAKE_BUILD_TYPE=Release -DBUILD_GUI=OFF -DBUILD_DAEMON=ON -DBUILD_CLI=ON \
    -DBUILD_TESTS=ON -DBUILD_SPARKPQ_RESEARCH=ON -DSPARKPQ_BUILD_NATIVE_BLOOM=ON \
    -DSPARKPQ_BLOOM_SOURCE_DIR="$PWD/bloom-lrs" -DSPARKPQ_BUILD_DURABLE_STATE=OFF \
    -DBUILD_SPARKPQ_NODE_LAB=ON -DSPARKPQ_BUILD_PQ_WALLET=ON \
    -DSPARKPQ_OQS_ROOT="$PWD/build/oqs-install"
cmake --build build/core --parallel "$jobs" --target firod firo-cli \
    sparkpq_shielded_wallet_v6_tool sparkpq_shielded_transfer_v6_tool
install -d /opt/node/bin
for tool in firod firo-cli sparkpq_shielded_wallet_v6_tool sparkpq_shielded_transfer_v6_tool; do
    install -m 0755 "build/core/bin/$tool" /opt/node/bin/
done
printf '%s\n' "FiroPQ $firopq" "Firo $firo" "libsparkpq $spark" "BLOOM $bloom" "liboqs $oqs" > /opt/node/revisions

# The runtime and cached builder filesystem retain only the installed binaries and revisions.
rm -rf build bloom-lrs
