# AId one-line installer for Windows (PowerShell):
#   irm https://github.com/elipinals12/AId/releases/latest/download/install.ps1 | iex
# Downloads AId.exe and opens it. AId then installs itself (Start menu + Desktop icon)
# and gets its AI model by itself (first launch only).
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'  # the progress bar makes downloads ~10x slower
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$dir = Join-Path $env:LOCALAPPDATA 'Programs\AId'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$exe = Join-Path $dir 'AId.exe'
Get-Process AId -ErrorAction SilentlyContinue | Stop-Process -Force
Write-Host "`n  Downloading AId... (a few hundred MB, please wait)"
Invoke-WebRequest 'https://github.com/elipinals12/AId/releases/latest/download/AId.exe' -OutFile $exe -UseBasicParsing
Unblock-File $exe
Write-Host "  Opening AId. It adds itself to the Start menu and Desktop."
Start-Process $exe
Write-Host "  Done. The first time, AId downloads its brain (a few GB). A bar shows the progress.`n"
