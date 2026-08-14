param(
    [string]$Repo = ".",
    [switch]$NoTests,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$FixScript = Join-Path $ScriptDir "apply_pico_eval_workspace_fix.py"

if (-not (Test-Path $FixScript)) {
    throw "Missing fix script: $FixScript"
}

$ArgsList = @($FixScript, "--repo", $Repo)

if ($NoTests) {
    $ArgsList += "--no-tests"
}
if ($DryRun) {
    $ArgsList += "--dry-run"
}

$uv = Get-Command uv -ErrorAction SilentlyContinue

if ($uv) {
    & uv run python @ArgsList
} else {
    & python @ArgsList
}

exit $LASTEXITCODE
