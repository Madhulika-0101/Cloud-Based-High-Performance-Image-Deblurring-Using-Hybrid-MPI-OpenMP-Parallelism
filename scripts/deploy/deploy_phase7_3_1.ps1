# ==============================================================================
# Phase 7.3.1 — Hardened Deployment Orchestrator (Windows PowerShell 5.1 -> EC2)
#
# NOT EXECUTED AUTOMATICALLY. Local development & validation artifact only.
#
# Security & reliability improvements over Phase 7.3:
#   - Formal param() block with strict input validation (no SSH option injection).
#   - Uploads verified Phase 7.3.1 Bash scripts + deploy_helper.py with SHA-256
#     integrity checks before execution (consistent SSH/SCP paths).
#   - Safe POSIX single-quoting for every remote argument.
#   - Exclusive randomized local staging directory with guaranteed finally cleanup.
#   - Never prints private key contents or credentials.
#   - Explicit $LASTEXITCODE verification after every external command.
#   - 9-layer post-deployment verification model (Layers 1-5 automated against
#     Nginx/frontend/API; Layers 6-9 explicitly reported as NOT_VERIFIED until
#     a live Compute Worker executes end-to-end jobs).
#   - Verification failure triggers controlled rollback by default (or preserves
#     DEPLOYED_UNVERIFIED status and throws; never exits 0 on failure).
# ==============================================================================

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$KeyPath,

    [string]$Ec2Host = "ubuntu@13.238.195.73",
    [string]$BaseUrl = "http://13.238.195.73",
    [string]$RepoRoot = (Split-Path -Path (Split-Path -Path $PSScriptRoot -Parent) -Parent),
    [string]$PhaseDir = $PSScriptRoot,
    [string]$TsStateFile = (Join-Path $env:LOCALAPPDATA "CloudHPCDeploy\last_deploy_ts.txt"),
    [bool]$AutoRollbackOnVerifyFailure = $true,
    [switch]$AllowRecoverIncompleteStage
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# ==============================================================================
# Input & Path Validation Helpers
# ==============================================================================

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

function ConvertTo-PosixSingleQuoted {
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string]$Value)
    return "'" + $Value.Replace("'", "'`"`'`"`'") + "'"
}

function Get-FileSha256Lower {
    param([Parameter(Mandatory = $true)][string]$Path)
    return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant()
}

function New-ExclusiveTempDir {
    param([Parameter(Mandatory = $true)][string]$Prefix)
    $tempRoot = [System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath())
    $name = "{0}_{1}" -f $Prefix, ([Guid]::NewGuid().ToString("N"))
    $candidate = [System.IO.Path]::Combine($tempRoot, $name)
    if (Test-Path -LiteralPath $candidate) {
        throw "Unexpected collision creating temporary directory: $candidate"
    }
    $dirInfo = [System.IO.Directory]::CreateDirectory($candidate)
    $full = [System.IO.Path]::GetFullPath($dirInfo.FullName)
    if (-not $full.StartsWith($tempRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Created temp directory escaped TEMP root: $full"
    }
    return $full
}

function Remove-SafeTempDir {
    param([Parameter(Mandatory = $true)][string]$DirPath)
    if (-not $DirPath -or -not (Test-Path -LiteralPath $DirPath)) {
        return
    }
    $tempRoot = [System.IO.Path]::GetFullPath([System.IO.Path]::GetTempPath())
    $full = [System.IO.Path]::GetFullPath($DirPath)
    if (-not $full.StartsWith($tempRoot, [System.StringComparison]::OrdinalIgnoreCase) -or $full.Length -le $tempRoot.Length) {
        throw "Refusing to delete directory outside TEMP root: $full"
    }
    Remove-Item -LiteralPath $full -Recurse -Force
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

function Invoke-HttpStatusAndBody {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [int]$TimeoutSeconds = 10
    )
    $sentinel = "__HTTP_STATUS__:"
    $raw = & curl.exe -sS --max-time $TimeoutSeconds -w "`n${sentinel}%{http_code}" -- $Url
    $rc = $LASTEXITCODE
    if ($rc -ne 0) {
        throw "HTTP request failed for '$Url' (curl exit code $rc)"
    }
    $joined = ($raw -join "`n")
    $idx = $joined.LastIndexOf($sentinel)
    if ($idx -lt 0) {
        throw "Could not parse HTTP status code for '$Url'"
    }
    $body = $joined.Substring(0, $idx).TrimEnd("`r", "`n")
    $code = [int]($joined.Substring($idx + $sentinel.Length).Trim())
    return [pscustomobject]@{ StatusCode = $code; Body = $body }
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

function Invoke-PostDeployVerification {
    param(
        [Parameter(Mandatory = $true)][string]$TargetBaseUrl
    )
    $report = [ordered]@{
        Layer1_NginxAvailability        = "NOT_RUN"
        Layer2_FrontendAssets           = "NOT_RUN"
        Layer3_ApiHealth                = "NOT_RUN"
        Layer4_ApiSystemInfo            = "NOT_RUN"
        Layer5_RequiredApiRoutes        = "NOT_RUN"
        Layer6_WorkerHeartbeat          = "NOT_VERIFIED_BY_HUB_DEPLOY"
        Layer7_WorkerPolling            = "NOT_VERIFIED_BY_HUB_DEPLOY"
        Layer8_JobDispatch              = "NOT_VERIFIED_BY_HUB_DEPLOY"
        Layer9_ResultUploadAndRetrieval = "NOT_VERIFIED_BY_HUB_DEPLOY"
    }

    # Layer 1: Nginx availability & SPA HTML shell
    $uiHtml = Invoke-HttpGet -Url "$TargetBaseUrl/"
    if ($uiHtml -notmatch '<html' -and $uiHtml -notmatch '<!doctype html') {
        throw "Layer 1 FAILED: Root URL did not return expected HTML document"
    }
    $report.Layer1_NginxAvailability = "PASSED"

    # Layer 2: Frontend asset availability
    $assetMatches = [regex]::Matches($uiHtml, '(?:src|href)=["''](/assets/[^"'']+\.(?:js|css))["'']')
    if ($assetMatches.Count -eq 0) {
        throw "Layer 2 FAILED: No /assets/*.js or *.css references found in index.html"
    }
    $checkedAssets = @()
    foreach ($m in $assetMatches) {
        $relAsset = $m.Groups[1].Value
        if ($checkedAssets -contains $relAsset) { continue }
        $assetBody = Invoke-HttpGet -Url "$TargetBaseUrl$relAsset"
        if ([string]::IsNullOrWhiteSpace($assetBody)) {
            throw "Layer 2 FAILED: Empty asset body for $relAsset"
        }
        if ($relAsset.EndsWith(".js") -and ($assetBody -match 'localhost:8000|127\.0\.0\.1:8000')) {
            throw "Layer 2 FAILED: Live JS asset $relAsset contains hardcoded localhost:8000"
        }
        $checkedAssets += $relAsset
    }
    $report.Layer2_FrontendAssets = "PASSED ($($checkedAssets.Count) assets)"

    # Layer 3: API health JSON schema
    $healthRaw = Invoke-HttpGet -Url "$TargetBaseUrl/api/health"
    $healthObj = $healthRaw | ConvertFrom-Json
    if ($healthObj.status -ne "healthy") {
        throw "Layer 3 FAILED: /api/health status was '$($healthObj.status)', expected 'healthy'"
    }
    if ([string]::IsNullOrWhiteSpace([string]$healthObj.version)) {
        throw "Layer 3 FAILED: /api/health missing version field"
    }
    $report.Layer3_ApiHealth = "PASSED (version=$($healthObj.version))"

    # Layer 4: API system info JSON schema & api_hub role
    $sysRaw = Invoke-HttpGet -Url "$TargetBaseUrl/api/system"
    $sysObj = $sysRaw | ConvertFrom-Json
    if ($null -eq $sysObj.api_hub -or $sysObj.api_hub.role -ne "api_hub") {
        throw "Layer 4 FAILED: /api/system api_hub.role is not 'api_hub'"
    }
    $execSrc = [string]$sysObj.hpc.execution_source
    if ($execSrc -ne "api_hub_only" -and $execSrc -ne "remote_worker") {
        throw "Layer 4 FAILED: /api/system hpc.execution_source='$execSrc' (HPC_WORKER_MODE not active)"
    }
    $report.Layer4_ApiSystemInfo = "PASSED (execution_source=$execSrc, worker_online=$($sysObj.worker.online))"

    # Layer 5: Required API routes via Nginx-proxied /api/* endpoints (never mutates state)
    $jobsResp = Invoke-HttpStatusAndBody -Url "$TargetBaseUrl/api/jobs"
    if ($jobsResp.StatusCode -ne 200) {
        throw "Layer 5 FAILED: GET /api/jobs returned HTTP $($jobsResp.StatusCode)"
    }
    $null = $jobsResp.Body | ConvertFrom-Json

    $benchResp = Invoke-HttpStatusAndBody -Url "$TargetBaseUrl/api/benchmarks"
    if ($benchResp.StatusCode -ne 200 -and $benchResp.StatusCode -ne 404) {
        throw "Layer 5 FAILED: GET /api/benchmarks returned unexpected HTTP $($benchResp.StatusCode)"
    }
    $null = $benchResp.Body | ConvertFrom-Json

    # GET on POST-only /api/jobs/worker/heartbeat must return FastAPI 405 JSON (proves route is mounted without mutating worker telemetry)
    $hbRouteResp = Invoke-HttpStatusAndBody -Url "$TargetBaseUrl/api/jobs/worker/heartbeat"
    if ($hbRouteResp.StatusCode -ne 405) {
        throw "Layer 5 FAILED: GET /api/jobs/worker/heartbeat returned HTTP $($hbRouteResp.StatusCode), expected 405 Method Not Allowed"
    }
    $hbObj = $hbRouteResp.Body | ConvertFrom-Json
    if ([string]$hbObj.detail -ne "Method Not Allowed") {
        throw "Layer 5 FAILED: Unexpected response detail on /api/jobs/worker/heartbeat: $($hbObj.detail)"
    }
    $report.Layer5_RequiredApiRoutes = "PASSED (/api/health, /api/system, /api/jobs, /api/benchmarks, /api/jobs/worker/heartbeat)"

    return $report
}

# ==============================================================================
# Main Execution Flow
# ==============================================================================

Assert-SafeHostSpec -HostSpec $Ec2Host
Assert-SafeBaseUrl -Url $BaseUrl

if (-not (Test-Path -LiteralPath $KeyPath -PathType Leaf)) {
    throw "SSH private key file not found (path redacted from detailed logs)."
}
if (-not (Test-Path -LiteralPath $RepoRoot -PathType Container)) {
    throw "Repository root directory not found: $RepoRoot"
}

$RemoteToolsRoot = "/home/ubuntu/backups/deploy_tools_7_3_1"
$RemoteBashDir = "$RemoteToolsRoot/bash"
$RemoteLibDir = "$RemoteToolsRoot/lib"

# Validate local Phase 7.3.1 helper and all 6 Bash scripts exist
$LocalHelper = Join-Path $PhaseDir "lib\deploy_helper.py"
$LocalScripts = @(
    "00_preflight.sh",
    "01_backup_and_manifest.sh",
    "02_stage_prepare.sh",
    "03_stage_validate.sh",
    "04_deploy_and_recover.sh",
    "05_rollback.sh"
)
if (-not (Test-Path -LiteralPath $LocalHelper -PathType Leaf)) {
    throw "Missing hardened Python helper: $LocalHelper"
}
$LocalScriptPaths = @()
foreach ($s in $LocalScripts) {
    $sp = Join-Path $PhaseDir ("bash\" + $s)
    if (-not (Test-Path -LiteralPath $sp -PathType Leaf)) {
        throw "Missing hardened Bash script: $sp"
    }
    $LocalScriptPaths += $sp
}

# Validate local application artifacts BEFORE touching remote host
$RequiredApiFiles = @(
    "src\api\__init__.py",
    "src\api\app.py",
    "src\api\dependencies.py",
    "src\api\job_manager.py",
    "src\api\schemas.py",
    "src\api\system_info.py",
    "src\api\routes\__init__.py",
    "src\api\routes\benchmarks.py",
    "src\api\routes\health.py",
    "src\api\routes\jobs.py",
    "src\api\routes\system.py"
)
foreach ($rel in $RequiredApiFiles) {
    $full = Join-Path $RepoRoot $rel
    if (-not (Test-Path -LiteralPath $full -PathType Leaf)) {
        throw "Required local API file missing: $full"
    }
}
$DistIndex = Join-Path $RepoRoot "frontend\dist\index.html"
if (-not (Test-Path -LiteralPath $DistIndex -PathType Leaf)) {
    throw "Required local frontend build missing: $DistIndex"
}
$LocalJsFiles = @(Get-ChildItem -LiteralPath (Join-Path $RepoRoot "frontend\dist\assets") -Filter "*.js" -File -ErrorAction Stop)
if ($LocalJsFiles.Count -eq 0) {
    throw "No JS bundles found under frontend\dist\assets"
}
$BadLocalhostHits = Select-String -Path ($LocalJsFiles | ForEach-Object { $_.FullName }) -Pattern 'localhost:8000|127\.0\.0\.1:8000' -ErrorAction SilentlyContinue
if ($BadLocalhostHits) {
    throw "Local frontend/dist JS bundle contains hardcoded localhost/127.0.0.1:8000"
}

Write-Host "=== [Step 0] Read-only pre-flight inspection (zero remote writes) ==="
$null = Invoke-HttpGet -Url "$BaseUrl/api/health"
$null = Invoke-HttpGet -Url "$BaseUrl/api/system"
$preflightLf = [System.IO.File]::ReadAllText((Join-Path $PhaseDir "bash\00_preflight.sh")).Replace("`r`n", "`n")
$preflightSshArgs = @(
    "-i", $KeyPath,
    "-o", "BatchMode=yes",
    "-o", "IdentitiesOnly=yes",
    "-o", "ConnectTimeout=15",
    "-o", "ServerAliveInterval=10",
    "-o", "ServerAliveCountMax=3",
    "--",
    $Ec2Host,
    "tr -d '\r' | bash -s"
)
$preflightLf | & ssh.exe @preflightSshArgs
if ($LASTEXITCODE -ne 0) {
    throw "Step 0 read-only preflight failed with exit code $LASTEXITCODE"
}

Write-Host "=== [Tool Sync] Uploading hardened Phase 7.3.1 tools to EC2 with SHA-256 verification ==="
$mkdirToolsCmd = "umask 077 && mkdir -p " + (ConvertTo-PosixSingleQuoted $RemoteBashDir) + " " + (ConvertTo-PosixSingleQuoted $RemoteLibDir) + " && chmod 700 " + (ConvertTo-PosixSingleQuoted $RemoteToolsRoot) + " " + (ConvertTo-PosixSingleQuoted $RemoteBashDir) + " " + (ConvertTo-PosixSingleQuoted $RemoteLibDir)
Invoke-SshCommand -RemoteCommand $mkdirToolsCmd
Invoke-ScpUpload -LocalPaths @($LocalHelper) -RemoteDestDir $RemoteLibDir
Invoke-ScpUpload -LocalPaths $LocalScriptPaths -RemoteDestDir $RemoteBashDir

# Verify SHA-256 of every uploaded script/helper on remote host
$expectedHashes = [ordered]@{}
$expectedHashes["$RemoteLibDir/deploy_helper.py"] = Get-FileSha256Lower -Path $LocalHelper
foreach ($s in $LocalScripts) {
    $expectedHashes["$RemoteBashDir/$s"] = Get-FileSha256Lower -Path (Join-Path $PhaseDir ("bash\" + $s))
}
foreach ($remoteFile in $expectedHashes.Keys) {
    $shaCmd = "chmod 700 " + (ConvertTo-PosixSingleQuoted $remoteFile) + " && sha256sum " + (ConvertTo-PosixSingleQuoted $remoteFile) + " | awk '{print `$1}'"
    $remoteSha = (Invoke-SshCommand -RemoteCommand $shaCmd -CaptureOutput).Trim().ToLowerInvariant()
    if ($remoteSha -ne $expectedHashes[$remoteFile]) {
        throw "Tool upload integrity mismatch for ${remoteFile}: local=$($expectedHashes[$remoteFile]) remote=$remoteSha"
    }
}
Write-Host "Tool upload SHA-256 integrity verified ($($expectedHashes.Count) files)."

Write-Host "=== [Step 1] Locking deployment timestamp, backups & atomic JSON manifest ==="
$DeployTs = Get-Date -Format "yyyyMMdd_HHmmss"
Assert-DeployTimestamp -Ts $DeployTs

$tsParent = Split-Path -Path $TsStateFile -Parent
if (-not (Test-Path -LiteralPath $tsParent -PathType Container)) {
    New-Item -ItemType Directory -Path $tsParent -Force | Out-Null
}
$tsTmp = "$TsStateFile.tmp.$([Guid]::NewGuid().ToString('N'))"
[System.IO.File]::WriteAllText($tsTmp, $DeployTs, [System.Text.UTF8Encoding]::new($false))
Move-Item -LiteralPath $tsTmp -Destination $TsStateFile -Force
Write-Host "Deployment timestamp locked: $DeployTs (saved to $TsStateFile)"

Invoke-SshCommand -RemoteCommand ("bash " + (ConvertTo-PosixSingleQuoted "$RemoteBashDir/01_backup_and_manifest.sh") + " " + (ConvertTo-PosixSingleQuoted $DeployTs))

Write-Host "=== [Step 2-3] Local packaging, safe staging, SCP upload & pre-extraction validation ==="
$LocalStageDir = New-ExclusiveTempDir -Prefix ("cloud_hpc_pkg_" + $DeployTs)
try {
    $ApiTarLocal = Join-Path $LocalStageDir "api.tar.gz"
    $DistTarLocal = Join-Path $LocalStageDir "dist.tar.gz"

    Push-Location -LiteralPath $RepoRoot
    try {
        & tar.exe --exclude="__pycache__" --exclude="*.pyc" -czf $ApiTarLocal -C "src" "api"
        if ($LASTEXITCODE -ne 0) { throw "tar.exe failed packing src/api (exit $LASTEXITCODE)" }
        & tar.exe -czf $DistTarLocal -C "frontend" "dist"
        if ($LASTEXITCODE -ne 0) { throw "tar.exe failed packing frontend/dist (exit $LASTEXITCODE)" }
    } finally {
        Pop-Location
    }

    $step2Cmd = "bash " + (ConvertTo-PosixSingleQuoted "$RemoteBashDir/02_stage_prepare.sh") + " " + (ConvertTo-PosixSingleQuoted $DeployTs)
    if ($AllowRecoverIncompleteStage) {
        $step2Cmd += " '--recover-incomplete'"
    }
    Invoke-SshCommand -RemoteCommand $step2Cmd

    $RemoteStageDir = "/tmp/deploy_stage_$DeployTs"
    Invoke-ScpUpload -LocalPaths @($ApiTarLocal, $DistTarLocal) -RemoteDestDir $RemoteStageDir

    $step3Cmd = "bash " + (ConvertTo-PosixSingleQuoted "$RemoteBashDir/03_stage_validate.sh") + " " + (ConvertTo-PosixSingleQuoted $DeployTs)
    Invoke-SshCommand -RemoteCommand $step3Cmd
} finally {
    Remove-SafeTempDir -DirPath $LocalStageDir
}

Write-Host "=== [Step 4] Transactional cutover with controlled recovery ==="
$step4Cmd = "bash " + (ConvertTo-PosixSingleQuoted "$RemoteBashDir/04_deploy_and_recover.sh") + " " + (ConvertTo-PosixSingleQuoted $DeployTs)
Invoke-SshCommand -RemoteCommand $step4Cmd

Write-Host "=== [Step 5] Post-deployment external verification (Layers 1-5; Worker Layers 6-9 separate) ==="
try {
    $verifyReport = Invoke-PostDeployVerification -TargetBaseUrl $BaseUrl
    foreach ($entry in $verifyReport.GetEnumerator()) {
        Write-Host ("  {0}: {1}" -f $entry.Key, $entry.Value)
    }

    # Mark manifest VERIFIED only after external Layers 1-5 pass
    $markVerifiedCmd = "python3 " + (ConvertTo-PosixSingleQuoted "$RemoteLibDir/deploy_helper.py") +
        " manifest-update --deploy-ts " + (ConvertTo-PosixSingleQuoted $DeployTs) +
        " --set 'DEPLOYMENT_STATUS=VERIFIED'"
    Invoke-SshCommand -RemoteCommand $markVerifiedCmd

    Write-Host "Deployment $DeployTs hub verification PASSED (Layers 1-5)."
    Write-Host "NOTE: Worker heartbeat, polling, job dispatch, and result upload (Layers 6-9) are NOT verified by this script."
} catch {
    $verifyErr = $_.Exception.Message
    Write-Warning "Post-deployment verification FAILED: $verifyErr"
    if ($AutoRollbackOnVerifyFailure) {
        Write-Warning "AutoRollbackOnVerifyFailure is enabled; invoking 05_rollback.sh for $DeployTs..."
        $rbCmd = "bash " + (ConvertTo-PosixSingleQuoted "$RemoteBashDir/05_rollback.sh") +
            " " + (ConvertTo-PosixSingleQuoted $DeployTs) +
            " --reason 'post_deploy_verification_failed'"
        Invoke-SshCommand -RemoteCommand $rbCmd
        $postRbHealth = Invoke-HttpGet -Url "$BaseUrl/api/health"
        Write-Host "Post-rollback external health OK: $postRbHealth"
    } else {
        Write-Warning "Manifest remains DEPLOYED_UNVERIFIED. Run rollback_phase7_3_1.ps1 -KeyPath <key> -DeployTs $DeployTs"
    }
    throw "Deployment $DeployTs failed post-deployment verification: $verifyErr"
}
