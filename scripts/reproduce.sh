#!/usr/bin/env bash
# Run from the release Git checkout with pinned python and node first on PATH.
set -euo pipefail
out=${1:?supply a new evidence directory}
mkdir -m 700 -- "$out"
out=$(cd "$out" && pwd)
commit=$(git rev-parse HEAD)
git archive --format=zip --output="$out/source.zip" "$commit"
git archive --format=zip "$commit" | cmp - "$out/source.zip"
printf '%s\n' "$commit" > "$out/commit.txt"
mkdir "$out/source"
python -m zipfile -e "$out/source.zip" "$out/source"
python -m venv "$out/venv"
source "$out/venv/bin/activate"
cd "$out/source"
install_args=(--only-binary=:all: --require-hashes -r requirements-pilot.lock)
if [[ -n ${WHP_WHEELHOUSE:-} ]]; then
    install_args+=(--no-index --find-links "$WHP_WHEELHOUSE")
fi
python -m pip install "${install_args[@]}" > "$out/install.log"
python -m pip check | tee "$out/pip-check.log"
python -m pip freeze --all > "$out/packages.txt"
python - <<'PY' > "$out/runtime.json"
import json, platform, ssl, sqlite3, subprocess, sys
print(json.dumps(dict(python=sys.version, node=subprocess.check_output(["node","--version"],text=True).strip(),
                      sqlite=sqlite3.sqlite_version, openssl=ssl.OPENSSL_VERSION, platform=platform.platform(),
                      distribution=platform.freedesktop_os_release().get("PRETTY_NAME")), indent=2))
PY
bash scripts/verify.sh 2>&1 | tee "$out/test.log"
python -m conformance.measure | tee "$out/load.json"
if [[ ${WHP_TEST_NAMESPACES:-0} == 1 ]]; then
    python -m conformance.isolation | tee "$out/isolation.log"
fi
cd "$out"
sha256sum source.zip > SHA256SUMS
