#!/usr/bin/env python3
"""Manage one disposable, repository-scoped Linux VM per trusted Actions job."""
import argparse
import base64
import contextlib
import fcntl
import grp
import getpass
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener
import uuid
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
ETC = Path("/etc/research-runners")
STORE = Path("/var/lib/libvirt/images/research-runners")
RUNTIME = Path("/run/research-runners")
LAUNCH_RECEIPTS = Path("/var/lib/research-runners/launch-receipts")
PRIMARY_LABEL = "firopq-kvm-primary"
RECEIPT_RETENTION = 30 * 24 * 60 * 60
REPO_IDS = {"firopq":1486923000, "libsparkpq":1486893129}
GIB = 1024 ** 3
SLOTS = {"firopq": ("rr-firo", "192.168.251", "52:54:00:29:ab:11"),
         "libsparkpq": ("rr-spark", "192.168.252", "52:54:00:29:ab:12")}
DENY = ("0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
        "169.254.0.0/16", "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24",
        "192.88.99.0/24", "192.168.0.0/16", "198.18.0.0/15", "198.51.100.0/24",
        "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4")


def require(ok, message):
    if not ok:
        raise ValueError(message)

def run(argv, **kwargs):
    return subprocess.run([str(arg) for arg in argv], check=True, **kwargs)

def output(*args):
    return run(args, stdout=subprocess.PIPE, text=True).stdout.strip()

def virsh(*args):
    return output("virsh", "-c", "qemu:///system", *args)

def private_file(path):
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o077,
            f"{path} must be a root-owned private regular file")
    return path.read_text().strip()

def config():
    settings = json.loads(private_file(ETC / "config.json"))
    iface = settings["wan"]
    require(re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", iface) and iface not in ("lo", *(x[0] for x in SLOTS.values())),
            "invalid WAN interface name")
    require((Path("/sys/class/net") / iface).exists(), "WAN interface does not exist")
    for name, least, most in (("memory_mib", 2048, 131072), ("vcpus", 1, 64), ("disk_gib", 16, 1024),
                              ("reserve_ram_mib", 512, 131072), ("reserve_disk_gib", 2, 2048),
                              ("deadline_minutes", 15, 260)):
        require(type(settings.get(name)) is int and least <= settings[name] <= most, f"invalid {name}")
    trusted=settings.get("trusted_writers",["insomp"])
    require(isinstance(trusted,list) and "insomp" in trusted and
            all(isinstance(login,str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,38}(?:\[bot\])?",login) for login in trusted),
            "trusted_writers must list reviewed GitHub logins in lowercase")
    settings["trusted_writers"]=set(trusted)
    settings["deny"] = [str(ipaddress.IPv4Network(net)) for net in settings.get("deny", [])]
    return settings

def firewall(cfg):
    bridges = ', '.join('"'+x[0]+'"' for x in SLOTS.values())
    denied = ', '.join(map(str, ipaddress.collapse_addresses(ipaddress.ip_network(x) for x in (*DENY, *cfg["deny"]))))
    inputs = ''.join(f'  iifname "{br}" ip saddr != {net}.10 drop\n' for br,net,_ in SLOTS.values())
    # Forward filtering after dstnat sees the actual destination. The earlier
    # prerouting check also rejects connections to this host's own public IPs.
    return f'''table inet research_runner_guard {{
 set guests {{ type ifname; elements = {{ {bridges} }} }}
 set denied {{ type ipv4_addr; flags interval; elements = {{ {denied} }} }}
 chain pre {{ type filter hook prerouting priority -110; policy accept;
  iifname @guests fib daddr type local drop
 }}
 chain host {{ type filter hook input priority -110; policy accept;
  iifname @guests drop
 }}
 chain transit {{ type filter hook forward priority -5; policy accept;
{inputs}  iifname @guests meta nfproto != ipv4 drop
  iifname @guests ip daddr @denied drop
  iifname @guests oifname != "{cfg["wan"]}" drop
  iifname @guests ip daddr {{ 1.1.1.1, 1.0.0.1 }} udp dport 53 accept
  iifname @guests ip daddr {{ 1.1.1.1, 1.0.0.1 }} tcp dport 53 accept
  iifname @guests tcp dport {{ 80, 443 }} accept
  iifname @guests drop
  oifname @guests ct state {{ established, related }} accept
  oifname @guests drop
 }}
}}
'''

def nft_view():
    p = subprocess.run(["nft", "list", "table", "inet", "research_runner_guard"],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    return p.stdout if p.returncode == 0 else ""

def apply_guard(cfg):
    # Only replace this deployment's named table in one atomic nft transaction.
    old = nft_view()
    attached = [r["dst"] for r in json.loads(output("ip","-j","-4","route","list","scope","link"))
                if r.get("dst","default") != "default"]
    table = firewall(dict(cfg,deny=cfg["deny"]+attached))
    # A second guest on the other bridge must not replace the first guest's
    # identical live table (kernel set iteration order may change on replacement).
    cache=RUNTIME/"guard.json"
    policy=hashlib.sha256(table.encode()).hexdigest()
    if old and cache.exists():
        memo=json.loads(private_file(cache))
        if memo.get("policy")==policy and memo.get("live")==old:return old
    plan = ("delete table inet research_runner_guard\n" if old else "") + table
    run(["nft","--check","-f","-"], input=plan, text=True)
    run(["nft","-f","-"], input=plan, text=True)
    expected = nft_view()
    require(bool(expected), "runner firewall unavailable")
    journal(cache,{"policy":policy,"live":expected})
    return expected

def repo(slot):
    return f"insomp/{slot}"

def allow_repo(slot, info):
    return (info.get("id") == REPO_IDS[slot] and info.get("full_name") == repo(slot) and info.get("private") is True and
            info.get("visibility") == "private" and info.get("fork") is False and
            info.get("archived") is False)

def ticket_for(slot, record, trusted):
    head = record.get("head_repository") or {}
    actor = (record.get("actor") or {}).get("login", "")
    triggering = (record.get("triggering_actor") or {}).get("login", actor)
    event = record.get("event")
    branch = record.get("head_branch")
    if not (event in ("push", "workflow_dispatch", "pull_request")
            and isinstance(branch, str) and branch
            and head.get("id") == REPO_IDS[slot] and head.get("full_name") == repo(slot)
            and actor.lower() in trusted and triggering.lower() in trusted
            and type(record.get("id")) is int and record["id"] > 0
            and type(record.get("run_attempt")) is int and record["run_attempt"] > 0
            and re.fullmatch(r"[a-f0-9]{40}", record.get("head_sha", ""))
            and re.fullmatch(r"\.github/workflows/[^/\x00-\x1f\x7f]+\.ya?ml", record.get("path", ""))):
        return None
    ticket = {"id": record["id"], "attempt": record["run_attempt"], "sha": record["head_sha"],
              "path": record["path"], "event": event, "actor": actor, "branch": branch,
              "repository": repo(slot), "repository_id": REPO_IDS[slot]}
    if event == "pull_request":
        # GitHub's run SHA is the head commit. The guest independently receives
        # the event head SHA and the synthetic merge ref used by checkout.
        matches = []
        for pr in record.get("pull_requests") or []:
            pr_head, pr_base = pr.get("head") or {}, pr.get("base") or {}
            if (type(pr.get("number")) is int and pr["number"] > 0
                    and (pr_head.get("repo") or {}).get("id") == REPO_IDS[slot]
                    and (pr_base.get("repo") or {}).get("id") == REPO_IDS[slot]
                    and pr_head.get("sha") == ticket["sha"] and pr_head.get("ref") == branch
                    and isinstance(pr_base.get("ref"), str) and pr_base["ref"]):
                matches.append({"number": pr["number"], "base": pr_base["ref"]})
        if len(matches) != 1:
            return None
        ticket["pull_request"] = matches[0]
    return ticket

def run_label(ticket):
    return f"research-run-{ticket['id']}-{ticket['attempt']}"

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("unexpected GitHub API redirect")

class GitHub:
    def __init__(self, slot, token=None):
        self.base = "https://api.github.com/repos/" + repo(slot)
        self.token = token or private_file(ETC / (slot + ".token"))
        self.client = build_opener(NoRedirect)
    def api(self, path="", method="GET", body=None):
        data = None if body is None else json.dumps(body).encode()
        req = Request(self.base + path, method=method, data=data, headers={
            "Authorization":"Bearer "+self.token, "Accept":"application/vnd.github+json",
            "X-GitHub-Api-Version":"2022-11-28","Content-Type":"application/json",
            "User-Agent":"research-guest-controller"})
        with self.client.open(req, timeout=30) as response:
            data = response.read()
        return json.loads(data) if data else None
    def pages(self,path,key):
        for pg in range(1,101):
            side = "&" if "?" in path else "?"
            records = self.api(f"{path}{side}per_page=100&page={pg}")[key]
            yield from records
            if len(records) < 100: return
        raise ValueError("private queue exceeds configured pagination limit")
    def check_access(self,trusted):
        forks=self.api("/actions/permissions/fork-pr-workflows-private-repos")
        enabled=forks.get("run_workflows_from_fork_pull_requests")
        require(enabled is False or (enabled is True and forks.get("send_write_tokens_to_workflows") is False
                and forks.get("send_secrets_and_variables") is False),
                "private fork workflows require read-only tokens and no secrets/variables")
        for page in range(1,101):
            people=self.api(f"/collaborators?affiliation=all&per_page=100&page={page}")
            require(isinstance(people,list),"cannot verify repository permissions")
            for person in people:
                rights=person.get("permissions")
                require(isinstance(rights,dict) and isinstance(rights.get("push"),bool),
                        "missing collaborator permission information")
                if any(rights.get(right) for right in ("push","maintain","admin")):
                    require(person["login"].lower() in trusted,
                            "review repository writers and add trusted logins to trusted_writers")
            if len(people)<100:return
        raise ValueError("cannot verify every repository writer")
    def waiting(self, slot, trusted):
        for state in ("queued","in_progress"):
            for item in self.pages(f"/actions/runs?status={state}", "workflow_runs"):
                ticket=ticket_for(slot,item,trusted)
                if not ticket:continue
                jobs=self.pages(f"/actions/runs/{ticket['id']}/attempts/{ticket['attempt']}/jobs","jobs")
                required = {"self-hosted", "linux", "x64", slot+"-research-linux", PRIMARY_LABEL, run_label(ticket)}
                if any(j.get("status") == "queued" and
                       {label.lower() for label in j.get("labels", [])} == required for j in jobs):
                    return ticket
        return None

def network_xml(slot, ident, cfg):
    br, net, _ = SLOTS[slot]
    return f"""<network><name>research-{slot}</name><uuid>{ident}</uuid>
<forward mode='nat' dev='{cfg["wan"]}'/><bridge name='{br}' stp='off' delay='0'/>
<dns enable='no'/><ip address='{net}.1' prefix='24'/></network>"""

def guest_xml(slot, ident, cfg, directory):
    br, net, mac = SLOTS[slot]
    return f"""<domain type='kvm'><name>research-{slot}</name><uuid>{ident}</uuid>
<memory unit='MiB'>{cfg["memory_mib"]}</memory><memoryBacking><allocation mode='immediate'/></memoryBacking>
<vcpu>{cfg["vcpus"]}</vcpu><cputune><shares>256</shares></cputune>
<os><type arch='x86_64' machine='q35'>hvm</type><boot dev='hd'/></os>
<features><acpi/><apic/></features><cpu mode='host-model'/><clock offset='utc'/>
<on_poweroff>destroy</on_poweroff><on_reboot>destroy</on_reboot><on_crash>destroy</on_crash>
<devices>
<disk type='file' device='disk'><driver name='qemu' type='raw' cache='none' discard='ignore'/><source file='{directory}/guest.raw'/><target dev='vda' bus='virtio'/></disk>
<disk type='file' device='cdrom'><driver name='qemu' type='raw'/><source file='{directory}/seed.iso'/><target dev='sda' bus='sata'/><readonly/></disk>
<interface type='network'><mac address='{mac}'/><source network='research-{slot}'/><model type='virtio'/>
<filterref filter='clean-traffic'><parameter name='IP' value='{net}.10'/></filterref></interface>
<serial type='pty'><target port='0'/></serial><console type='pty'><target type='serial' port='0'/></console>
<memballoon model='none'/><rng model='virtio'><backend model='random'>/dev/urandom</backend></rng>
</devices></domain>"""

def nocloud(slot, ident, dest, ticket):
    _, net, mac = SLOTS[slot]
    def file(target, source, mode):
        return {"path":target, "permissions":mode, "encoding":"b64",
                "content":base64.b64encode((HERE/source).read_bytes()).decode()}
    user = {"users":[], "ssh_pwauth":False, "disable_root":True, "growpart":{"mode":"auto","devices":["/"]},
            "resize_rootfs":True, "write_files":[
                file("/usr/local/sbin/research-job-bootstrap","guest-start.sh","0755"),
                {"path":"/etc/research-admission.json","permissions":"0444","content":json.dumps(ticket)},
                file("/usr/local/lib/research-guest-gate.py","guest-gate.py","0555"),
                file("/usr/local/bin/research-guest-gate.sh","guest-gate.sh","0555"),
                file("/usr/local/bin/research-guest-run","guest-run.sh","0755"),
                file("/etc/systemd/system/research-job.service","research-job.service","0644")],
            "runcmd":[["/bin/bash","-c","/usr/local/sbin/research-job-bootstrap || { systemctl --no-block poweroff; exit 1; }"]]}
    (dest/"user-data").write_text("#cloud-config\n"+json.dumps(user))
    (dest/"meta-data").write_text(json.dumps({"instance-id":str(ident),"local-hostname":"research-"+slot}))
    (dest/"network-config").write_text(json.dumps({"version":2,"ethernets":{"wan":{
        "match":{"macaddress":mac}, "dhcp4":False,"dhcp6":False,"accept-ra":False,
        "addresses":[net+".10/24"], "routes":[{"to":"0.0.0.0/0","via":net+".1"}],
        "nameservers":{"addresses":["1.1.1.1","1.0.0.1"]}}}}))

def host_checks(cfg):
    osrelease = platform.freedesktop_os_release()
    require(osrelease["ID"]=="ubuntu" and osrelease["VERSION_ID"] in ("22.04","24.04") and
            platform.machine()=="x86_64", "requires Ubuntu 22.04/24.04 x86-64")
    for name in ("virsh","qemu-img","nft","genisoimage","fallocate","ip","curl","gpgv"):
        require(shutil.which(name), f"missing command {name}")
    require(Path("/dev/kvm").is_char_device() and
            ET.fromstring(virsh("capabilities")).find(".//guest/arch/domain[@type='kvm']") is not None,
            "KVM acceleration unavailable")
    require(Path("/proc/sys/net/ipv4/ip_forward").read_text().strip()=="1","IPv4 forwarding disabled")
    virsh("nwfilter-dumpxml","clean-traffic")
    route = json.loads(output("ip","-j","-4","route","get","1.1.1.1"))
    require(route and route[0]["dev"]==cfg["wan"],"configured WAN is not the public routing interface")

def budget(cfg):
    ram = next(int(x.split()[1])//1024 for x in Path("/proc/meminfo").read_text().splitlines()
               if x.startswith("MemAvailable:"))
    require(ram >= cfg["memory_mib"]+cfg["reserve_ram_mib"],"insufficient available RAM and node reserve")
    require(shutil.disk_usage(STORE).free >= (cfg["disk_gib"]+cfg["reserve_disk_gib"]+1)*GIB,
            "insufficient free disk for preallocated guest and node reserve")

def safe_tree(path, mode=0o700):
    path.mkdir(mode=mode, parents=True, exist_ok=True)
    s=path.lstat()
    require(stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not s.st_mode & 0o022,
            f"unsafe directory permissions: {path}")

@contextlib.contextmanager
def lock(name, blocking=False):
    safe_tree(RUNTIME)
    with (RUNTIME/name).open("a") as fd:
        try: fcntl.flock(fd,fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        yield True

def reap(slot, gh):
    job=STORE/slot
    if not job.exists():return
    safe_tree(job)
    state=job/"state.json"
    if state.exists():
        ids=json.loads(private_file(state))
        uid=str(uuid.UUID(ids["uuid"]))
        if uid in virsh("list","--uuid").splitlines():
            virsh("destroy",uid)
        if uid in virsh("net-list","--uuid").splitlines():
            virsh("net-destroy",uid)
        # Stop the guest and release its maximum disk reservation even if the
        # GitHub API is temporarily unavailable. The tiny journal permits retry.
        for name in ("guest.raw","seed.iso"):
            (job/name).unlink(missing_ok=True)
        rid=ids.get("runner")
        if rid:
            try: gh.api("/actions/runners/"+str(int(rid)),"DELETE")
            except HTTPError as exc:
                if exc.code!=404: raise
    shutil.rmtree(job)

def journal(path, data):
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)

def record_launch(slot, ticket, registration, expected_name):
    runner_id = registration["id"]
    require(type(runner_id) is int and runner_id > 0 and registration["name"] == expected_name,
            "GitHub JIT registration does not match the launched runner")
    receipt = {"repository": repo(slot), "run_id": ticket["id"], "run_attempt": ticket["attempt"],
               "runner_id": runner_id, "runner_name": expected_name}
    safe_tree(LAUNCH_RECEIPTS.parent)
    safe_tree(LAUNCH_RECEIPTS)
    require(stat.S_IMODE(LAUNCH_RECEIPTS.lstat().st_mode) == 0o700, "launch receipts must be private")
    # Either a complete receipt appears under its registration ID or nothing does.
    # Different jobs in the same workflow attempt each have their own registration.
    path = LAUNCH_RECEIPTS / f"{slot}-{runner_id}.json"
    with tempfile.NamedTemporaryFile(mode="w", dir=LAUNCH_RECEIPTS, prefix=".launch-") as tmp:
        json.dump(receipt, tmp)
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            require(json.loads(private_file(path)) == receipt, "conflicting local runner launch receipt")
        directory = os.open(LAUNCH_RECEIPTS, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    # Even the longest permitted guest and setup verification window fit within a day.
    cutoff = time.time() - RECEIPT_RETENTION
    for old in LAUNCH_RECEIPTS.iterdir():
        if old.name.startswith(".launch-") or re.fullmatch(r"(?:firopq|libsparkpq)-[0-9]+\.json", old.name):
            with contextlib.suppress(FileNotFoundError):
                if old.lstat().st_mtime < cutoff:
                    old.unlink()

def ensure_unused(slot):
    bridge,net,_=SLOTS[slot]
    require(not (Path("/sys/class/net")/bridge).exists(),"runner bridge name in use")
    subnet=ipaddress.ip_network(net+".0/24")
    for route in json.loads(output("ip","-j","-4","route","list","table","all")):
        prefix=route.get("dst","default")
        if prefix!="default":
            require(not subnet.overlaps(ipaddress.ip_network(prefix,strict=False)),"runner subnet overlaps a host route")

def once(slot, cfg, token=None):
    safe_tree(STORE,0o711)
    safe_tree(STORE/"base",0o700)
    for name in ("ubuntu.img","runner.tgz"):
        asset=STORE/"base"/name
        require(asset.is_file() and asset.stat().st_uid==0 and not asset.stat().st_mode & 0o022,
                "install the verified image and runner assets first")
    gh=GitHub(slot,token)
    with lock(slot) as acquired:
        if not acquired:return
        reap(slot,gh)
        require(allow_repo(slot,gh.api()),"requires the fixed private project repository")
        gh.check_access(cfg["trusted_writers"])
        ticket=gh.waiting(slot,cfg["trusted_writers"])
        if not ticket:return
        host_checks(cfg)
        job=STORE/slot
        uid=str(uuid.uuid4())
        with lock("allocation",blocking=True):
            budget(cfg);ensure_unused(slot)
            guard=apply_guard(cfg)
            job.mkdir(mode=0o710)
            guest_gid=grp.getgrnam("libvirt-qemu").gr_gid
            os.chown(job,-1,guest_gid); job.chmod(0o710)
            state={"uuid":uid}
            journal(job/"state.json",state)
            try:
                # Reserve real blocks; sparse disks could otherwise exhaust the node's filesystem.
                run(["qemu-img","convert","-f","qcow2","-O","raw",STORE/"base/ubuntu.img",job/"guest.raw"])
                run(["fallocate","-l",str(cfg["disk_gib"]*GIB),job/"guest.raw"])
                netxml=job/"network.xml";netxml.write_text(network_xml(slot,uid,cfg))
                virsh("net-create",netxml)
                result=gh.api("/actions/runners/generate-jitconfig","POST",{
                    "name":slot+"-"+uid,"runner_group_id":1,
                    "labels":["self-hosted","Linux","X64",slot+"-research-linux",PRIMARY_LABEL,run_label(ticket)],"work_folder":"_work"})
                state["runner"]=int(result["runner"]["id"]);journal(job/"state.json",state)
                with tempfile.TemporaryDirectory(dir=RUNTIME) as tmp:
                    seed=Path(tmp)
                    nocloud(slot,uid,seed,ticket)
                    (seed/"jit").write_text(result["encoded_jit_config"])
                    run(["genisoimage","-quiet","-R","-J","-V","cidata","-o",job/"seed.iso","-graft-points",
                         *[f"{n}={seed/n}" for n in ("jit","meta-data","user-data","network-config")],
                         "runner.tgz="+str(STORE/"base/runner.tgz")])
                for filename,mode in (("seed.iso",0o640),("guest.raw",0o660)):
                    os.chown(job/filename,-1,guest_gid); (job/filename).chmod(mode)
                domain=job/"domain.xml";domain.write_text(guest_xml(slot,uid,cfg,job))
                virsh("create",domain)
                record_launch(slot,ticket,result["runner"],slot+"-"+uid)
            except BaseException:
                reap(slot,gh)
                raise
        try:
            print(f"{slot}: started one disposable private runner",flush=True)
            end=time.monotonic()+cfg["deadline_minutes"]*60
            next_visibility_check=time.monotonic()+60
            while uid in virsh("list","--uuid").splitlines():
                require(time.monotonic()<end,"runner exceeded its guest lifetime")
                require(nft_view()==guard,"runner firewall changed")
                if time.monotonic()>=next_visibility_check:
                    require(allow_repo(slot,gh.api()),"registered repository visibility or identity changed")
                    next_visibility_check=time.monotonic()+60
                time.sleep(10)
        finally:
            reap(slot,gh)
        print(f"{slot}: guest and job disk removed",flush=True)

def assets():
    safe_tree(STORE,0o711)
    store=STORE/"base";safe_tree(store)
    cloud="https://cloud-images.ubuntu.com/releases/noble/release/"
    image="ubuntu-24.04-server-cloudimg-amd64.img"
    def fetch(url,path):
        run(["curl","--fail","--silent","--show-error","--location","--proto","=https","--proto-redir","=https",
             "--retry","3","--output",path,url])
    # The host never mounts or extracts a guest disk. Verify both artifacts before swap.
    with tempfile.TemporaryDirectory(dir=store) as temp:
        temp=Path(temp)
        for f in ("SHA256SUMS","SHA256SUMS.gpg"):fetch(cloud+f,temp/f)
        run(["gpgv","--keyring","/usr/share/keyrings/ubuntu-cloudimage-keyring.gpg",temp/"SHA256SUMS.gpg",temp/"SHA256SUMS"])
        expected=[line[:64] for line in (temp/"SHA256SUMS").read_text().splitlines()
                  if line[64:].strip().lstrip("*")==image]
        require(len(expected)==1 and re.fullmatch("[a-f0-9]{64}",expected[0]),"missing Ubuntu SHA256")
        fetch(cloud+image,temp/image)
        fetch("https://api.github.com/repos/actions/runner/releases/latest",temp/"release.json")
        release=json.loads((temp/"release.json").read_text())
        version=release["tag_name"];require(re.fullmatch(r"v\d+\.\d+\.\d+",version),"unknown runner release")
        name="actions-runner-linux-x64-"+version[1:]+".tar.gz"
        items=[a for a in release["assets"] if a["name"]==name]
        require(len(items)==1 and re.fullmatch("sha256:[a-f0-9]{64}",items[0].get("digest") or ""),"missing runner SHA256")
        fetch("https://github.com/actions/runner/releases/download/"+version+"/"+name,temp/"runner.tgz")
        for src, required in ((temp/image,expected[0]),(temp/"runner.tgz",items[0]["digest"][7:])):
            sha=hashlib.sha256()
            with src.open("rb") as stream:
                for block in iter(lambda:stream.read(1024**2),b""):sha.update(block)
            require(sha.hexdigest()==required,"downloaded archive SHA256 mismatch")
        # Reject images with unexpected external backing files.
        info=json.loads(output("qemu-img","info","-f","qcow2","--output=json",temp/image))
        require(info["format"]=="qcow2" and not info.get("backing-filename"),"unexpected base image")
        (temp/image).replace(store/"ubuntu.img");(temp/"runner.tgz").replace(store/"runner.tgz")
        print("Verified Ubuntu Noble image and Actions runner "+version)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    subs=p.add_subparsers(dest="command",required=True)
    subs.add_parser("assets");subs.add_parser("doctor")
    subs.add_parser("credential").add_argument("slot",choices=SLOTS)
    for name in ("preflight","once","cleanup"):
        command=subs.add_parser(name)
        command.add_argument("slot",choices=SLOTS)
        command.add_argument("--token-stdin", action="store_true",help="read an authenticated gh token from a pipe")
    args=p.parse_args();require(os.geteuid()==0,"run on the operator's hypervisor console as root")
    os.umask(0o077)
    if args.command=="credential":
        safe_tree(ETC)
        value=getpass.getpass(f"Private {repo(args.slot)} API token: ")
        require(value and not any(c.isspace() for c in value),"invalid token")
        with tempfile.NamedTemporaryFile(mode="w",dir=ETC,delete=False) as tmp:
            tmp.write(value)
        Path(tmp.name).replace(ETC/(args.slot+".token"));return
    token=None
    if getattr(args,"token_stdin",False):
        require(not sys.stdin.isatty(),"pipe the authenticated gh token")
        token=sys.stdin.readline(4096).strip()
        require(token and not any(c.isspace() for c in token),"invalid token on stdin")
    if args.command=="assets":
        assets();return
    cfg=config()
    if args.command=="doctor":
        host_checks(cfg);safe_tree(STORE,0o711);budget(cfg)
        print("Supported host, KVM, libvirt, WAN and resource reserve verified");return
    if args.command=="once":
        def stopping(signum,frame): raise InterruptedError("runner controller stopping")
        signal.signal(signal.SIGTERM,stopping)
        once(args.slot,cfg,token);return
    gh=GitHub(args.slot,token)
    if args.command=="preflight":
        require(allow_repo(args.slot,gh.api()),"repository name, ID or private status does not match")
        gh.check_access(cfg["trusted_writers"])
        gh.api("/actions/runners?per_page=1")
        print(f"{args.slot}: private project, fork policy and trusted writers verified")
    else:
        with lock(args.slot) as acquired:
            require(acquired,"current job is active; drain it first")
            reap(args.slot,gh)

if __name__=="__main__":
    try:main()
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        # API request headers, bodies and JIT data never enter diagnostics.
        raise SystemExit(str(exc))
