# Speak directly into temporary WAV files. No microphone, user history or cloud calls.
param([string]$Python = "$env:LOCALAPPDATA\FlowType\venv\Scripts\python.exe", [switch]$Cuda)
$ErrorActionPreference = 'Stop'
$voice = New-Object -ComObject SAPI.SpVoice
$cases = @(
    @{id = '409'; text = 'The quick brown fox jumps over the lazy dog.'},
    @{id = '804'; text = '明天下午三点我们一起开会。'},
    @{id = '804'; text = '明天下午和 Alex review 一下 API。'}
)
$files = @()
try {
    foreach ($case in $cases) {
        $voices = $voice.GetVoices("Language=$($case.id)")
        if ($voices.Count -eq 0) {
            Write-Warning "Skipping speech sample. Missing SAPI voice for language $($case.id)."
            continue
        }
        Write-Host "Reference  $($case.text)"
        $voice.Voice = $voices.Item(0)
        $file = Join-Path ([IO.Path]::GetTempPath()) ("flowtype-" + [guid]::NewGuid() + ".wav")
        $files += $file
        $stream = New-Object -ComObject SAPI.SpFileStream
        $stream.Format.Type = 18 # SAFT16kHz16BitMono
        $stream.Open($file, 3, $false)
        try {
            $voice.AudioOutputStream = $stream
            [void]$voice.Speak($case.text)
        } finally {
            $stream.Close()
        }
    }
    if (!$files.Count) { throw 'Install an English (US) or Mandarin (China) desktop voice first.' }
    $options = @()
    if ($Cuda) { $options += '--cuda' }
    & $Python -X utf8 "$PSScriptRoot\recognizer.py" @options --test-wav @files
    if ($LASTEXITCODE) { throw 'Offline speech check failed.' }
} finally {
    foreach ($file in $files) { Remove-Item -LiteralPath $file -ErrorAction SilentlyContinue }
}
