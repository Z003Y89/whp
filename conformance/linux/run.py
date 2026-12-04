"""Synthetic private-TLS WHP deployment acceptance on one disposable Linux VM."""
import argparse
from contextlib import ExitStack
import errno
import http.client
import json
import os
from pathlib import Path
import signal
import socket
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
LABELS = ("tenant-a", "tenant-b")
BACKEND = 18765


def expect(actual, expected):
    if actual != expected:
        raise AssertionError(f"expected {expected!r}, got {actual!r}")


def request(tenant, actor, path, body=None, *, other=None, expected=200, code=None):
    tls = ssl.create_default_context(cadata=tenant["cert"])
    conn = http.client.HTTPSConnection(tenant["ip"], tenant["port"], context=tls, timeout=7)
    try:
        conn.request("GET" if body is None else "POST", "/v0.1/watches" + path,
                     None if body is None else json.dumps(body), {
                         "Authorization": "Bearer " + (other or tenant)["tokens"][actor],
                         "Content-Type": "application/json"})
        tls_version = conn.sock.version()
        response = conn.getresponse()
        value = json.loads(response.read())
        expect(response.status, expected)
        if code:
            expect(value.get("error"), code)
        expect(tls_version, "TLSv1.3")
        return value
    finally:
        conn.close()


def client():
    payload = json.load(sys.stdin)
    tenants, phase = payload["tenants"], payload["phase"]
    first, second = tenants
    if phase == "initial":
        for t, peer in [(first,second),(second,first)]:
            created = request(t, "admin", "", {"id":"same-watch","source":"fixture","mode":"poll",
                              "initial_cursor":0,"deadline_ms":int(time.time()*1000)+300000,
                              "max_lag_ms":5000,"allowed_action":"draft"}, expected=201)
            expect(created["state"],"unowned")
            lease = request(t,"a","/same-watch/claim",{"lease_ms":240000})
            expect(lease["epoch"],1)
            expect(request(t,"a","/same-watch/report",t["packet"]),{"recorded":True})
            snap = request(t,"admin","/same-watch")
            expect([x["report_id"] for x in snap["checks"]],[t["label"]])
            expect(snap["watch"]["cursor"],1)
            request(t,"admin","/same-watch",other=peer,expected=401,code="unauthenticated")
            request(t,"a","/same-watch/renew",{"epoch":1,"lease_ms":1000},other=peer,
                    expected=401,code="unauthenticated")
            request(t,"a","/same-watch/offer",{"offer_id":"o","epoch":1,"recipient":"b","ttl_ms":240000})
            if payload["private"]:
                for address in (t["ip"], "127.0.0.1"):
                    try:
                        with socket.create_connection((address,BACKEND),timeout=2):
                            raise AssertionError("direct backend accepted client connection")
                    except ConnectionRefusedError as exc:
                        expect(exc.errno,errno.ECONNREFUSED)
    elif phase == "revoked":
        request(first,"a","/same-watch",expected=401,code="unauthenticated")
        request(first,"b","/same-watch/accept",{"offer_id":"o","lease_ms":60000},expected=409,code="stale_offer")
        expect(request(second,"a","/same-watch")["holder"],"a")
    elif phase == "narrowed":
        request(first,"a","/same-watch",expected=403,code="forbidden")
        request(first,"b","/same-watch/accept",{"offer_id":"o","lease_ms":60000},expected=409,code="stale_offer")
    elif phase == "outage":
        request(first,"admin","/same-watch/cancel",{},expected=503,code="identity_unavailable")
        expect(request(second,"admin","/same-watch")["state"],"active")
    elif phase == "recover":
        view = request(first,"admin","/same-watch")
        expect((view["state"],view["holder"],view["watch"]["epoch"]),("active","a",1))
        accept = request(first,"b","/same-watch/accept",{"offer_id":"o","lease_ms":60000})
        expect(accept["epoch"],2)
        request(first,"a","/same-watch/renew",{"epoch":1,"lease_ms":1000},expected=409,code="stale_lease")
        expect(request(second,"admin","/same-watch")["holder"],"a")
    else:
        raise ValueError("unknown phase")
    print(json.dumps({"phase":phase,"result":"pass","client_netns":os.readlink("/proc/self/ns/net")}))


def ip(*args):
    subprocess.run(["ip",*args],check=True,stdout=subprocess.DEVNULL)


def run(private):
    suffix = str(os.getpid())
    namespaces = ["whp-a-"+suffix, "whp-b-"+suffix, "whp-client-"+suffix]
    host_ns = os.readlink("/proc/self/ns/net")
    evidence = {"mode":"private-network" if private else "shared-loopback-smoke", "phases":[]}
    def stop(proc):
        if proc.poll() is None:
            try:
                proc.stdin.write("finish\n")
                proc.stdin.flush()
                proc.wait(timeout=6)
            except (OSError,subprocess.TimeoutExpired):
                os.killpg(proc.pid,signal.SIGKILL)
                proc.wait(timeout=3)
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        os.chmod(tmp,0o711)
        if private:
            for ns in namespaces:
                ip("netns","add",ns)
                stack.callback(ip,"netns","delete",ns)
                ip("-n",ns,"link","set","lo","up")
            for i, target in enumerate(namespaces[:2]):
                left, right = f"wc{i}{suffix}",f"wt{i}{suffix}"
                ip("-n",namespaces[2],"link","add",left,"type","veth","peer","name",right,"netns",target)
                ip("-n",target,"addr","add",f"10.203.{i}.2/30","dev",right)
                ip("-n",target,"link","set",right,"up")
                ip("-n",namespaces[2],"addr","add",f"10.203.{i}.1/30","dev",left)
                ip("-n",namespaces[2],"link","set",left,"up")
            evidence["routes"] = {}
            for ns in namespaces:
                routes = json.loads(subprocess.check_output(["ip","-n",ns,"-j","route"]))
                assert all(entry.get("dst") != "default" for entry in routes)
                evidence["routes"][ns]=routes
        tenants, servers = [], []
        for i, label in enumerate(LABELS):
            directory = Path(tmp)/label
            directory.mkdir(mode=0o700)
            ip_addr = f"10.203.{i}.2" if private else "127.0.0.1"
            ingress_port = 18443 if private else 28443+i
            prefix = []
            if private:
                uid = 62010+i
                os.chown(directory,uid,uid)
                prefix = ["ip","netns","exec",namespaces[i],"setpriv","--reuid",str(uid),"--regid",str(uid),
                          "--clear-groups","--no-new-privs"]
            proc = subprocess.Popen(prefix+[sys.executable,str(HERE/"tenant.py"),str(directory),label,
                                    ip_addr,str(BACKEND if private else 0),str(ingress_port)],
                                    stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,start_new_session=True)
            stack.callback(stop,proc)
            hello = proc.stdout.readline()
            if not hello: raise RuntimeError(label + " failed to start")
            tenants.append(json.loads(hello)|{"label":label,"ip":ip_addr,"port":ingress_port})
            servers.append(proc)
        evidence["tenant_netns"] = [t["netns"] for t in tenants]
        def phase(name):
            prefix = ["ip","netns","exec",namespaces[2]] if private else []
            out = subprocess.check_output(prefix + [sys.executable,str(HERE/"run.py"),"--client"],
                                         input=json.dumps({"tenants":tenants,"phase":name,"private":private}),
                                         text=True,timeout=35)
            result = json.loads(out)
            if private:
                expect(len({host_ns,result["client_netns"],*evidence["tenant_netns"]}),4)
            evidence["phases"].append(result)
        def update(cmd):
            servers[0].stdin.write(cmd+"\n"); servers[0].stdin.flush()
            expect(servers[0].stdout.readline().strip(),"ack")
        phase("initial")
        update("revoke"); phase("revoked")
        update("restore-grant"); update("narrow-scope"); phase("narrowed")
        update("restore-grant"); update("issuer-down"); phase("outage")
        update("issuer-up"); phase("recover")
    print(evidence["mode"])
    for result in evidence["phases"]:
        print(f"{result['phase']}: {result['result']}")
    print("fixture_cleanup=complete")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--private-network",action="store_true")
    group.add_argument("--shared-loopback-smoke",action="store_true")
    group.add_argument("--client",action="store_true",help=argparse.SUPPRESS)
    opts=parser.parse_args()
    if opts.client: client()
    else: run(opts.private_network)
