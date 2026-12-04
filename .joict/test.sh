#!/usr/bin/env bash
# Upstream's own tests (.github/workflows/test.yml), plus ours from the patches.
set -euo pipefail
cd "$1"
python -m pip install -q -r requirements.txt -r tests/requirements.txt
./plextraktsync.sh info
pytest -q
