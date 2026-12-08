# Deploy the persistent regtest node

GitHub Actions for `main` and `research/packed-joint-threshold` run on GitHub-hosted Ubuntu 24.04. To deploy the persistent node independently, run this command from a trusted research checkout on your Ubuntu server.

```sh
sudo ./deploy/server/setup.sh node
```

[Persistent node operations](node/README.md)

## Optional self-hosted runners

The following procedure applies to private repositories whose workflows explicitly require the dedicated KVM labels. Runner activation verifies those labels before starting the controllers.

From a trusted checkout of the research branch on your Ubuntu 22.04.5 or 24.04 x86-64 KVM host, run the following command from SSH or the provider console. Allow time for the first node build and four real GitHub Actions builds. A terminal multiplexer lets you leave the SSH session while setup proceeds.

```sh
sudo ./deploy/server/setup.sh all --enable
```

Run the command from the intended server's provider console or an authenticated SSH session to that server. The command starts the persistent shielded regtest node, verifies its RPCs, provisions two repository-scoped runner slots, and checks a successful Linux build on `main` and `research/packed-joint-threshold` in each of the existing private repositories. It checks each successful GitHub job against a private launch receipt written by the local KVM host for the same runner ID, name, repository, run and attempt. It prints the run and job links for verification.

### First console session for a self-hosted deployment

Use an operator account with sudo, authenticated on GitHub as the owner or a reviewed administrator of the two projects. If the GitHub CLI is missing, install it with `sudo apt-get update && sudo apt-get install -y gh git`. Get the deployment scripts from the private Firo repository.

```sh
gh auth status --hostname github.com || gh auth login --hostname github.com --web --git-protocol https
gh repo clone insomp/firopq firopq -- --branch research/packed-joint-threshold --single-branch
cd firopq
sudo ./deploy/server/setup.sh all --enable
```

The host needs Docker BuildKit, Compose v2, systemd, libvirt and `/dev/kvm`. Setup installs missing Ubuntu packages. Enable the normal Ubuntu updates and universe repositories for your release. The default guest budget requires 8 GiB of available RAM and 81 GiB free under `/var/lib` to launch one VM. Allow additional space for the node build, node volume and base assets. One job can run while another queues. Builds that require more resources can use larger guests in the runner configuration. [Guest resources and network configuration](runners/README.md#prepare-the-server)

### Credentials

| Credential | Scope | Where setup uses it |
|---|---|---|
| Existing operator GitHub CLI login | Read both private sources and manage workflow dispatches, and the Firo repository secret | Host source staging and attended activation. Setup also recognizes the sudo caller's CLI login. |
| Firo runner token | Fine-grained token for `insomp/firopq`, Administration write, Actions read, Metadata read | Host controller file `/etc/research-runners/firopq.token` |
| Library runner token | Separate fine-grained token for `insomp/libsparkpq`, same permissions | Host controller file `/etc/research-runners/libsparkpq.token` |
| Firo checkout secret `LIBSPARKPQ_READ_TOKEN` | Fine-grained token for `insomp/libsparkpq`, Contents read and Metadata read | Secret in `insomp/firopq` used by the private dependency checkout |

Missing slot tokens are prompted for without echo. To provision them from a secret manager, place each value in its listed file under a root-owned mode-0700 directory, with files owned by root and mode 0600. Setup reuses these files. It checks whether the Firo Actions secret already exists before prompting for its value. To supply a missing checkout secret from a mode-0600 file, append `--read-token-file /protected/path` to the setup command. The runner converts its host-side credential into a single-job registration. The host's GitHub CLI session and repository-administration tokens stay on the host.

The initial trusted writer is `insomp`. If another administrator is to dispatch these runs, review their access and add their lowercase login to `trusted_writers` in `/etc/research-runners/config.json`. If fork PR workflows are enabled, configure GitHub to withhold secrets and variables and issue read-only workflow tokens to fork PRs. The controller inspects the original repositories, their immutable IDs, visibility, writer list, and fork settings. [Repository admission and token rotation](runners/README.md#repository-admission)

### Staged setup and verification

| Command | Result |
|---|---|
| `sudo ./deploy/server/setup.sh node` | Build or reuse the pinned image, start the isolated Compose service, verify the wallet and shielded RPCs. |
| `sudo ./deploy/server/setup.sh runners` | Install controllers and verified guest assets. Create default configuration on first use. Check hardware, capacity, and credentials for both slots. |
| `sudo ./deploy/server/setup.sh runners --enable` | Repeat preflight, confirm the four branch workflows and Firo checkout secret, start both timers, dispatch real builds and wait for verification. |
| `sudo ./deploy/server/setup.sh status` | Inspect the node and both runner timers. |
| `sudo ./deploy/server/node/node.sh rpc pqasset6pool` | Inspect the confirmed shielded regtest pool. |

For a host behind public NAT, or with internal services on publicly routed addresses, run the node and runner preparation commands separately and add those provider-specific IPv4 CIDRs to `deny` before activation. Review the detected WAN interface and guest limits in the same configuration. Setup preserves an existing configuration and the node's named volume. The node builds from pinned commits, and source staging can use existing local checkouts. [Node operations and pinned sources](node/README.md)

In a self-hosted deployment, all workflow jobs require the dedicated label `firopq-kvm-primary` along with the repository label and the one-use run label. Only the designated host should run the two controllers. The host-side receipt check distinguishes the machine that actually launched the runner from another registration with matching labels.

Self-hosted workflows use Linux x86-64 guests. A matching job waits when the designated runner is offline. Setup dispatches a real build on each of the two verification branches in each repository and matches GitHub's assigned runner to the local launch record. The ephemeral controllers also accept trusted pushes and manual dispatches on other branches and tags, and trusted same-repository pull requests. Fork pull requests are excluded from the private host. Run receipts under `/var/lib/research-runners-setup` let setup resume existing verification runs at the same revision.

When adding a self-hosted job, copy the complete `runs-on` list from another job in the same repository. New branches should start at a migrated revision. To repeat a historical test on this server, start a fresh run from the updated branch. A GitHub rerun of an older workflow keeps the original revision and its runner selection.
