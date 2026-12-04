# Reproduce the Linux isolation checks

Run these checks on a disposable Linux x86-64 host where you can create network, mount, user and PID namespaces. All watches, events, issuers and credentials are synthetic. The harness generates temporary keys, routes and databases. It needs no cloud account or external monitoring source.

## Run

Use CPython 3.12.16 with `venv` and Go 1.27.4 on PATH. On Ubuntu 24.04 the system dependencies are Bash, coreutils, bubblewrap, iproute2, util-linux and OpenSSL. Run as an ordinary user with sudo for the two namespace tests. The host's Python installation must be readable by both fixture users (numeric UIDs 62010 and 62011). Use a dedicated test host with these UIDs free.

```sh
bash scripts/test-isolation.sh
```

The command builds the fixed TLS ingress from local Go source and installs hash-locked Python wheels in a temporary directory. The wheels are the only download once the tools are installed. For an offline run, set `WHP_WHEELHOUSE` to a local directory containing the wheels in `requirements-pilot.lock`. The script removes its temporary directory on exit.

Acceptance requires a successful command and both final lines:

```text
private_network_exit=0
private_tls_exit=0
```

On a host that allows only shared loopback, `bash scripts/test-isolation.sh --smoke` exercises the five TLS phases without privileges. It cannot establish network separation. A failed namespace preflight leaves strict acceptance unresolved.

## What the two checks exercise

| Check | Evidence required for a pass |
|---|---|
| Peer isolation | Two concurrent WHP services in separate mount, PID and network namespaces create watches with the same ID. Each reads its own journal. Neither sees the other store or connects to the peer's loopback listener. |
| Private TLS ingress | Two tenant namespaces each have a private link to a third client namespace. Each tenant has its own TLS 1.3 ingress, loopback backend, synthetic identity provider and service UID. The client verifies the certificate, posts a signed observation and reads back the correct tenant label. Credentials from the opposite tenant are rejected. Direct client connections to the backend port are refused. |
| Revocation and scope | A revoked sender gets HTTP 401. A sender whose grant loses the watch's source scope gets 403. In each case, accepting that sender's pending offer returns 409. |
| Outage and recovery | An issuer outage rejects cancellation with 503 while the other tenant remains active. After recovery, the client verifies the original state, accepts the transfer and confirms the old sender's renewal returns 409. |

## Recorded result and provenance

On 2026-12-04 both strict checks exited 0 on Ubuntu 24.04.5 x86-64 with CPython 3.12.16 and Go 1.27.4. The five ingress phases passed with distinct tenant and client namespaces, directly connected routes and no default route. The harness reported fixture cleanup complete. Earlier shared-loopback runs covered application behavior and storage separation.

| Source identity | Git object |
|---|---|
| Tested WHP candidate | `ebf11dca8304d9a85e81bbc73338d3de734be7c2` |
| Published source snapshot | `25021dd84e7562ac086ed2d12495a59ec24abc76` |
| Identical Git tree for both snapshots | `d03f4569fcafa5266a5110d5f275d94024f258ff` |

The original run used the candidate's `conformance.isolation` entry point plus the synthetic TLS fixture. This follow-up packages those checks for a source checkout and prints phase results without host identifiers. A successful run qualifies only this two-tenant topology on one kernel. Operators still need to validate their own ingress, identity provider, source adapter and recovery procedure. [Pilot acceptance criteria](pilot.md)
