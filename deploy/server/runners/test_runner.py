#!/usr/bin/env python3
import json
import importlib.util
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
        for other in ("dev","main-test","refs/pull/2/merge","research/other"):
            self.assertFalse(r.ticket_for(SLOT,RUN|{"head_branch":other},TRUSTED))
        self.assertFalse(r.ticket_for(SLOT,RUN|{"head_repository":{"id":123,"full_name":"insomp/firopq"}},TRUSTED))
        self.assertTrue(r.ticket_for(SLOT,RUN|{"event":"workflow_dispatch"},TRUSTED))
        gh=r.GitHub.__new__(r.GitHub)
        def test(job, entry):
            def pages(url,key):
                return [job] if key=="jobs" else [entry]
            with mock.patch.object(gh,"pages",side_effect=pages):return gh.waiting(SLOT,TRUSTED)
        job={"status":"queued","labels":["Linux","firopq-research-linux","research-run-451-1"]}
        self.assertTrue(test(job,RUN))
        self.assertTrue(test(job,RUN|{"head_branch":"main"}))
        self.assertFalse(test(job,RUN|{"head_branch":"test"}))
        self.assertFalse(test(job|{"labels":["libsparkpq-research-linux"]},RUN))
        self.assertFalse(test(job|{"status":"in_progress"},RUN))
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

if __name__=="__main__":unittest.main()
