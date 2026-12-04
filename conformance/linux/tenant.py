"""Run the exact candidate CLI, synthetic TLS issuer and one fixed private ingress route."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
from conformance.pilot import Pilot, milliseconds
from watch_handoff.attest import signing_bytes
from conformance.synthetic_idp import issuer

directory, label, address, backport, proxy_port = sys.argv[1:]
directory = Path(directory)
pilot = Pilot(directory, label)
os.umask(0o077)
with issuer(directory, pilot) as authority:
    pilot.start(int(backport))
    ingress = None
    try:
        cert, key = directory/"ingress.pem", directory/"ingress.key"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                        "-nodes", "-days", "1", "-subj", "/CN=" + label, "-addext", "subjectAltName=IP:" + address,
                        "-out", str(cert), "-keyout", str(key)], check=True, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        ingress = subprocess.Popen([str(Path(__file__).with_name("ingress")), address+":"+proxy_port,
                                    str(pilot.port), str(cert), str(key)], stdout=subprocess.PIPE, text=True)
        if ingress.stdout.readline().strip() != "ready":
            raise RuntimeError("ingress failed to start")
        now = milliseconds()
        packet = {"epoch":1, "report_id":label, "cursor_from":0, "cursor_to":1, "outcome":"match",
                  "observed_through_ms":now, "match_ids":["event-"+label]}
        proof = {"key_id":"k1","issued_ms":now}
        data = signing_bytes(audience=label,watch_id="same-watch",source="fixture",report=packet,**proof)
        proof["signature"] = base64.urlsafe_b64encode(pilot.key.sign(data)).decode().rstrip("=")
        packet["source_proof"] = proof
        # Private parent pipe only. Nothing in this message goes to the evidence log.
        print(json.dumps({"cert":cert.read_text(), "tokens":{x["name"]:x["secret"] for x in pilot.workers},
                          "packet":packet, "netns":os.readlink("/proc/self/ns/net")}), flush=True)
        for line in sys.stdin:
            cmd = line.strip()
            if cmd == "finish":
                break
            claims = authority["claims"][pilot.secret("a")]
            if cmd == "revoke":
                claims["active"] = False
            elif cmd == "restore-grant":
                claims["active"] = True
                claims["scope"] = "whp.worker whp.source.fixture"
            elif cmd == "narrow-scope":
                claims["scope"] = "whp.worker whp.source.other"
            elif cmd in ("issuer-up", "issuer-down"):
                authority["available"] = cmd == "issuer-up"
            else:
                raise ValueError("unknown fixture control")
            print("ack", flush=True)
    finally:
        if ingress is not None:
            ingress.terminate()
            ingress.wait(timeout=5)
        pilot.stop()
