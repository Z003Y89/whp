"""Concurrent Linux mount/PID isolation rehearsal; peer services share a loopback network."""
import argparse
import errno
import json
import socket
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from conformance.pilot import Pilot


def tenant(label, private_network):
    directory = Path("/tenant")
    p = Pilot(directory, label)
    p.start(port=(37651 if label == "tenant-a" else 37652) if private_network else 0)
    try:
        p.create()
        p.ok("a", "/watch/claim", {"lease_ms": 60000})
        p.ok("a", "/watch/report", {"epoch": 1, "report_id": label, "cursor_from": 0, "cursor_to": 0,
                                    "outcome": "partial", "reason_code": "source_gap"})
        print(json.dumps({"port": p.port}), flush=True)
        peer = json.loads(input())
        assert not (directory / (peer["label"] + ".sqlite")).exists()
        assert not Path(peer["host_directory"]).exists()
        view = p.ok("admin", "/watch")
        assert [c["report_id"] for c in view["checks"]] == [label]
        if private_network:
            try:
                with socket.create_connection(("127.0.0.1", peer["port"]), timeout=1):
                    raise AssertionError("peer listener reachable across tenant networks")
            except OSError as error:
                if error.errno != errno.ECONNREFUSED:
                    raise
        else:
            p.port = peer["port"]
            assert p.call("admin", "/watch")[0] == 401
        print("isolated", flush=True)
        assert input() == "finish"
    finally:
        p.stop()


def run(private_network):
    root = Path.cwd()
    with TemporaryDirectory() as temp:
        processes = []
        try:
            for label in ["tenant-a", "tenant-b"]:
                directory = Path(temp) / label
                directory.mkdir(mode=0o700)
                args = ["bwrap", "--unshare-user", "--unshare-pid", "--die-with-parent", "--new-session",
                        "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
                        "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
                        "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
                        "--bind", str(directory), "/tenant", "--dir", "/source",
                        "--chdir", "/source", "--clearenv", "--setenv", "PATH", "/usr/bin:/bin",
                        "--setenv", "PYTHONDONTWRITEBYTECODE", "1"]
                if private_network:
                    args.append("--unshare-net")
                for prefix in dict.fromkeys((sys.base_prefix, sys.prefix)):
                    if prefix != "/usr":
                        args += ["--ro-bind", prefix, prefix]
                for name in ("watch_handoff", "conformance"):
                    args += ["--ro-bind", str(root / name), "/source/" + name]
                args += ["--", sys.executable, "-m", "conformance.isolation", "--tenant", label]
                if private_network:
                    args.append("--private-network")
                proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                processes.append((proc, directory))
            ports = [json.loads(proc.stdout.readline())["port"] for proc, _ in processes]
            for index, (proc, _) in enumerate(processes):
                peer = 1 - index
                other = processes[peer][1]
                proc.stdin.write(json.dumps(dict(label=other.name, port=ports[peer], host_directory=str(other)))+"\n")
                proc.stdin.flush()
            for proc, _ in processes:
                assert proc.stdout.readline().strip() == "isolated"
            for proc, _ in processes:
                proc.communicate(input="finish\n", timeout=10)
                assert proc.returncode == 0
        finally:
            for proc, _ in processes:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate(timeout=5)
    network_result = ("peer loopback listeners unreachable" if private_network
                      else "shared loopback and reciprocal credential rejection verified")
    print("Two simultaneous private filesystem/PID namespaces with identical watch IDs; " + network_result + ".")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-network", action="store_true", help="also require independent loopback networks")
    parser.add_argument("--tenant", choices=("tenant-a", "tenant-b"), help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.tenant:
        tenant(options.tenant, options.private_network)
    else:
        run(options.private_network)
