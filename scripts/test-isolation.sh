#!/usr/bin/env bash
# Run from a trusted checkout on a disposable Linux host.
set -euo pipefail
mode=${1:---private-network}
if (( $# > 1 )) || [[ $mode != --private-network && $mode != --smoke ]]; then
  echo "usage: bash scripts/test-isolation.sh [--private-network|--smoke]" >&2
  exit 2
fi
root=$(cd "$(dirname "$0")/.." && pwd)
python -c 'import platform, sys; assert (platform.system(), platform.machine()) == ("Linux", "x86_64") and sys.version_info[:3] == (3, 12, 16), "requires Linux x86-64 and CPython 3.12.16"'
go version | grep -F 'go1.27.4 linux/amd64'
for tool in openssl timeout; do command -v "$tool" >/dev/null || { echo "missing $tool" >&2; exit 1; }; done
privilege=()
if [[ $mode == --private-network ]]; then
  for tool in ip bwrap setpriv; do command -v "$tool" >/dev/null || { echo "missing $tool" >&2; exit 1; }; done
  if (( EUID != 0 )); then
    command -v sudo >/dev/null || { echo "strict isolation requires sudo on a disposable host" >&2; exit 1; }
    privilege=(sudo)
  fi
fi
work=$(mktemp -d /tmp/whp-isolation.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
umask 022
chmod 755 "$work"
mkdir "$work/source"
cp -R "$root/watch_handoff" "$root/conformance" "$work/source/"
python -m venv "$work/venv"
python_bin="$work/venv/bin/python"
wheel_args=()
if [[ -n ${WHP_WHEELHOUSE:-} ]]; then wheel_args=(--no-index --find-links "$WHP_WHEELHOUSE"); fi
"$python_bin" -m pip install --no-cache-dir --disable-pip-version-check --require-hashes \
  --only-binary=:all: "${wheel_args[@]}" -r "$root/requirements-pilot.lock"
fixture="$work/source/conformance/linux"
CGO_ENABLED=0 GO111MODULE=off GOTOOLCHAIN=local GOPROXY=off GOCACHE="$work/build-cache" \
  go build -trimpath -o "$fixture/ingress" "$fixture/ingress.go"
cd "$work/source"
clean=(env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C.UTF-8 PYTHONPATH="$PWD" PYTHONDONTWRITEBYTECODE=1)
if [[ $mode == --smoke ]]; then
  "${clean[@]}" timeout 150 "$python_bin" "$fixture/run.py" --shared-loopback-smoke
  exit 0
fi
net=0
tls=0
"${privilege[@]}" "${clean[@]}" timeout 90 "$python_bin" -m conformance.isolation --private-network || net=$?
"${privilege[@]}" "${clean[@]}" timeout 150 "$python_bin" "$fixture/run.py" --private-network || tls=$?
printf 'private_network_exit=%s\nprivate_tls_exit=%s\n' "$net" "$tls"
(( net == 0 && tls == 0 ))
