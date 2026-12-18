# Per-user installer. Keeps config, keys, vocabulary, pending audio and history on updates.
[CmdletBinding()]
param([switch]$LocalText, [switch]$NoStart, [switch]$NoShortcuts, [switch]$Login,
      [switch]$Cuda, [switch]$Cpu, [switch]$Auto)
$ErrorActionPreference = 'Stop'
if (($Cuda -and $Cpu) -or ($Auto -and ($Cuda -or $Cpu))) {
    throw 'Choose only one of -Auto, -Cuda or -Cpu.'
}
if (-not [Environment]::Is64BitProcess -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
    throw 'Use 64-bit PowerShell on x64 Windows.'
}
$root = if ($env:FLOWTYPE_HOME) { [IO.Path]::GetFullPath($env:FLOWTYPE_HOME) } else {
    Join-Path $env:LOCALAPPDATA 'FlowType'
}
$source = Split-Path -Parent $PSScriptRoot
$dest = Join-Path $root 'app'
$python = Join-Path $root 'venv\Scripts\python.exe'
$pythonw = Join-Path $root 'venv\Scripts\pythonw.exe'
$null = New-Item -ItemType Directory -Force -Path $root
if (Test-Path -LiteralPath "$root\app.lock") {
    $appPid = Get-Content -LiteralPath "$root\app.lock" -TotalCount 1
    if ($appPid -match '^\d+$' -and (Get-Process -Id $appPid -ErrorAction SilentlyContinue)) {
        throw 'Quit FlowType from the tray first.'
    }
}
function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Setup failed at $Program (exit $LASTEXITCODE)." }
}
$uv = (Get-Command uv.exe -ErrorAction SilentlyContinue | Select-Object -First 1).Source
if (!$uv) {
    $tools = Join-Path $root 'tools'
    $uv = Join-Path $tools 'uv.exe'
    if (!(Test-Path -LiteralPath $uv)) {
        Write-Host 'Downloading uv for Windows x64...'
        $zip = Join-Path $root 'uv.zip'
        Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/astral-sh/uv/releases/download/0.13.17/uv-x86_64-pc-windows-msvc.zip' -OutFile $zip
        if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne '36F0B1614657755DB8782842A627BC56F293A6275CFC5D14FA2D62B215646A55') {
            throw 'Unexpected uv archive digest.'
        }
        Expand-Archive -LiteralPath $zip -DestinationPath $tools -Force
        Remove-Item -LiteralPath $zip
    }
}
function Initialize-Runtime {
    param([string]$Folder)
    $exe = Join-Path $Folder 'Scripts\python.exe'
    if (!(Test-Path -LiteralPath $exe)) {
        Invoke-Checked $uv @('venv', '--no-project', '--python', '3.12', $Folder)
    }
}
function Sync-Runtime {
    param([string]$Folder, [string[]]$Lockfiles)
    $exe = Join-Path $Folder 'Scripts\python.exe'
    Invoke-Checked $uv (@('pip', 'sync', '--python', $exe, '--only-binary', ':all:') + $Lockfiles)
}
$previous = $env:FLOWTYPE_HOME
$env:FLOWTYPE_HOME = $root
try {
    # Keep manual overrides separate from the backend that actually installed.
    $preference = Join-Path $root 'backend.preference'
    $mode = 'auto'
    if ($Cpu) { $mode = 'cpu' }
    elseif ($Cuda) { $mode = 'cuda' }
    elseif (!$Auto -and (Test-Path -LiteralPath $preference -PathType Leaf)) {
        $saved = Get-Content -LiteralPath $preference -TotalCount 1
        if ($saved -in 'cpu', 'cuda') { $mode = $saved }
    }
    Initialize-Runtime "$root\venv"
    $useCuda = $mode -eq 'cuda'
    if ($mode -eq 'auto') {
        Write-Host 'Checking for a compatible NVIDIA GPU...'
        try {
            # Run before downloading PyTorch. Only a successful probe opts in.
            & $python -I -S "$PSScriptRoot\gpu_probe.py"
            $useCuda = $LASTEXITCODE -eq 0
        } catch {
            Write-Warning 'GPU detection failed. Continuing with CPU recognition.'
        }
    }
    $base = "$PSScriptRoot\requirements.lock"
    if ($useCuda) {
        Write-Host 'Installing NVIDIA CUDA with CPU fallback (about 6.9 GB extra on first install).'
        try {
            Sync-Runtime "$root\venv" @($base, "$PSScriptRoot\requirements-cuda.txt")
            Invoke-Checked $python @('-X', 'utf8', "$PSScriptRoot\cuda_asr.py", '--download')
        } catch {
            if ($mode -ne 'auto') { throw }
            Write-Warning 'NVIDIA setup failed. Switching to CPU. Run Install.cmd again to retry.'
            $useCuda = $false
        }
    }
    if (!$useCuda) {
        Write-Host 'Installing CPU speech recognition.'
        Sync-Runtime "$root\venv" @($base)
    }
    # Both backends need a working offline CPU model. Never suppress its errors.
    Invoke-Checked $python @('-X', 'utf8', "$PSScriptRoot\recognizer.py", '--download')
    if ($LocalText) {
        $optional = Join-Path $root 'local-model'
        $null = New-Item -ItemType Directory -Force -Path $optional
        Initialize-Runtime "$optional\venv"
        Sync-Runtime "$optional\venv" "$PSScriptRoot\requirements-text.txt"
        Push-Location -LiteralPath $optional
        try {
            Invoke-Checked "$optional\venv\Scripts\python.exe" @('-X', 'utf8', "$PSScriptRoot\text_model.py", '--download')
        } finally { Pop-Location }
    }
    foreach ($sub in 'Service', 'Windows', 'Scripts') {
        $null = New-Item -ItemType Directory -Force -Path "$dest\$sub"
        $files = Get-ChildItem -LiteralPath "$source\$sub" -Filter '*.py' -File
        foreach ($file in $files) {
            if ($file.Name -like 'test_*' -or ($sub -eq 'Scripts' -and $file.Name -ne 'local_model.py')) { continue }
            Copy-Item -LiteralPath $file.FullName -Destination "$dest\$sub" -Force
        }
    }
    Invoke-Checked $python @('-X', 'utf8', "$dest\Service\storage.py")
    Invoke-Checked $python @('-X', 'utf8', "$dest\Windows\main.py", '--icon', "$root\FlowType.ico")
    $enabled = Join-Path $root 'cuda.enabled'
    if ($useCuda) {
        $null = New-Item -ItemType File -Path $enabled -Force
    } elseif (Test-Path -LiteralPath $enabled -PathType Leaf) {
        Remove-Item -LiteralPath $enabled
    }
    if ($Cpu -or $Cuda) {
        Set-Content -LiteralPath $preference -Value $mode -Encoding ASCII
    } elseif ($Auto -and (Test-Path -LiteralPath $preference -PathType Leaf)) {
        Remove-Item -LiteralPath $preference
    }
    $entry = '-X utf8 "' + $dest + '\Windows\main.py"'
    if (!$NoShortcuts) {
        $shell = New-Object -ComObject WScript.Shell
        foreach ($folder in 'Programs', 'Startup') {
            if ($folder -eq 'Startup' -and !$Login) { continue }
            $link = $shell.CreateShortcut((Join-Path $shell.SpecialFolders.Item($folder) 'FlowType.lnk'))
            $link.TargetPath = $pythonw
            $link.WorkingDirectory = $dest
            $link.Arguments = $entry
            if ($folder -eq 'Startup') { $link.Arguments += ' --background' }
            $link.IconLocation = "$root\FlowType.ico,0"
            $link.Save()
        }
    }
    Write-Host "Installed FlowType in $root. Use Right Ctrl to start and stop."
    if (!$NoStart) {
        # pythonw has no console. The interactive first run should show the hub.
        Start-Process -FilePath $pythonw -ArgumentList $entry -WorkingDirectory $dest -WindowStyle Normal
    }
} finally {
    $env:FLOWTYPE_HOME = $previous
}
