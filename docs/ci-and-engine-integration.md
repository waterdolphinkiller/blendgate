# CI/CD, Perforce, NAS & Unreal Engine Integration Guide

## GitHub Actions & GitLab CI

- Copy `integrations/github-actions/blendgate-gate.yml` into `.github/workflows/` for automatic PR asset gating with changed-file filtering, HTML delivery report artifacts, and SARIF 2.1.0 Code Scanning uploads.
- Copy `integrations/gitlab-ci/.gitlab-ci.blendgate.yml` for GitLab CI pipelines.

## Perforce (Helix Core) & NAS Drop Folders

- Use `integrations/perforce/p4-submit-trigger.py` as a `change-content` pre-submit trigger.
- For shared studio NAS folders without version control, run the zero-dependency polling watcher:
  ```bash
  blendgate watch //NAS/Drops/Props --profile unreal-static-prop --report-dir //NAS/Drops/Reports --interval 5
  ```

## Unreal Engine DataValidation Bridge

BlendGate complements Unreal Engine's native `DataValidation` commandlet by merging both reports into one HTML/JSON delivery packet:

```bash
blendgate bridge unreal \
  --uproject ./MyGame.uproject \
  --unreal-cmd "C:/Program Files/Epic Games/UE_5.5/Engine/Binaries/Win64/UnrealEditor-Cmd.exe" \
  --merge-report ./blendgate-report/blendgate-report.json \
  --out ./blendgate-report/unified.json \
  --html-out ./blendgate-report/unified.html
```

See ready-to-use wrapper scripts in `integrations/unreal/run_unreal_validation.ps1` and `run_unreal_validation.sh`.
