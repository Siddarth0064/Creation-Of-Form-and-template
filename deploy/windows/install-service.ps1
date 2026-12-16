<#
.SYNOPSIS
Installs, restarts, or removes the OTCS Form Template Generator Windows service using NSSM.

.PARAMETER Action
Operation to perform: install, uninstall, or status.

.PARAMETER ServiceName
Windows Service name (default: OtcsFormGenApi).

.PARAMETER InstallDir
Root deployment folder containing venv\Scripts\uvicorn.exe, .env, and logs\ (default: C:\opt\otcs-form-gen).

.PARAMETER BindHost
TCP bind address (default: 0.0.0.0).

.PARAMETER Port
TCP listen port (default: 8000).

.PARAMETER Workers
Number of Uvicorn worker processes (default: 2).
#>
[CmdletBinding()]
param(
    [ValidateSet("install", "uninstall", "status")]
    [string]$Action = "install",
    [string]$ServiceName = "OtcsFormGenApi",
    [string]$InstallDir = "C:\opt\otcs-form-gen",
    [string]$BindHost = "0.0.0.0",
    [int]$Port = 8000,
    [int]$Workers = 2,
    [string]$NssmPath = "nssm.exe"
)

$ErrorActionPreference = "Stop"

function Resolve-Nssm {
    param([string]$Candidate)
    $cmd = Get-Command $Candidate -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $fallback = "C:\Program Files\nssm\nssm.exe"
    if (Test-Path $fallback) { return $fallback }
    throw "NSSM executable not found ('$Candidate' or '$fallback'). Download NSSM from https://nssm.cc/download and place it in PATH."
}

if ($Action -eq "status") {
    Get-Service -Name $ServiceName -ErrorAction Stop | Format-Table Name, Status, StartType
    exit 0
}

$Nssm = Resolve-Nssm -Candidate $NssmPath

if ($Action -eq "uninstall") {
    $existing = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
    if ($existing) {
        if ($existing.Status -ne "Stopped") {
            Stop-Service -Name $ServiceName -Force
        }
        & $Nssm remove $ServiceName confirm
        if ($LASTEXITCODE -ne 0) { throw "NSSM failed to remove service '$ServiceName'." }
        Write-Host "Service '$ServiceName' removed."
    } else {
        Write-Host "Service '$ServiceName' does not exist."
    }
    exit 0
}

$PythonExe = Join-Path $InstallDir "venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    throw "Virtual environment python not found at '$PythonExe'. Create the venv and install otcs-form-gen first."
}

$LogDir = Join-Path $InstallDir "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

$StdoutLog = Join-Path $LogDir "service-stdout.log"
$StderrLog = Join-Path $LogDir "service-stderr.log"
$UvicornArgs = "-m uvicorn otcs_form_gen.api.app:app --host $BindHost --port $Port --workers $Workers"

$existingSvc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($existingSvc) {
    if ($existingSvc.Status -ne "Stopped") {
        Stop-Service -Name $ServiceName -Force
    }
    & $Nssm set $ServiceName Application $PythonExe
    & $Nssm set $ServiceName AppParameters $UvicornArgs
} else {
    & $Nssm install $ServiceName $PythonExe $UvicornArgs
}
if ($LASTEXITCODE -ne 0) { throw "NSSM failed to register service '$ServiceName'." }

& $Nssm set $ServiceName AppDirectory $InstallDir
& $Nssm set $ServiceName DisplayName "OTCS Dynamic Form Template API"
& $Nssm set $ServiceName Description "FastAPI service for dynamic OTCS Form Template creation, publish, and verify endpoints."
& $Nssm set $ServiceName Start SERVICE_AUTO_START
& $Nssm set $ServiceName AppStdout $StdoutLog
& $Nssm set $ServiceName AppStderr $StderrLog
& $Nssm set $ServiceName AppRotateFiles 1
& $Nssm set $ServiceName AppRotateBytes 10485760

Start-Service -Name $ServiceName
Get-Service -Name $ServiceName | Format-Table Name, Status, StartType
Write-Host "Service '$ServiceName' is running on http://${BindHost}:${Port}/health"
