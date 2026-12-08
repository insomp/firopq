# Disposable Linux research runners

Use the provider console of the Ubuntu 22.04 or 24.04 x86-64 KVM server. Each existing private repository registers a disposable Ubuntu 24.04 guest for one trusted Actions job.

| Existing private repository | GitHub ID | Repository label | Guest bridge |
|---|---:|---|---|
| insomp/firopq | 1486923000 | `firopq-research-linux` | `rr-firo` |
| insomp/libsparkpq | 1486893129 | `libsparkpq-research-linux` | `rr-spark` |

The host validates the repository name, immutable ID and private visibility before registration. If fork-PR workflows are enabled, it requires read-only job tokens and withheld secrets/variables. It also compares the current repository writers to the configured trusted logins. Read-only users can retain access. Trusted writers, installed GitHub Apps that can change workflows, the GitHub Actions service, and actions used on the approved branch are part of the trust boundary. Review their access and code accordingly.

The controller approves a GitHub-reported push or manual dispatch on `main` or `research/packed-joint-threshold`. Both the original and rerun actors must be trusted. Each self-hosted job requests its repository label and a second label `research-run-<run_id>-<run_attempt>`. The guest receives an independent admission record from the host. Its root-installed job-start hook compares that record against GitHub's job variables and event payload, including the workflow path, commit, branch, actor, repository ID, run and attempt. A mismatch triggers immediate poweroff of that one disposable guest while the synchronous hook is still running. A fork that requests a self-hosted label may consume a slot; it cannot authorize its workflow steps. GitHub's runner can fetch action metadata before invoking this hook. Matrix jobs within the approved run share the same run label. The security boundary includes GitHub's fork policy and trusted writers. A job-start shell hook on its own does not turn arbitrary repository writers into trusted users. [GitHub job hooks](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/run-scripts) · [GitHub job variables](https://docs.github.com/en/actions/reference/workflows-and-actions/variables)

A job gets one JIT identity, a new native KVM guest, a fixed-size preallocated disk and a dedicated NAT bridge. The non-root `actions` user can use sudo and Docker **inside its own guest** to support the existing build and container jobs. The guest sees a raw job disk, a read-only bootstrap CD, its virtual NIC and a local console. The node's volume, host files, host Docker daemon and registration credentials stay on the host. Each job exits through guest poweroff. The controller destroys the transient domain and network and removes the disk and bootstrap ISO. A time limit and a per-slot UUID journal handle hung jobs and interrupted provisioning. Ordinary deletion releases the storage blocks; use encryption at rest if required. [GitHub ephemeral runners](https://docs.github.com/en/actions/reference/runners/self-hosted-runners#ephemeral-runners-for-autoscaling) · [Repository JIT API](https://docs.github.com/en/rest/actions/self-hosted-runners#create-configuration-for-a-just-in-time-runner-for-a-repository)

## Prepare the server

1. From the provider console, inspect the default IPv4 route, available RAM, CPU and storage. The node should already be healthy. The provider must permit hardware virtualization. Ubuntu must provide the system libvirt connection, KVM, IPv4 forwarding and standard libvirt network filters. The hypervisor, libvirt and the host administrator are trusted.

   ```sh
   uname -m
   cat /etc/os-release
   ls -l /dev/kvm
   ip -4 route get 1.1.1.1
   free -h
   nproc
   df -h /var/lib
   ```

2. Install the standard host packages. Review the pinned deployment checkout before copying these files. Run the following from this directory. Only the controller and its fixed configuration run with host administrative access. Project build scripts execute in guests.

   ```sh
   sudo apt-get update
   sudo apt-get install -y qemu-kvm qemu-utils libvirt-daemon-system libvirt-clients \
       nftables genisoimage iproute2 python3 curl gpgv ubuntu-cloudimage-keyring
   sudo systemctl enable --now libvirtd
   sudo install -d -m 0755 /opt/research-runners
   sudo install -m 0644 runner.py guest-start.sh guest-run.sh guest-gate.py guest-gate.sh research-job.service /opt/research-runners/
   sudo install -m 0644 research-runner@.service research-runner@.timer /etc/systemd/system/
   sudo install -d -m 0700 /etc/research-runners
   sudo install -d -m 0711 /var/lib/libvirt/images/research-runners
   sudo systemctl daemon-reload
   ```

3. Set the actual WAN interface in `/etc/research-runners/config.json`. The example queries the kernel in place. The node's existing public NAT address, a provider firewall's hairpin addresses, and any private infrastructure reachable at public IPs belong in `deny` as IPv4 CIDRs. The controller automatically blocks this host's local addresses, directly connected prefixes, RFC 1918, shared space, link-local/metadata and other special destinations. Reserve `192.168.251.0/24` and `192.168.252.0/24` for the two disposable networks. An overlapping host route stops provisioning. Keep provider IPv4 forwarding and libvirt NAT enabled.

   ```sh
   wan=$(ip -j -4 route get 1.1.1.1 | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["dev"])')
   sudo install -m 0600 /dev/null /etc/research-runners/config.json
   sudo tee /etc/research-runners/config.json >/dev/null <<JSON
   {"wan":"$wan","deny":[],"trusted_writers":["insomp"],"memory_mib":6144,"vcpus":2,"disk_gib":64,"reserve_ram_mib":2048,"reserve_disk_gib":16,"deadline_minutes":235}
   JSON
   sudoedit /etc/research-runners/config.json
   sudo python3 /opt/research-runners/runner.py doctor
   sudo python3 /opt/research-runners/runner.py assets
   ```

   The example needs at least 8 GiB of **available** RAM and 81 GiB of free disk to start one guest. Set the reserves to leave capacity for the node and its storage growth. The scheduler serializes allocation checks across the slots. Both may run when capacity permits; otherwise the other timer retries. Increase the guest size for builds that need it. The assets command verifies Canonical's signed checksum list with Ubuntu's packaged cloud-image keyring, then checks the runner archive against the SHA-256 published for its GitHub release. The host stores these public assets once. Drain the timers before refreshing them. [Ubuntu cloud releases](https://cloud-images.ubuntu.com/releases/noble/release/) · [GitHub release digests](https://docs.github.com/en/rest/releases/assets#get-a-release-asset)

   The controller atomically installs only the `inet research_runner_guard` nftables table before starting a network. Keep libvirt's default QEMU AppArmor/DAC isolation enabled. Guest egress uses the configured WAN and allows TCP 80/443 plus DNS to 1.1.1.1 or 1.0.0.1. Guest-to-host input, IPv6 and new forwarded inbound traffic are dropped. The libvirt interfaces use the standard `clean-traffic` anti-spoofing filter. The node's bridge and published ports have their own rules. Existing UFW, Docker or provider policies can further restrict outbound access. Resolve any such conflict for these specific bridges without changing policy for the node. Drain guests before reloading firewall rules, changing WAN or network ownership, or performing host maintenance. The controller detects disappearance or alteration of its firewall and shuts down its guest. [Ubuntu libvirt](https://ubuntu.com/server/docs/how-to/virtualisation/libvirt/) · [libvirt network filters](https://libvirt.org/formatnwfilter.html)

## Repository admission

Use the owner's existing GitHub CLI session on the console to inspect repository IDs, permissions and fork settings. Add a trusted collaborator's **login** to `trusted_writers` after review if that collaborator can write to these repositories or trigger the jobs. The initial policy trusts `insomp`. The controller only reads repository settings.

```sh
for slot in libsparkpq firopq; do
    gh api "repos/insomp/$slot" --jq '{id,full_name,visibility}'
    gh api --paginate "repos/insomp/$slot/collaborators?affiliation=all&per_page=100" \
        --jq '.[] | select(.permissions.push or .permissions.maintain or .permissions.admin) | .login'
    gh api "repos/insomp/$slot/actions/permissions/fork-pr-workflows-private-repos" \
        --jq '{run_workflows_from_fork_pull_requests,send_write_tokens_to_workflows,send_secrets_and_variables}'
done
```

Both disabled fork workflows and hosted read-only fork workflows are supported. If fork workflows run, `send_write_tokens_to_workflows` and `send_secrets_and_variables` must both be `false`. Leave an existing safe policy in place. An owner who wants hosted fork PR checks with manual approval can explicitly enable that policy for one repository:

```sh
gh api -X PUT repos/insomp/firopq/actions/permissions/fork-pr-workflows-private-repos \
    -F run_workflows_from_fork_pull_requests=true -F send_write_tokens_to_workflows=false \
    -F send_secrets_and_variables=false -F require_approval_for_fork_pr_workflows=true
```

Apply changes per repository only when needed. Pull requests retain their ordinary GitHub-hosted routes; the controller never provisions a guest *for* a pull request. [GitHub fork workflow settings](https://docs.github.com/en/rest/actions/permissions#get-private-repo-fork-pr-workflow-settings-for-a-repository)

## Credentials and startup

Create a separate expiring fine-grained token for each existing private repository with repository **Administration (write)**, **Actions (read)** and **Metadata (read)**. Use a trusted console and avoid shell tracing. The credential command prompts without echo and stores the value in an owner-only file. A secret manager can rotate an equivalent GitHub App installation token by atomically replacing the root-owned mode-0600 token file. Only the single-job JIT configuration travels to the guest.

```sh
for slot in libsparkpq firopq; do
    sudo python3 /opt/research-runners/runner.py credential "$slot"
    sudo python3 /opt/research-runners/runner.py preflight "$slot"
done
sudo systemctl enable --now research-runner@libsparkpq.timer research-runner@firopq.timer
```

For an attended single job using an existing authorized `gh` session, leave the timer for that slot stopped, queue an approved private repository job, then run the controller with a pipe. The token stays out of shell arguments, history and guest files. The timer uses the protected file method.

```sh
sudo -v
gh auth token --hostname github.com | sudo -n python3 /opt/research-runners/runner.py once firopq --token-stdin
```

Set the `RESEARCH_RUNNER_ENABLED` repository variable to the literal `true` for the repository being tested, then dispatch its research workflow on the approved branch. Select a workflow present on that exact ref; branch contents and tests can differ. For example, run `gh variable set RESEARCH_RUNNER_ENABLED --body true -R insomp/firopq` and `gh workflow run build.yml -R insomp/firopq --ref research/packed-joint-threshold`. For the library, use `-R insomp/libsparkpq` and `funded-threshold.yml` on the research branch, or a dispatchable workflow present on `main` with `--ref main`. Confirm the named private job ran on the expected label, a guest existed during the job, and the node's tip and wallet checks remain healthy. A timer may wait up to roughly 75 seconds between queue checks, plus guest package installation. Linux jobs are the scope of these runners. The public fallback stays available during the cutover.

```sh
sudo systemctl list-timers 'research-runner@*'
sudo journalctl -u 'research-runner@*' --since today
sudo virsh -c qemu:///system list
sudo nft list table inet research_runner_guard
```

GitHub records which runner handled each job. The host keeps a root-only launch receipt under `/var/lib/research-runners/launch-receipts` with the runner ID, runner name, repository and run attempt. Setup matches those values to the completed job when verifying deployment. The guest has no access to these receipts. Job logs and uploaded artifacts live in the private Actions run. The hypervisor journal records guest starts, stops and controller failures. For early boot diagnostics during an active guest, use `sudo virsh console research-firopq` (or `research-libsparkpq`), then leave with Ctrl+]. Per-job guest diagnostics disappear on disk cleanup. Keep tokens, bootstrap media and guest disks out of host backups and incident uploads.

## Drain and rollback

Disable the two timers first. This lets active jobs finish. Wait for both service units to leave their active/activating states, then verify that the named guests have exited. Run cleanup after an interrupted host or controller. It targets each slot's recorded UUID and private runner ID.

```sh
sudo systemctl disable --now research-runner@firopq.timer research-runner@libsparkpq.timer
systemctl list-units --all 'research-runner@*.service'
sudo virsh -c qemu:///system list
sudo python3 /opt/research-runners/runner.py cleanup firopq
sudo python3 /opt/research-runners/runner.py cleanup libsparkpq
```

Emergency shutdown of an active slot uses `sudo systemctl stop research-runner@firopq.service` or the corresponding library unit. This cancels that guest's work. Set each repository's `RESEARCH_RUNNER_ENABLED` variable to `false` for subsequent hosted Linux jobs. After both guests are gone, the administrator can remove the dedicated firewall table with `sudo nft delete table inet research_runner_guard` and revoke the controller tokens. Do not use a global firewall flush.
