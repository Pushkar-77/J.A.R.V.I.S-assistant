$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$PidFile = Join-Path $Root "logs\jarvis.pids.json"
$killed = @()

# 1. Stop saved PID trees only if they still belong to Python
if (Test-Path $PidFile) {
    try {
        $saved = Get-Content $PidFile -Raw | ConvertFrom-Json
        foreach ($prop in $saved.PSObject.Properties) {
            $procId = [int]$prop.Value
            $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
            if ($proc -and $proc.ProcessName -match '^pythonw?$') {
                taskkill /PID $procId /T /F *> $null
                $killed += "$($prop.Name) (PID $procId)"
            }
        }
    }
    catch {}
    Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
}

# 2. Catch any manually started or orphaned Uvicorn / wake-word processes
$extras = Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" -ErrorAction SilentlyContinue |
Where-Object {
    $_.CommandLine -and (
        $_.CommandLine -like "*wake_word.py*" -or
        $_.CommandLine -like "*uvicorn*main:app*"
    )
}

foreach ($p in $extras) {
    taskkill /PID $p.ProcessId /T /F *> $null
    $killed += "orphan (PID $($p.ProcessId))"
}

if ($killed.Count -gt 0) {
    Write-Output ("Stopped: " + ($killed -join ", "))
}
else {
    Write-Output "No J.A.R.V.I.S. background processes were running."
}