# ==============================================================================
# Phase 7.3.1 — Hardened Standalone Rollback Orchestrator (PowerShell 5.1 -> EC2)
#
# NOT EXECUTED AUTOMATICALLY. Local development & validation artifact only.
# Usable from a fresh PowerShell session using the exact deployment timestamp.
# ==============================================================================

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$KeyPath,

    [string]$DeployTs = "",
    [string]$Ec2Host = "ubuntu@13.238.195.73",
    [string]$BaseUrl = "http://13.238.195.73",
    [string]$PhaseDir = $PSScriptRoot,
    [string]$TsStateFile = (Join-Path $env:LOCALAPPDATA "CloudHPCDeploy\last_deploy_ts.txt"),
    [string]$Reason = "manual_rollback"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Assert-SafeHostSpec {
    param([Parameter(Mandatory = $true)][string]$HostSpec)
    if ($HostSpec -notmatch '^[a-zA-Z0-9._-]+@[a-zA-Z0-9.-]+$' -or $HostSpec.StartsWith('-')) {
        throw "Invalid Ec2Host specification: '$HostSpec'"
    }
}

function Assert-SafeBaseUrl {
    param([Parameter(Mandatory = $true)][string]$Url)
    if ($Url -notmatch '^https?://[a-zA-Z0-9.-]+(:\d{1,5})?$') {
        throw "Invalid BaseUrl specification: '$Url'"
    }
}

function Assert-DeployTimestamp {
    param([Parameter(Mandatory = $true)][string]$Ts)
    if ($Ts -notmatch '^\d{8}_\d{6}$') {
        throw "Invalid DeployTs '$Ts'. Expected YYYYMMDD_HHMMSS."
    }
    try {
        $null = [datetime]::ParseExact($Ts, "yyyyMMdd_HHmmss", [System.Globalization.CultureInfo]::InvariantCulture)
    } catch {
        throw "Invalid DeployTs calendar value '$Ts'."
    }
}

function Assert-SafeReason {
    param([Parameter(Mandatory = $true)][string]$Val)
    if ($Val -notmatch '^[a-zA-Z0-9._:-]{1,64}$') {
        throw "Invalid rollback reason (allowed: [a-zA-Z0-9._:-], max 64 chars): '$Val'"
    }
}

function ConvertTo-PosixSingleQuoted {
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string]$Value)
    return "'" + $Value.Replace("'", "'`"`'`"`'") + "'"
}

function Get-FileSha256Lower {
    param([Parameter(Mandatory = $true)][string]$Path)
    return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant()
}

function Invoke-SshCommand {
    param(
        [Parameter(Mandatory = $true)][string]$RemoteCommand,
        [switch]$CaptureOutput
    )
    $sshArgs = @(
        "-i", $KeyPath,
        "-o", "BatchMode=yes",
        "-o", "IdentitiesOnly=yes",
        "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=10",
        "-o", "ServerAliveCountMax=3",
        "--",
        $Ec2Host,
        $RemoteCommand
    )
    if ($CaptureOutput) {
        $out = & ssh.exe @sshArgs
        $rc = $LASTEXITCODE
        if ($rc -ne 0) {
            throw "Remote SSH command failed with exit code $rc"
        }
        return ($out -join "`n")
    } else {
        & ssh.exe @sshArgs
        $rc = $LASTEXITCODE
        if ($rc -ne 0) {
            throw "Remote SSH command failed with exit code $rc"
        }
    }
}

function Invoke-ScpUpload {
    param(
        [Parameter(Mandatory = $true)][string[]]$LocalPaths,
        [Parameter(Mandatory = $true)][string]$RemoteDestDir
    )
    if ($RemoteDestDir -notmatch '^/[a-zA-Z0-9._/-]+$' -or $RemoteDestDir.Contains('..')) {
        throw "Invalid remote SCP destination directory: $RemoteDestDir"
    }
    $scpArgs = @(
        "-i", $KeyPath,
        "-o", "BatchMode=yes",
        "-o", "IdentitiesOnly=yes",
        "-o", "ConnectTimeout=15",
        "--"
    ) + $LocalPaths + @("${Ec2Host}:${RemoteDestDir}/")

    & scp.exe @scpArgs
    $rc = $LASTEXITCODE
    if ($rc -ne 0) {
        throw "scp.exe upload to '$RemoteDestDir' failed with exit code $rc"
    }
}

function Invoke-HttpGet {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [int]$TimeoutSeconds = 10
    )
    $body = & curl.exe -fsS --max-time $TimeoutSeconds -- $Url
    $rc = $LASTEXITCODE
    if ($rc -ne 0) {
        throw "HTTP GET failed for '$Url' (curl exit code $rc)"
    }
    return ($body -join "`n")
}

# --- Main ---
Assert-SafeHostSpec -HostSpec $Ec2Host
Assert-SafeBaseUrl -Url $BaseUrl
Assert-SafeReason -Val $Reason

if (-not (Test-Path -LiteralPath $KeyPath -PathType Leaf)) {
    throw "SSH private key file not found (path redacted from detailed logs)."
}

if ([string]::IsNullOrWhiteSpace($DeployTs)) {
    if (-not (Test-Path -LiteralPath $TsStateFile -PathType Leaf)) {
        throw "No -DeployTs provided and timestamp state file missing: $TsStateFile"
    }
    $DeployTs = (Get-Content -LiteralPath $TsStateFile -Raw).Trim()
}
Assert-DeployTimestamp -Ts $DeployTs

$LocalHelper = Join-Path $PhaseDir "lib\deploy_helper.py"
$LocalRollbackSh = Join-Path $PhaseDir "bash\05_rollback.sh"
if (-not (Test-Path -LiteralPath $LocalHelper -PathType Leaf)) {
    throw "Missing hardened Python helper: $LocalHelper"
}
if (-not (Test-Path -LiteralPath $LocalRollbackSh -PathType Leaf)) {
    throw "Missing hardened rollback script: $LocalRollbackSh"
}

$RemoteToolsRoot = "/home/ubuntu/backups/deploy_tools_7_3_1"
$RemoteBashDir = "$RemoteToolsRoot/bash"
$RemoteLibDir = "$RemoteToolsRoot/lib"

Write-Host "=== Syncing verified rollback tools to EC2 ==="
$mkdirCmd = "umask 077 && mkdir -p " + (ConvertTo-PosixSingleQuoted $RemoteBashDir) + " " + (ConvertTo-PosixSingleQuoted $RemoteLibDir) + " && chmod 700 " + (ConvertTo-PosixSingleQuoted $RemoteToolsRoot) + " " + (ConvertTo-PosixSingleQuoted $RemoteBashDir) + " " + (ConvertTo-PosixSingleQuoted $RemoteLibDir)
Invoke-SshCommand -RemoteCommand $mkdirCmd
Invoke-ScpUpload -LocalPaths @($LocalHelper) -RemoteDestDir $RemoteLibDir
Invoke-ScpUpload -LocalPaths @($LocalRollbackSh) -RemoteDestDir $RemoteBashDir

$expectedHashes = [ordered]@{
    "$RemoteLibDir/deploy_helper.py" = (Get-FileSha256Lower -Path $LocalHelper)
    "$RemoteBashDir/05_rollback.sh"  = (Get-FileSha256Lower -Path $LocalRollbackSh)
}
foreach ($remoteFile in $expectedHashes.Keys) {
    $shaCmd = "chmod 700 " + (ConvertTo-PosixSingleQuoted $remoteFile) + " && sha256sum " + (ConvertTo-PosixSingleQuoted $remoteFile) + " | awk '{print `$1}'"
    $remoteSha = (Invoke-SshCommand -RemoteCommand $shaCmd -CaptureOutput).Trim().ToLowerInvariant()
    if ($remoteSha -ne $expectedHashes[$remoteFile]) {
        throw "Rollback tool integrity mismatch for $remoteFile"
    }
}

Write-Host "=== Executing standalone hardened rollback for DEPLOY_TS=$DeployTs (reason=$Reason) ==="
$rbCmd = "bash " + (ConvertTo-PosixSingleQuoted "$RemoteBashDir/05_rollback.sh") +
    " " + (ConvertTo-PosixSingleQuoted $DeployTs) +
    " --reason " + (ConvertTo-PosixSingleQuoted $Reason)
Invoke-SshCommand -RemoteCommand $rbCmd

Write-Host "=== Post-rollback external verification ==="
$healthRaw = Invoke-HttpGet -Url "$BaseUrl/api/health"
$healthObj = $healthRaw | ConvertFrom-Json
if ($healthObj.status -ne "healthy") {
    throw "Post-rollback /api/health status is '$($healthObj.status)', expected 'healthy'"
}
$sysRaw = Invoke-HttpGet -Url "$BaseUrl/api/system"
$uiHtml = Invoke-HttpGet -Url "$BaseUrl/"
Write-Host "Post-rollback external verification PASSED (/api/health=healthy, /api/system len=$($sysRaw.Length), UI len=$($uiHtml.Length))."
