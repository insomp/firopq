# Persistent FiroPQ v6 regtest node

This service runs one wallet-enabled Firo daemon on a private, persistent regtest chain. On Ubuntu 22.04 (Jammy) or 24.04, install Docker Engine with BuildKit and the Compose v2 plugin. Confirm that `docker info` and `docker compose version` work for the account running the service. Source preparation also requires Git and Python 3. The builder uses Ubuntu 24.04 and two parallel compilation jobs.

FiroPQ and libsparkpq are private. The host first looks for the pinned Git objects in the current FiroPQ checkout and its submodules. You can provide existing private checkouts using `FIROPQ_SOURCE_REPO` and `LIBSPARKPQ_SOURCE_REPO`. Use `FIRO_SOURCE_REPO` to supply the public upstream Firo checkout locally. The paths can point to clean or dirty worktrees because the builder reads only the committed object at the required revision.

If a private object is missing, install the GitHub CLI on the host and run `gh auth login --hostname github.com` as an account with read access to both repositories. Source preparation fails with the missing repository and environment variable if neither route is available. Upstream Firo, BLOOM, liboqs and the standard build dependencies use their public upstream sources.

```sh
node=deploy/server/node/node.sh
"$node" up
"$node" verify
"$node" rpc getblockchaininfo
"$node" rpc pqasset6pool
```

`verify` checks the regtest chain, zero peers, native wallet availability, the v6 mint and transfer RPCs, and the current shielded pool. It prints the tip and height. A fresh volume starts at height zero with an empty pool. The operator decides when to mine.

```sh
tip=$("$node" rpc getbestblockhash)
"$node" restart
test "$tip" = "$("$node" rpc getbestblockhash)"
"$node" verify
"$node" stop
```

Run `up` again to resume from the locally tagged image. Use `"$node" build` to explicitly rebuild it. The Compose service has local-only image pull policy `never`. The default Compose project is `firopq-regtest`; its named volume `firopq-regtest_chain` is mounted at `/var/lib/firo`. Blocks, chainstate, the native wallet and its RPC cookie stay on the volume. Preserve the volume across updates and stop the service before backing it up. The container runs as UID/GID 10001 with a read-only root filesystem and a writable temporary directory. A separate network namespace with networking disabled keeps both RPC and P2P off the host network. RPC uses the daemon’s local cookie. The wrapper executes the CLI inside the running container.

## Shielded wallet and RPCs

The runtime image contains `sparkpq_shielded_wallet_v6_tool` for addresses, encrypted notes and viewing keys, and `sparkpq_shielded_transfer_v6_tool` for proof drafting, approval, signing and verification. `pqasset6pool` reads the confirmed v6 state. `pqasset6bootstrap BUNDLE_HEX FIRO_ATOMS USDC_ATOMS USDT_ATOMS` funds three notes with the quantities supplied by the issuer. Run it once on a fresh pool. An already funded volume retains its balances and can make variable-amount payments. `pqasset6raw` builds a candidate transaction from a signed shielded transfer frame. [Wallet and funding example](../../../docs/shielded-v6/README.md#wallet-and-rpc-procedure) The chain, asset issuance and coins belong to this regtest.

```sh
"$node" rpc help pqasset6bootstrap
"$node" rpc help pqasset6raw
docker compose -f deploy/server/node/compose.yaml exec -T node \
    cat /usr/local/share/firopq/revisions
```

Use a recipient’s exported address for offline payment. To keep locally created wallet files across restarts, place them under `/var/lib/firo` or keep them on the recipient’s device. View snapshots include only the address indices already issued at export time. The two-node funded regression demonstrates the complete receipt, transfer, and current-state double-spend rejection sequence. [Functional test](../../../integration/node/shielded_three_asset_regtest.py)

## Source and verification

The host verifies FiroPQ `5d52c63a0ce19bbb60f0dda7e9f3bd90f931fb1a` and its gitlinks for upstream Firo `05f23848a3a40e508186788cd8bb6fe72ccf329c` and libsparkpq `ef8049057a91af243dcd6a16ee65d738edea8fdd`. It checks out those exact commits in a private temporary directory and executes the pinned project's preparation script. The Docker build context contains the resulting source archive, its SHA-256 checksum and the service recipes. Preparation excludes Git metadata. Host authentication stays outside the context, Docker arguments and image environment.

BuildKit mounts that archive read-only for compilation. The build checks the pinned BLOOM and liboqs revisions and the reviewed BLOOM source manifest, then uses Firo's depends toolchain and the same daemon, CLI and v6 wallet targets as CI. It removes the extracted sources before the build step finishes. The runtime stage copies the four executables and the revision manifest. System packages come from Ubuntu 24.04 repositories. Treat the Docker build context and local build cache as private repository material.

To verify the source package independently on the host, run the following command using the same checkouts or authenticated GitHub CLI. It checks the failure case with neither credential nor local source, builds an isolated context, verifies the archive checksum and its permitted contents, and removes the temporary files.

```sh
python3 deploy/server/node/test-source-inputs.py
```

Compose v2.39.4 validated the local image policy and isolated service configuration. Host-side source preparation produced an archive from the three exact local Git commits. An inventory check and SHA-256 verification confirmed the expected source and absence of Git metadata. A missing private checkout with no authenticated GitHub CLI failed before downloading private source. A non-root native Linux smoke test exercised the start and verification scripts with locally built v6 binaries. It confirmed a three-note bootstrap, stopped at height 502, restarted, and recovered the same chain tip, shielded state and native wallet address. The daemon had one loopback RPC listener and zero P2P listeners. This test environment had no Docker daemon available to build or start the resulting image.

A second native service test funded one FIRO atom, 18,446,744,073,709,551,615 test USDC atoms and one test USDT atom. After restarting at height 502 it recovered the same tip, three notes, reserve and native wallet address. [Variable-amount restart](../../../docs/shielded-v6/variable-funding-restart.json)
