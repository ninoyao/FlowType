# Read only installation health. Never open audio, history, keys or the clipboard.
$ErrorActionPreference = 'Stop'
$root = if ($env:FLOWTYPE_HOME) { $env:FLOWTYPE_HOME } else { Join-Path $env:LOCALAPPDATA 'FlowType' }
foreach ($name in 'app\Windows\main.py', 'app\Service\server.py', 'venv\Scripts\python.exe') {
    if (!(Test-Path -LiteralPath "$root\$name")) { throw "Missing $name. Run install.ps1." }
}
$python = "$root\venv\Scripts\python.exe"
& $python -X utf8 -c "import PySide6.QtWidgets, fastapi, sherpa_onnx, sounddevice, soxr, win32gui, pycaw.pycaw, rapidocr_onnxruntime"
if ($LASTEXITCODE) { throw 'Dependency check failed. Run install.ps1.' }
& $python -X utf8 "$root\app\Windows\recognizer.py" --verify
if ($LASTEXITCODE) { throw 'Model verification failed. Run install.ps1.' }
if (Test-Path -LiteralPath "$root\cuda.enabled" -PathType Leaf) {
    & $python -X utf8 "$root\app\Windows\cuda_asr.py"
    if ($LASTEXITCODE) { throw 'GPU model verification failed. Run install.ps1 -Cuda.' }
}
if (!(Test-Path -LiteralPath "$root\status.json")) {
    Write-Host 'Files verified. Launch FlowType to check the running app.'
    exit 2
}
$status = Get-Content -LiteralPath "$root\status.json" -Raw | ConvertFrom-Json
if (!(Get-Process -Id $status.pid -ErrorAction SilentlyContinue)) {
    Write-Host 'Files verified. App is not running.'
    exit 2
}
$status | Select-Object service, asrDevice, cudaFallback, gpuIdleMinutes, gpuState, hotkey, recording, audioActive, lastDelivery, localTextReady, cloudConfigured
if ($status.gpuState -eq 'sleeping') {
    Write-Host 'The speech model is in system memory. Starting dictation wakes it automatically.'
}
if ($status.cudaFallback) {
    Write-Host 'Using CPU fallback. Check the NVIDIA driver and free VRAM, then restart FlowType.'
}
if (!$status.service -or !$status.hotkey) {
    Write-Host 'Model or shortcut not ready. Allow startup to finish and try again.'
    exit 2
}
Write-Host 'App and shortcut ready. Verify the microphone and paste separately in a blank document.'
