param(
    [string]$ProfileDirectory = $(if ($env:HERMES_HOME) { $env:HERMES_HOME } else { Join-Path $env:LOCALAPPDATA 'hermes' }),
    [string]$PythonExe,
    [switch]$CheckOnly,
    [Parameter(ValueFromRemainingArguments=$true)][string[]]$HermesArgs
)
$ErrorActionPreference = 'Stop'
$sourceRoot = $PSScriptRoot
if (-not (Test-Path -LiteralPath (Join-Path $ProfileDirectory 'config.yaml'))) {
    throw 'Hermes profile config.yaml not found. Pass -ProfileDirectory explicitly.'
}
if (-not $PythonExe) {
    # Read PM's committed environment records; never use the metadata test venv.
    $records = @()
    $installs = Join-Path $ProfileDirectory 'installs'
    foreach ($install in @(Get-ChildItem -LiteralPath $installs -Directory -ErrorAction SilentlyContinue)) {
        $factsPath = Join-Path $install.FullName 'facts.json'
        if (-not (Test-Path -LiteralPath $factsPath)) { continue }
        $facts = Get-Content -LiteralPath $factsPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $environment = $facts.packages.venv.environment
        if (-not $environment) { continue }
        $resolvedEnvironment = [System.IO.Path]::GetFullPath([string]$environment)
        $generations = [System.IO.Path]::GetFullPath((Join-Path $install.FullName 'environments')).TrimEnd('\') + '\'
        if (-not $resolvedEnvironment.StartsWith($generations, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw 'PM environment record points outside its install. Repair the install first.'
        }
        $candidate = Join-Path $resolvedEnvironment 'Scripts/python.exe'
        if (Test-Path -LiteralPath $candidate) { $records += $candidate }
    }
    if ($records.Count -ne 1) {
        throw 'A single committed PM runtime could not be selected. Pass -PythonExe with the intended PM runtime.'
    }
    $PythonExe = $records[0]
}
if (-not (Test-Path -LiteralPath $PythonExe)) { throw 'Selected Python executable does not exist.' }
Push-Location -LiteralPath $sourceRoot
$previousHome = $env:HERMES_HOME
try {
    # Keep import validation independent of the live profile's writable PM locks.
    $checkHome = Join-Path $sourceRoot 'work/cli-import-check'
    New-Item -ItemType Directory -Path $checkHome -Force | Out-Null
    $env:HERMES_HOME = $checkHome
    & $PythonExe -B -c "import prompt_toolkit, mcp, cli; print('CLI imports OK; prompt_toolkit ' + prompt_toolkit.__version__)"
    if ($LASTEXITCODE -ne 0) { throw 'CLI dependencies are incomplete in the selected runtime.' }
    $env:HERMES_HOME = $ProfileDirectory
    Write-Host "Hermes source: $sourceRoot"
    Write-Host "Hermes Python: $PythonExe"
    if (-not $CheckOnly) {
        & $PythonExe -B -m hermes_cli.main --cli @HermesArgs
        if ($LASTEXITCODE -ne 0) { throw "Hermes exited with code $LASTEXITCODE" }
    }
} finally {
    if ($null -eq $previousHome) { Remove-Item Env:HERMES_HOME -ErrorAction SilentlyContinue }
    else { $env:HERMES_HOME = $previousHome }
    Pop-Location
}
