"""Loopback TLS issuer with owned, ephemeral credentials for RFC 7662 contract tests."""
import base64
from contextlib import contextmanager
import datetime
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
from pathlib import Path
import secrets
import ssl
from threading import Thread
from urllib.parse import parse_qs
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


@contextmanager
def issuer(directory, pilot):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "WHP owned test issuer")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=1))
            .not_valid_after(now + datetime.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                           critical=False).sign(key, hashes.SHA256()))
    cert_path = Path(directory) / "issuer.pem"
    key_path = Path(directory) / "issuer.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    secret = secrets.token_urlsafe(32)
    expected = "Basic " + base64.b64encode(("pilot:" + secret).encode()).decode()
    state = {"available": True, "claims": {}}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if not state["available"]:
                return self.send_error(503)
            if self.path != "/introspect" or not hmac.compare_digest(self.headers.get("Authorization", ""), expected):
                return self.send_error(401)
            args = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
            value = state["claims"].get(args["token"][0], {"active": False})
            body = json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert_path, key_path)
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        origin = "https://127.0.0.1:" + str(server.server_port)
        pilot.idp = dict(url=origin + "/introspect", issuer=origin, audience=pilot.audience, client_id="pilot",
                         client_secret=secret, ca_file=str(cert_path))
        for p in pilot.workers:
            scopes = ["whp." + p["role"]] + ["whp.source." + s for s in p["sources"]]
            state["claims"][p["secret"]] = dict(active=True, iss=origin, sub=p["name"], aud=pilot.audience,
                                                scope=" ".join(scopes), exp=p["expires_ms"]//1000)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .01})
        thread.start()
        try:
            yield state
        finally:
            server.shutdown()
            thread.join()
