# Both suites use temporary databases. Run each in a fresh Python process.
param([string]$Python = "$env:LOCALAPPDATA\FlowType\venv\Scripts\python.exe")
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$priorPath = $env:PYTHONPATH
$priorPlatform = $env:QT_QPA_PLATFORM
try {
    $env:QT_QPA_PLATFORM = 'offscreen'
    $env:PYTHONPATH = Join-Path $root 'Service'
    foreach ($suite in 'Tests', 'Windows') {
        & $Python -X utf8 -m unittest discover -s "$root\$suite" -p 'test_*.py'
        if ($LASTEXITCODE) { throw "$suite failed." }
    }
} finally {
    $env:PYTHONPATH = $priorPath
    $env:QT_QPA_PLATFORM = $priorPlatform
}
