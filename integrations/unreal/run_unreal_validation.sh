#!/usr/bin/env bash
set -uo pipefail

ASSETS_DIR="${1:?Usage: $0 <assets_dir> <project.uproject> <UnrealEditor-Cmd> [profile]}"
UPROJECT="${2:?Missing .uproject path}"
UNREAL_CMD="${3:?Missing UnrealEditor-Cmd path}"
PROFILE="${4:-unreal-static-prop}"
REPORT_DIR="${5:-./blendgate-unified-report}"

echo "[1/3] Running BlendGate batch audit..."
blendgate batch "$ASSETS_DIR" --profile "$PROFILE" --report-dir "$REPORT_DIR" --incremental --render-thumbs
BG_EXIT=$?

echo "[2/3] Running Unreal DataValidation and merging findings..."
blendgate bridge unreal \
  --uproject "$UPROJECT" \
  --unreal-cmd "$UNREAL_CMD" \
  --merge-report "$REPORT_DIR/blendgate-report.json" \
  --out "$REPORT_DIR/blendgate-unified.json" \
  --html-out "$REPORT_DIR/blendgate-unified.html"
UE_EXIT=$?

echo "[3/3] Unified HTML report: $REPORT_DIR/blendgate-unified.html"
if [ "$BG_EXIT" -ne 0 ]; then
  exit "$BG_EXIT"
fi
exit "$UE_EXIT"
