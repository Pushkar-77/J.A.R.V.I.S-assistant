$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Python = Join-Path $Root "venv\Scripts\python.exe"
$LogDir = Join-Path $Root "logs"
$PidFile = Join-Path $LogDir "jarvis.pids.json"
$HealthUrl = "http://127.0.0.1:8000/health"
$OllamaUrl = "http://127.0.0.1:11434/api/tags"

New-Item -ItemType Directory -Path $LogDir -Force | Out-Null

if (-not (Test-Path $Python)) {
    exit 1
}

function Test-Url([string]$Url) {
    try {
        $null = Invoke-RestMethod -Uri $Url -TimeoutSec 2
        return $true
    }
    catch {
        return $false
    }
}

function Test-WakeRunning {
    $procs = Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and $_.CommandLine -like "*wake_word.py*" }
    return [bool]$procs
}

$pids = @{}
if (Test-Path $PidFile) {
    try {
        $existing = Get-Content $PidFile -Raw | ConvertFrom-Json
        if ($existing.server) { $pids["server"] = [int]$existing.server }
        if ($existing.wake) { $pids["wake"] = [int]$existing.wake }
    }
    catch {}
}

# 1. Start Ollama only if installed and not already responding
if (-not (Test-Url $OllamaUrl)) {
    $ollamaCmd = Get-Command ollama -ErrorAction SilentlyContinue
    if ($ollamaCmd) {
        Start-Process -FilePath $ollamaCmd.Source `
            -ArgumentList @("serve") `
            -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $LogDir "ollama.out.log") `
            -RedirectStandardError (Join-Path $LogDir "ollama.err.log") | Out-Null
        for ($i = 0; $i -lt 15; $i++) {
            if (Test-Url $OllamaUrl) { break }
            Start-Sleep -Seconds 1
        }
    }
}

$startedSomething = $false

# 2. Start FastAPI/Uvicorn without --reload if not already running
if (-not (Test-Url $HealthUrl)) {
    $serverProc = Start-Process -FilePath $Python `
        -ArgumentList @("-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "8000") `
        -WorkingDirectory $Root `
        -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $LogDir "server.out.log") `
        -RedirectStandardError (Join-Path $LogDir "server.err.log") `
        -PassThru
    $pids["server"] = $serverProc.Id
    $startedSomething = $true

    $ready = $false
    for ($i = 0; $i -lt 30; $i++) {
        if (Test-Url $HealthUrl) {
            $ready = $true
            break
        }
        Start-Sleep -Seconds 1
    }
    if (-not $ready) {
        $pids | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8
        try {
            & $Python -c "import notifier; notifier.notify('J.A.R.V.I.S.', 'Server failed to start on port 8000. Check logs\\server.err.log.')" *> $null
        }
        catch {}
        exit 1
    }
}

# 3. Start the wake-word listener once the server is up
$wakeLog = Join-Path $LogDir "wake.out.log"
if (-not (Test-WakeRunning)) {
    Remove-Item $wakeLog -Force -ErrorAction SilentlyContinue
    $wakeProc = Start-Process -FilePath $Python `
        -ArgumentList @("-u", "wake_word.py") `
        -WorkingDirectory $Root `
        -WindowStyle Hidden `
        -RedirectStandardOutput $wakeLog `
        -RedirectStandardError (Join-Path $LogDir "wake.err.log") `
        -PassThru
    $pids["wake"] = $wakeProc.Id
    $startedSomething = $true
}

$pids | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8

# Wait for mic calibration to finish so the ready toast chime does not skew noise_rms
if ($startedSomething) {
    for ($i = 0; $i -lt 20; $i++) {
        if ((Test-Path $wakeLog) -and (Select-String -Path $wakeLog -Pattern "listening for" -Quiet -ErrorAction SilentlyContinue)) {
            break
        }
        Start-Sleep -Milliseconds 500
    }
    try {
        & $Python -c "import notifier; notifier.notify('J.A.R.V.I.S.', 'Online and listening, sir.')" *> $null
    }
    catch {}
}