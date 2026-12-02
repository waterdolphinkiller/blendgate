<#
.SYNOPSIS
    Run BlendGate pre-export audit + Unreal Engine DataValidation and merge into one HTML/JSON report.
#>
param(
    [Parameter(Mandatory=$true)][string]$AssetsDir,
    [Parameter(Mandatory=$true)][string]$UProject,
    [Parameter(Mandatory=$true)][string]$UnrealEditorCmd,
    [string]$Profile = "unreal-static-prop",
    [string]$ReportDir = ".\blendgate-unified-report"
)

$ErrorActionPreference = "Continue"

Write-Host "[1/3] Running BlendGate pre-export audit on $AssetsDir ..."
blendgate batch $AssetsDir --profile $Profile --report-dir $ReportDir --incremental --render-thumbs
$bgExit = $LASTEXITCODE

Write-Host "[2/3] Running Unreal Engine DataValidation & merging into unified report ..."
blendgate bridge unreal `
    --uproject $UProject `
    --unreal-cmd $UnrealEditorCmd `
    --merge-report "$ReportDir\blendgate-report.json" `
    --out "$ReportDir\blendgate-unified.json" `
    --html-out "$ReportDir\blendgate-unified.html"
$ueExit = $LASTEXITCODE

Write-Host "[3/3] Unified report written to $ReportDir\blendgate-unified.html"
if ($bgExit -ne 0) { exit $bgExit }
exit $ueExit
