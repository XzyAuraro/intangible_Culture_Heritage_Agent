param(
    [ValidateRange(1024, 65535)]
    [int]$Port = 8020,
    [switch]$Background
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$Python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $Python)) {
    throw 'Create .venv and install requirements.txt before starting.'
}
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    throw "Port $Port is in use. Choose another port with -Port."
}

# Local design review must never connect to the physical robot endpoint.
$env:ENABLE_STACKCHAN_MCP_BRIDGE = 'false'
$env:RATE_LIMIT_PER_MINUTE = '600'
$env:AI_RATE_LIMIT_PER_MINUTE = '60'
Write-Host "Local preview: http://127.0.0.1:$Port/"
if ($Background) {
    $OutputDir = Join-Path $PSScriptRoot 'output'
    New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null
    $Server = Start-Process -FilePath $Python -ArgumentList @('-m', 'uvicorn', 'app:app', '--host', '127.0.0.1', '--port', [string]$Port) `
        -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $OutputDir "local-$Port.log") `
        -RedirectStandardError (Join-Path $OutputDir "local-$Port.err")
    for ($Attempt = 0; $Attempt -lt 50; $Attempt++) {
        try {
            $Health = Invoke-RestMethod "http://127.0.0.1:$Port/api/health" -TimeoutSec 1
            if ($Health.status -eq 'ok') {
                Write-Host "Local server started in background (PID $($Server.Id)); StackChan hardware bridge is disabled."
                return
            }
        } catch { Start-Sleep -Milliseconds 200 }
    }
    throw "Local startup did not finish. Check output/local-$Port.err."
}
Write-Host 'StackChan hardware bridge is disabled. Press Ctrl+C to stop.'
& $Python -m uvicorn app:app --host 127.0.0.1 --port $Port
