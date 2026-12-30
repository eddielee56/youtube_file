#!/usr/bin/env bash
# Match the Windows launcher: resolve the runtime, invoke V43, and preserve its exit code.
set -euo pipefail
mode=${1:-weekly}
case "$mode" in
    weekly|dry-run|status) ;;
    *) echo "Usage: $0 [weekly|dry-run|status]" >&2; exit 2 ;;
esac
source_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
python=${AUTORENDER_PYTHON:-python3.12}
export PYTHONUTF8=1
runtime=$("$python" -B -c 'import sys; sys.path.insert(0, sys.argv[1]); import autorender_v43; print(autorender_v43.ROOT)' "$source_root")
cd -- "$runtime"
mkdir -p logs
stamp=$(date +%Y%m%d_%H%M%S)
echo "V4.3 runtime: $runtime"
"$python" -B "$runtime/autorender_v43.py" "$mode" 2>&1 | tee "logs/v43_${mode}_${stamp}.log"
