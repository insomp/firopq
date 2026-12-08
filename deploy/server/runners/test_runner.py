#!/usr/bin/env python3
import json
import importlib.util
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, nullcontext
import tempfile
import unittest
from pathlib import Path
from itertools import product
from unittest import mock
import xml.etree.ElementTree as ET
import runner as r

SLOT="firopq"
RESEARCH="research/packed-joint-threshold"
CFG={"wan":"enp1s0","deny":["203.0.113.19/32"],"disk_gib":36,"memory_mib":4096,"vcpus":2}
INFO={"id":1486923000,"full_name":r.repo(SLOT),"private":True,"visibility":"private","fork":False,"archived":False}
RUN={"head_repository":{"id":1486923000,"full_name":r.repo(SLOT)},"head_branch":RESEARCH,
     "event":"push","id":451,"run_attempt":1,"actor":{"login":"insomp"},"head_sha":"ab"*20,
     "path":".github/workflows/build.yml"}
TRUSTED={"insomp","cowriter"}
TICKET=r.ticket_for(SLOT,RUN,TRUSTED)
spec=importlib.util.spec_from_file_location("gate",Path(__file__).with_name("guest-gate.py"))
gate=importlib.util.module_from_spec(spec);spec.loader.exec_module(gate)

class RunnerTests(unittest.TestCase):
    def test_repo_and_queue(self):
        self.assertTrue(r.allow_repo(SLOT,INFO))
        for edit in (dict(private=False), dict(visibility="public"), dict(fork=True),
                     dict(id=100),dict(full_name="another/firopq"),dict(full_name=r.repo("libsparkpq"))):
            self.assertFalse(r.allow_repo(SLOT,INFO|edit))
        for event in ("pull_request","pull_request_target","workflow_run","schedule"):
            self.assertFalse(r.ticket_for(SLOT,RUN|{"event":event},TRUSTED))
        self.assertTrue(r.ticket_for(SLOT,RUN|{"head_branch":"main"},TRUSTED))
        for other in ("dev", "main-test", "v1.2.3", "research/other", "topic/parts/three"):
            self.assertTrue(r.ticket_for(SLOT, RUN | {"head_branch": other}, TRUSTED))
        for missing in (None, "", False):
            self.assertFalse(r.ticket_for(SLOT, RUN | {"head_branch": missing}, TRUSTED))
        self.assertFalse(r.ticket_for(SLOT,RUN|{"head_repository":{"id":123,"full_name":"insomp/firopq"}},TRUSTED))
        self.assertTrue(r.ticket_for(SLOT,RUN|{"event":"workflow_dispatch"},TRUSTED))
        gh=r.GitHub.__new__(r.GitHub)
        def test(job, entry):
            def pages(url,key):
                return [job] if key=="jobs" else [entry]
            with mock.patch.object(gh,"pages",side_effect=pages):return gh.waiting(SLOT,TRUSTED)
        job={"status":"queued","labels":["self-hosted","Linux","X64","firopq-research-linux","firopq-kvm-primary","research-run-451-1"]}
        self.assertTrue(test(job,RUN))
        self.assertFalse(test(job | {"labels": job["labels"] + ["windows"]}, RUN))
        self.assertTrue(test(job,RUN|{"head_branch":"main"}))
        self.assertTrue(test(job,RUN|{"head_branch":"test"}))
        self.assertFalse(test(job|{"labels":["libsparkpq-research-linux"]},RUN))
        self.assertFalse(test(job|{"status":"in_progress"},RUN))
        self.assertFalse(test(job|{"labels":["firopq-research-linux","research-run-451-1"]},RUN))
        self.assertFalse(test(job,RUN|{"event":"pull_request"}))
        self.assertFalse(test(job|{"labels":["firopq-research-linux","research-run-452-1"]},RUN))
        self.assertFalse(r.ticket_for(SLOT,RUN|{"triggering_actor":{"login":"stranger"}},TRUSTED))
        def rights(login,push):return {"login":login,"permissions":{"push":push}}
        def access(forks,collabs,**options):
            with mock.patch.object(gh,"api",side_effect=[{"run_workflows_from_fork_pull_requests":forks,**options},collabs]):
                gh.check_access(TRUSTED)
        access(False,[rights("insomp",True),rights("cowriter", True),rights("reader",False)])
        with self.assertRaises(ValueError):access(False,[rights("stranger",True)])
        readonly={"send_write_tokens_to_workflows":False,"send_secrets_and_variables":False}
        access(True,[],**readonly)
        for bad in ({},{"send_write_tokens_to_workflows":False},readonly|{"send_secrets_and_variables":True},
                    readonly|{"send_write_tokens_to_workflows":True}):
            with self.assertRaises(ValueError):access(True,[],**bad)

    def test_guest_hook(self):
        for event_name,branch in product(("push","workflow_dispatch"),("main",RESEARCH)):
            ticket=r.ticket_for(SLOT,RUN|{"event":event_name,"head_branch":branch},TRUSTED)
            ref="refs/heads/"+branch
            env={"GITHUB_REPOSITORY":r.repo(SLOT),"GITHUB_REPOSITORY_ID":"1486923000",
                 "GITHUB_RUN_ID":"451","GITHUB_RUN_ATTEMPT":"1","GITHUB_REF":ref,
                 "GITHUB_SHA":RUN["head_sha"],"GITHUB_EVENT_NAME":event_name,"GITHUB_ACTOR":"insomp",
                 "GITHUB_WORKFLOW_REF":r.repo(SLOT)+"/.github/workflows/build.yml@"+ref}
            event={"ref":ref if event_name=="push" else branch,"repository":dict(INFO)}
            if event_name=="push":event["after"]=RUN["head_sha"]
            for matrix_job in ("offline","firo-offline"):
                self.assertTrue(gate.accepts(ticket,env|{"GITHUB_JOB":matrix_job},event))
            for key in env:
                self.assertFalse(gate.accepts(ticket,{k:v for k,v in env.items() if k!=key},event))
            for bad in ({"GITHUB_RUN_ID":"452"},{"GITHUB_RUN_ATTEMPT":"2"},{"GITHUB_EVENT_NAME":"pull_request"},
                        {"GITHUB_SHA":"cd"*20},{"GITHUB_REF":"refs/pull/2/merge"}):
                self.assertFalse(gate.accepts(ticket,env|bad,event))
            self.assertFalse(gate.accepts(ticket,env,event|{"repository":dict(INFO,id=999)}))
            self.assertFalse(gate.accepts(ticket,env,event|{"pull_request":{}}))
            self.assertFalse(gate.accepts(ticket,env,{}))

    def test_pull_request_identity(self):
        side = {"repo": {"id": INFO["id"], "full_name": INFO["full_name"]}}
        head = side | {"ref": "feature/membership", "sha": "ab" * 20}
        base = side | {"ref": "main", "sha": "cd" * 20}
        pr = {"number": 17, "head": head, "base": base}
        record = RUN | {"event": "pull_request", "head_branch": head["ref"], "pull_requests": [pr]}
        ticket = r.ticket_for(SLOT, record, TRUSTED)
        self.assertEqual(ticket["pull_request"], {"number": 17, "base": "main"})
        for wrong in (dict(head=head | {"sha": "22" * 20}), dict(head=head | {"ref": "fork/main"}),
                      dict(head=head | {"repo": {"id": 9}}), dict(base=base | {"repo": {"id": 9}}),
                      dict(number=-1)):
            self.assertIsNone(r.ticket_for(SLOT, record | {"pull_requests": [pr | wrong]}, TRUSTED))
        for wrong in (dict(actor={"login": "stranger"}), dict(triggering_actor={"login": "stranger"}),
                      dict(event="pull_request_target"), dict(head_repository={"id": 9, "full_name": "other/firopq"})):
            self.assertIsNone(r.ticket_for(SLOT, record | wrong, TRUSTED))
        gh = r.GitHub.__new__(r.GitHub)
        job = {"status": "queued", "labels": ["self-hosted", "linux", "x64", SLOT + "-research-linux",
                                             r.PRIMARY_LABEL, r.run_label(ticket)]}
        with mock.patch.object(gh, "pages", side_effect=[[record], [job]]):
            self.assertEqual(gh.waiting(SLOT, TRUSTED), ticket)

        ref = "refs/pull/17/merge"
        env = {"GITHUB_REPOSITORY": r.repo(SLOT), "GITHUB_REPOSITORY_ID": str(INFO["id"]),
               "GITHUB_RUN_ID": "451", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_REF": ref,
               "GITHUB_SHA": "33" * 20, "GITHUB_EVENT_NAME": "pull_request", "GITHUB_ACTOR": "insomp",
               "GITHUB_WORKFLOW_REF": r.repo(SLOT) + "/" + ticket["path"] + "@" + ref}
        event = {"number": 17, "repository": INFO, "pull_request": pr}
        self.assertTrue(gate.accepts(ticket, env, event))
        for wrong in (dict(head=head | {"sha": "99" * 20}), dict(base=base | {"ref": "other"}),
                      dict(head=head | {"repo": {"id": 9, "full_name": "fork/firopq"}})):
            self.assertFalse(gate.accepts(ticket, env, event | {"pull_request": pr | wrong}))
        self.assertFalse(gate.accepts(ticket, env, event | {"number": 18}))
        self.assertFalse(gate.accepts(ticket, env | {"GITHUB_REF": "refs/pull/18/merge"}, event))
        self.assertFalse(gate.accepts(ticket, env | {"GITHUB_RUN_ATTEMPT": "2"}, event))

    def test_tags_and_deletions(self):
        for name in ("push", "workflow_dispatch"):
            rec = RUN | {"event": name, "head_branch": "v1.7",
                         "path": ".github/workflows/Release build.yml"}
            ticket = r.ticket_for(SLOT, rec, TRUSTED)
            ref = "refs/tags/v1.7"
            env = {"GITHUB_REPOSITORY": r.repo(SLOT), "GITHUB_REPOSITORY_ID": str(INFO["id"]),
                   "GITHUB_RUN_ID": "451", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_REF": ref,
                   "GITHUB_SHA": rec["head_sha"], "GITHUB_EVENT_NAME": name, "GITHUB_ACTOR": "insomp",
                   "GITHUB_WORKFLOW_REF": r.repo(SLOT) + "/" + rec["path"] + "@" + ref}
            event = {"ref": ref if name == "push" else "v1.7", "repository": INFO, "after": rec["head_sha"]}
            self.assertTrue(gate.accepts(ticket, env, event))
            self.assertFalse(gate.accepts(ticket, env, event | {"ref": "refs/heads/other"}))
            if name == "push":
                self.assertFalse(gate.accepts(ticket, env, event | {"deleted": True}))

    def test_guard_stable_across_the_second_guest(self):
        a=r.firewall(dict(CFG,deny=CFG["deny"]+["31.41.59.0/24"]))
        b=r.firewall(dict(CFG,deny=CFG["deny"]+["31.41.59.0/24","192.168.251.0/24","192.168.252.0/24"]))
        self.assertEqual(a,b)

    def test_second_slot_keeps_existing_kernel_table(self):
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(r,"RUNTIME",Path(folder)), \
                 mock.patch.object(r,"private_file",side_effect=lambda path:path.read_text()), \
                 mock.patch.object(r,"output",side_effect=['[{"dst":"31.41.59.0/24"}]',
                     '[{"dst":"31.41.59.0/24"},{"dst":"192.168.251.0/24"}]']), \
                 mock.patch.object(r,"nft_view",side_effect=["","a-live-table","a-live-table"]), \
                 mock.patch.object(r,"run") as cmd:
                self.assertEqual(r.apply_guard(CFG),"a-live-table")
                self.assertEqual(r.apply_guard(CFG),"a-live-table")
                self.assertEqual(cmd.call_count,2)  # one syntax check and one atomic install

    def test_isolation(self):
        for slot,(bridge,net,mac) in r.SLOTS.items():
            guest=ET.fromstring(r.guest_xml(slot,"uuid",CFG,"/var/lib/libvirt/images/research-runners/"+slot))
            self.assertEqual(guest.get("type"),"kvm")
            self.assertFalse(any(guest.findall(".//"+t) for t in ("filesystem","hostdev","channel","graphics","redirdev")))
            self.assertEqual(guest.find("./devices/interface/source").get("network"),"research-"+slot)
            self.assertEqual(guest.find("./devices/interface/filterref").get("filter"),"clean-traffic")
            self.assertEqual(guest.find("./devices/interface/mac").get("address"),mac)
            ds=guest.findall("./devices/disk"); self.assertEqual(len(ds),2)
            self.assertTrue(all(str(Path(d.find("source").get("file")).parent).endswith("/"+slot) for d in ds))
            self.assertIsNotNone(ds[1].find("readonly"))
            nw=ET.fromstring(r.network_xml(slot,"uuid",CFG))
            self.assertEqual(nw.find("forward").get("mode"),"nat")
            self.assertEqual(nw.find("bridge").get("name"),bridge)
            self.assertEqual(nw.find("dns").get("enable"),"no")
            with tempfile.TemporaryDirectory() as td:
                dest=Path(td);r.nocloud(slot,"uid",dest,TICKET)
                cfg=json.loads((dest/"user-data").read_text().split("\n",1)[1])
                self.assertEqual(cfg["users"],[])
                self.assertNotIn("GH_TOKEN",(dest/"user-data").read_text())
                self.assertEqual(json.loads((dest/"network-config").read_text())["ethernets"]["wan"]["addresses"],[net+".10/24"])
        rules=r.firewall(CFG)
        for clause in ("fib daddr type local drop","iifname @guests drop","ip daddr @denied drop",
                       'oifname != "enp1s0" drop',"meta nfproto != ipv4 drop","oifname @guests drop",
                       "169.254.0.0/16", "100.64.0.0/10","10.0.0.0/8","192.168.0.0/16"):
            self.assertIn(clause,rules)
        self.assertLess(rules.index("ip daddr @denied drop"),rules.index("tcp dport { 80, 443 } accept"))
        self.assertNotIn("flush ruleset",rules)

    def test_only_owned_guest_is_reaped(self):
        gh=mock.Mock()
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);job=root/SLOT;job.mkdir()
            uid=str(r.uuid.uuid4());(job/"state.json").write_text(json.dumps({"uuid":uid,"runner":42}))
            (job/"guest.raw").touch()
            def virsh(*cmd):
                if cmd[-1]=="--uuid":return uid+"\n"+str(r.uuid.uuid4())
                self.assertEqual(cmd[-1],uid);return ""
            with mock.patch.object(r,"STORE",root),mock.patch.object(r,"virsh",side_effect=virsh), \
                 mock.patch.object(r,"safe_tree"),mock.patch.object(r,"private_file",side_effect=lambda path:path.read_text()):
                r.reap(SLOT,gh)
                self.assertFalse(job.exists())
                gh.api.assert_called_once_with("/actions/runners/42","DELETE")

    def test_private_atomic_launch_receipts(self):
        with tempfile.TemporaryDirectory() as td:
            receipts = Path(td) / "host" / "launch-receipts"
            # The suite runs as an unprivileged user. Production safe_tree and
            # private_file additionally require the hypervisor root as owner.
            def make_directory(path):
                path.mkdir(mode=0o700, exist_ok=True)
            with mock.patch.object(r, "LAUNCH_RECEIPTS", receipts), \
                 mock.patch.object(r, "safe_tree", side_effect=make_directory), \
                 mock.patch.object(r, "private_file", side_effect=Path.read_text):
                def register(number, attempt=1):
                    name = f"firopq-00000000-0000-4000-8000-{number:012d}"
                    registration = {"id": number, "name": name, "encoded_jit_config": "private"}
                    r.record_launch(SLOT, TICKET | {"attempt": attempt}, registration, name)
                with ThreadPoolExecutor(max_workers=5) as pool:
                    list(pool.map(register, [123, 123, 124, 125, 123]))
                register(126, 2)
                names = {p.name for p in receipts.iterdir()}
                self.assertEqual(names, {f"firopq-{x}.json" for x in range(123, 127)})
                record = receipts / "firopq-123.json"
                expected = {"repository":"insomp/firopq", "run_id":451, "run_attempt":1,
                            "runner_id":123, "runner_name":"firopq-00000000-0000-4000-8000-000000000123"}
                self.assertEqual(json.loads(record.read_text()), expected)
                self.assertEqual(record.stat().st_mode & 0o777, 0o600)
                with self.assertRaisesRegex(ValueError, "conflicting"):
                    register(123, 2)
                self.assertEqual(json.loads(record.read_text()), expected)
                self.assertEqual(json.loads((receipts / "firopq-126.json").read_text())["run_attempt"], 2)
                with self.assertRaisesRegex(ValueError, "does not match"):
                    r.record_launch(SLOT, TICKET, {"id": 127, "name": "wrong"}, expected["runner_name"])
                self.assertFalse((receipts / "firopq-127.json").exists())
                expired = r.time.time() - r.RECEIPT_RETENTION - 100
                os.utime(record, (expired, expired))
                register(128)
                self.assertFalse(record.exists())
                self.assertTrue((receipts / "firopq-126.json").exists())
                receipts.chmod(0o755)
                with self.assertRaisesRegex(ValueError, "must be private"):
                    register(129)

    def test_receipt_follows_successful_hypervisor_launch(self):
        for successful in (False, True):
            with self.subTest(successful=successful), tempfile.TemporaryDirectory() as td, ExitStack() as stack:
                root = Path(td)
                store = root / "store"
                (store / "base").mkdir(parents=True)
                for asset in ("ubuntu.img", "runner.tgz"):
                    (store / "base" / asset).touch(mode=0o600)
                def patch(obj, name, **kwargs):
                    return stack.enter_context(mock.patch.object(obj, name, **kwargs))
                real_stat = Path.stat
                def host_stat(path, *args, **kwargs):
                    result = real_stat(path, *args, **kwargs)
                    if path.parent == store / "base":
                        return mock.Mock(st_mode=result.st_mode, st_uid=0)
                    return result
                patch(Path, "stat", new=host_stat)
                patch(r, "STORE", new=store)
                patch(r, "RUNTIME", new=root)
                for name in ("host_checks", "budget", "ensure_unused", "safe_tree", "apply_guard", "reap"):
                    patch(r, name)
                patch(r, "lock", side_effect=lambda *a, **kw: nullcontext(True))
                patch(r.grp, "getgrnam", return_value=mock.Mock(gr_gid=os.getgid()))
                patch(r.os, "chown")
                uid = r.uuid.uuid4()
                patch(r.uuid, "uuid4", return_value=uid)
                gh = patch(r, "GitHub").return_value
                gh.waiting.return_value = TICKET
                registration = {"id": 1001, "name": f"{SLOT}-{uid}"}
                gh.api.side_effect = [INFO, {"runner": registration, "encoded_jit_config": "fixture"}]
                def simulate_tools(argv):
                    if argv[0] == "qemu-img":
                        Path(argv[-1]).touch()
                    if argv[0] == "genisoimage":
                        Path(argv[argv.index("-o") + 1]).touch()
                patch(r, "run", side_effect=simulate_tools)
                launches = []
                def hypervisor(*args):
                    if args[0] == "create":
                        if not successful:
                            raise OSError("VM creation failed")
                        launches.append("started")
                    return ""
                patch(r, "virsh", side_effect=hypervisor)
                def after_launch(*args):
                    self.assertEqual(launches, ["started"])
                record = patch(r, "record_launch", side_effect=after_launch)
                cfg = CFG | {"trusted_writers": TRUSTED, "deadline_minutes": 30}
                if successful:
                    r.once(SLOT, cfg)
                    record.assert_called_once_with(SLOT, TICKET, registration, registration["name"])
                else:
                    with self.assertRaisesRegex(OSError, "VM creation failed"):
                        r.once(SLOT, cfg)
                    record.assert_not_called()
                self.assertIn(r.PRIMARY_LABEL, gh.api.call_args.args[2]["labels"])

if __name__=="__main__":unittest.main()
