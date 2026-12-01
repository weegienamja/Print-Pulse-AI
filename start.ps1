param([switch]$PrepareOnly, [switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
# Desktop launchers can inherit PowerShell 7's module path when starting Windows PowerShell.
$builtInModules = Join-Path $PSHOME 'Modules'
$env:PSModulePath = (@($builtInModules) + @($env:PSModulePath -split ';' | Where-Object { $_ -and $_ -ne $builtInModules })) -join ';'
Import-Module (Join-Path $builtInModules 'Microsoft.PowerShell.Utility\Microsoft.PowerShell.Utility.psd1') -ErrorAction Stop
Set-Location -LiteralPath $PSScriptRoot
$runtime = if ($env:PRINTPULSE_HOME) { $env:PRINTPULSE_HOME } else { Join-Path $env:LOCALAPPDATA 'PrintPulseAI' }
$env:PRINTPULSE_HOME = $runtime
$env:UV_PROJECT_ENVIRONMENT = Join-Path $runtime 'venv'
$env:NEXT_TELEMETRY_DISABLED = '1'
$frontend = Join-Path $runtime 'frontend'
$python = Join-Path $env:UV_PROJECT_ENVIRONMENT 'Scripts\python.exe'
New-Item -Path $frontend -ItemType Directory -Force | Out-Null
function Test-Stamp($Path, $Value) {
    (Test-Path -LiteralPath $Path) -and ((Get-Content -LiteralPath $Path -Raw).Trim() -eq $Value)
}
$dbStamp = Join-Path $runtime 'python.lock.sha256'
$lockHash = (Get-FileHash -LiteralPath 'uv.lock').Hash
if (!(Test-Path -LiteralPath $python) -or !(Test-Stamp $dbStamp $lockHash)) {
    uv sync --locked --no-dev
    if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed.' }
    Set-Content -LiteralPath $dbStamp -Value $lockHash
}
$src = Join-Path $PSScriptRoot 'frontend'
$sourceFiles = @(Get-ChildItem -LiteralPath (Join-Path $src 'app') -File -Recurse) +
               @(Get-ChildItem -LiteralPath $src -File | Where-Object { $_.Name -in @('next.config.mjs','package.json','package-lock.json','tsconfig.json') })
$hash = ($sourceFiles | Sort-Object FullName | ForEach-Object { $_.FullName.Substring($src.Length) + (Get-FileHash -LiteralPath $_.FullName).Hash }) -join '|'
$uiStamp = Join-Path $runtime 'frontend.sha256'
if (!(Test-Path -LiteralPath (Join-Path $frontend 'out\index.html')) -or !(Test-Stamp $uiStamp $hash)) {
    foreach ($item in $sourceFiles) {
        $dest = Join-Path $frontend $item.FullName.Substring($src.Length+1)
        New-Item -Path (Split-Path -Parent $dest) -ItemType Directory -Force | Out-Null
        Copy-Item -LiteralPath $item.FullName -Destination $dest -Force
    }
    Push-Location -LiteralPath $frontend
    try {
        $nodeStamp = Join-Path $runtime 'npm.lock.sha256'
        $nodeHash = (Get-FileHash -LiteralPath 'package-lock.json').Hash
        if (!(Test-Path -LiteralPath 'node_modules/next/package.json') -or !(Test-Stamp $nodeStamp $nodeHash)) {
            npm.cmd ci --no-audit --no-fund
            if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
            Set-Content -LiteralPath $nodeStamp -Value $nodeHash
        }
        npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw 'Dashboard build failed.' }
    } finally { Pop-Location }
    Set-Content -LiteralPath $uiStamp -Value $hash
}
if ($PrepareOnly) { return }
$localUrl = 'http://127.0.0.1:8786'
try { $running = Invoke-RestMethod -Uri "$localUrl/api/health" -TimeoutSec 2 } catch { $running = $null }
if ($running.service -eq 'PrintPulse AI') {
    if (!$NoBrowser) { Start-Process $localUrl }
    Write-Host "PrintPulse is already running at $localUrl"
    return
}
Write-Host "PrintPulse AI is available at $localUrl once startup completes. Press Ctrl+C to stop."
if (!$NoBrowser) {
    Start-Job -ArgumentList $localUrl -ScriptBlock {
        param($url)
        for ($n=0; $n -lt 25; $n++) {
            try {
                $health = Invoke-RestMethod -Uri "$url/api/health" -TimeoutSec 1
                if ($health.service -eq 'PrintPulse AI') { Start-Process $url; return }
            } catch {}
            Start-Sleep -Milliseconds 450
        }
    } | Out-Null
}
& $python -m printpulse
exit $LASTEXITCODE
