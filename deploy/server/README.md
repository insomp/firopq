# Run the regtest node and private Linux builds on one server

From a trusted checkout of the research branch on your Ubuntu 22.04.5 or 24.04 x86-64 KVM host, run the following command from SSH or the provider console. Allow time for the first node build and four real GitHub Actions builds. A terminal multiplexer lets you leave the SSH session while setup proceeds.

```sh
sudo ./deploy/server/setup.sh all --enable
```

Run the command from the intended server's provider console or an authenticated SSH session to that server. The command starts the persistent shielded regtest node, verifies its RPCs, provisions two repository-scoped runner slots, and checks a successful Linux build on `main` and `research/packed-joint-threshold` in each of the existing private repositories. It checks each successful GitHub job against a private launch receipt written by the local KVM host for the same runner ID, name, repository, run and attempt. It prints the run and job links for verification.

## First console session

Use an operator account with sudo, authenticated on GitHub as the owner or a reviewed administrator of the two projects. If the GitHub CLI is missing, install it with `sudo apt-get update && sudo apt-get install -y gh git`. Get the deployment scripts from the private Firo repository.

```sh
gh auth status --hostname github.com || gh auth login --hostname github.com --web --git-protocol https
gh repo clone insomp/firopq firopq -- --branch research/packed-joint-threshold --single-branch
cd firopq
sudo ./deploy/server/setup.sh all --enable
```

The host needs Docker BuildKit, Compose v2, systemd, libvirt and `/dev/kvm`. Setup installs missing Ubuntu packages. Enable the normal Ubuntu updates and universe repositories for your release. The default guest budget requires 8 GiB of available RAM and 81 GiB free under `/var/lib` to launch one VM. Allow additional space for the node build, node volume and base assets. One job can run while another queues. Builds that require more resources can use larger guests in the runner configuration. [Guest resources and network configuration](runners/README.md#prepare-the-server)

## Credentials

| Credential | Scope | Where setup uses it |
|---|---|---|
| Existing operator GitHub CLI login | Read both private sources and manage their Actions variables, workflow dispatches, and the Firo repository secret | Host source staging and attended activation. Setup also recognizes the sudo caller's CLI login. |
| Firo runner token | Fine-grained token for `insomp/firopq`, Administration write, Actions read, Metadata read | Host controller file `/etc/research-runners/firopq.token` |
| Library runner token | Separate fine-grained token for `insomp/libsparkpq`, same permissions | Host controller file `/etc/research-runners/libsparkpq.token` |
| Firo checkout secret `LIBSPARKPQ_READ_TOKEN` | Fine-grained token for `insomp/libsparkpq`, Contents read and Metadata read | Secret in `insomp/firopq` used by the private dependency checkout |

Missing slot tokens are prompted for without echo. To provision them from a secret manager, place each value in its listed file under a root-owned mode-0700 directory, with files owned by root and mode 0600. Setup reuses these files. It checks whether the Firo Actions secret already exists before prompting for its value. To supply a missing checkout secret from a mode-0600 file, append `--read-token-file /protected/path` to the setup command. The runner converts its host-side credential into a single-job registration. The host's GitHub CLI session and repository-administration tokens stay on the host.

The initial trusted writer is `insomp`. If another administrator is to dispatch these runs, review their access and add their lowercase login to `trusted_writers` in `/etc/research-runners/config.json`. If fork PR workflows are enabled, configure GitHub to withhold secrets and variables and issue read-only workflow tokens to fork PRs. The controller inspects the original repositories, their immutable IDs, visibility, writer list, and fork settings. [Repository admission and token rotation](runners/README.md#repository-admission)

## Staged setup and verification

| Command | Result |
|---|---|
| `sudo ./deploy/server/setup.sh node` | Build or reuse the pinned image, start the isolated Compose service, verify the wallet and shielded RPCs. |
| `sudo ./deploy/server/setup.sh runners` | Install controllers and verified guest assets. Create default configuration on first use. Check hardware, capacity, and credentials for both slots. |
| `sudo ./deploy/server/setup.sh runners --enable` | Repeat preflight, confirm the four branch workflows and Firo checkout secret, start both timers, set both routing variables, dispatch real builds and wait for verification. |
| `sudo ./deploy/server/setup.sh status` | Inspect the node and both runner timers. |
| `sudo ./deploy/server/node/node.sh rpc pqasset6pool` | Inspect the confirmed shielded regtest pool. |

For a host behind public NAT, or with internal services on publicly routed addresses, run the node and runner preparation commands separately and add those provider-specific IPv4 CIDRs to `deny` before activation. Review the detected WAN interface and guest limits in the same configuration. Setup preserves an existing configuration and the node's named volume. The node builds from pinned commits, and source staging can use existing local checkouts. [Node operations and pinned sources](node/README.md)

Enabled Linux workflows require the dedicated label `firopq-kvm-primary` along with the repository label and the one-use run label. Only the designated host should run the two controllers. The host-side receipt check distinguishes the machine that actually launched the runner from another registration with matching labels.

Routing is opt-in through `RESEARCH_RUNNER_ENABLED=true` in each repository. On **each branch**, setup dispatches the library's `ci.yml` with `linux_only=true` and Firo's `build.yml`. Verification matches the exact commit, original repository, branch, operator, workflow, run, attempt, labels and disposable runner name reported by GitHub. A successful library Ubuntu build or Firo integration build satisfies its branch check. The library's ordinary CI retains its macOS and Windows matrix. If activation is interrupted, rerun `runners --enable` from the same account. Run receipts under `/var/lib/research-runners-setup` let it resume existing runs for the same revision.

A fresh node has a private regtest chain and an empty shielded pool. P2P and RPC stay inside the node's network namespace. To inspect queued jobs or failures, open the printed Actions URL and check the slot journal. To stop new private routing, set each routing variable to `false`, then drain the controllers before host maintenance. [Runner operation and cleanup](runners/README.md) · [Node restart and wallet persistence](node/README.md)
