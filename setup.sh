#!/usr/bin/env bash
# One-command setup for running TabFM checks on CPU.
# Creates ./.venv and installs TabFM with the PyTorch backend.
set -euo pipefail
cd "$(dirname "$0")"

python3 -m venv .venv
./.venv/bin/pip install --upgrade pip

# CPU-only torch wheel (much smaller than the default CUDA build).
# For NVIDIA GPU support, replace this line with: ./.venv/bin/pip install torch
./.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cpu

./.venv/bin/pip install -r requirements.txt

echo
echo "Setup complete. Try it:"
echo "  ./.venv/bin/python check_tabfm.py --csv examples/penguins.csv --target species"
