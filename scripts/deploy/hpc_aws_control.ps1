# ==============================================================================
# Cloud-HPC Image Deblurring — Windows PowerShell 5.1 AWS Lifecycle Control
#
# Usage:
#   .\hpc_aws_control.ps1 up             # Start EC2, verify Nginx/API, start local HPC worker
#   .\hpc_aws_control.ps1 up -NoWorker   # Start EC2 & verify hub only (skip local worker)
#   .\hpc_aws_control.ps1 down           # Stop local worker, EC2 services & EC2, audit AWS charges
#   .\hpc_aws_control.ps1 status         # Read-only EC2, local worker & full AWS charge audit
# ==============================================================================

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidateSet("up", "down", "status")]
    [string]$Action,

    [switch]$NoWorker,

    [ValidateSet("cpu", "cuda")]
    [string]$WorkerDevice = "cpu",

    [ValidateRange(0.5, 60.0)]
    [double]$PollInterval = 2.0,

    [string]$AwsProfile = "madhulika",
    [string]$AwsRegion = "ap-southeast-2",
    [string]$InstanceId = "i-0fab9342ccfbb34c2",
    [string]$SecurityGroupId = "sg-0e0007f4cddb1a637",
    [string]$SshUser = "ubuntu",
    [string]$KeyPath = (Join-Path $env:USERPROFILE "Downloads\hpc-deblur-key.pem")
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$WorkerPidFile = Join-Path $env:TEMP "hpc_deblur_worker.pid"
$WorkerOutLog = Join-Path $env:TEMP "hpc_deblur_worker.out.log"
$WorkerErrLog = Join-Path $env:TEMP "hpc_deblur_worker.err.log"

$AwsExe = (Get-Command aws -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1)
if (-not $AwsExe) {
    $cand = Join-Path $env:LOCALAPPDATA "Programs\Amazon\AWSCLIV2\aws.exe"
    if (Test-Path -LiteralPath $cand -PathType Leaf) { $AwsExe = $cand }
}
if (-not $AwsExe) {
    throw "AWS CLI v2 (aws.exe) not found."
}

function Invoke-NativeCapture {
    param(
        [Parameter(Mandatory = $true)][string]$ExePath,
        [string[]]$Arguments = @()
    )
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $lines = & $ExePath @Arguments 2>&1 | ForEach-Object { "$_" }
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevEap
    }
    return [pscustomobject]@{
        ExitCode = $code
        Output   = (($lines | Where-Object { $null -ne $_ }) -join "`n").Trim()
    }
}

function Invoke-Aws {
    param([string[]]$AwsArgs)
    $res = Invoke-NativeCapture -ExePath $AwsExe -Arguments (@("--profile", $AwsProfile, "--region", $AwsRegion) + $AwsArgs)
    if ($res.ExitCode -ne 0) {
        throw "AWS CLI failed (exit $($res.ExitCode)): aws $($AwsArgs -join ' ')`n$($res.Output)"
    }
    return $res.Output
}

function Get-InstanceState {
    return Invoke-Aws @("ec2","describe-instances","--instance-ids",$InstanceId,"--query","Reservations[0].Instances[0].State.Name","--output","text")
}

function Get-InstancePublicIp {
    return Invoke-Aws @("ec2","describe-instances","--instance-ids",$InstanceId,"--query","Reservations[0].Instances[0].PublicIpAddress","--output","text")
}

function Get-ManagedWorkerProcess {
    if (-not (Test-Path -LiteralPath $WorkerPidFile -PathType Leaf)) {
        return $null
    }
    $raw = (Get-Content -LiteralPath $WorkerPidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    if (-not $raw -or $raw.Trim() -notmatch '^\d+$') {
        return $null
    }
    $pidVal = [int]$raw.Trim()
    $proc = Get-Process -Id $pidVal -ErrorAction SilentlyContinue
    if (-not $proc) {
        return $null
    }
    $cim = Get-CimInstance Win32_Process -Filter "ProcessId = $pidVal" -ErrorAction SilentlyContinue
    if ($cim -and $cim.CommandLine -and ($cim.CommandLine -match 'src\.worker\.client')) {
        return $proc
    }
    return $null
}

function Stop-ManagedWorker {
    $proc = Get-ManagedWorkerProcess
    if ($proc) {
        Write-Host "Stopping local HPC Compute Worker (PID $($proc.Id))..."
        try {
            Stop-Process -Id $proc.Id -Force -ErrorAction Stop
        } catch {
            Write-Host "WARN: Could not stop worker PID $($proc.Id): $($_.Exception.Message)"
        }
    }
    if (Test-Path -LiteralPath $WorkerPidFile -PathType Leaf) {
        Remove-Item -LiteralPath $WorkerPidFile -Force -ErrorAction SilentlyContinue
    }
}

function Start-ManagedWorker {
    param([Parameter(Mandatory = $true)][string]$ApiBaseUrl)

    Stop-ManagedWorker

    $venvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (Test-Path -LiteralPath $venvPython -PathType Leaf) {
        $exe = $venvPython
        $argList = @("-m", "src.worker.client", "--api-url", $ApiBaseUrl, "--poll-interval", "$PollInterval", "--device", $WorkerDevice)
    } else {
        $uvExe = (Get-Command uv -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1)
        if (-not $uvExe) {
            Write-Host "WARN: Neither .venv\Scripts\python.exe nor uv was found; skipping local worker startup."
            return $null
        }
        $exe = $uvExe
        $argList = @("run", "python", "-m", "src.worker.client", "--api-url", $ApiBaseUrl, "--poll-interval", "$PollInterval", "--device", $WorkerDevice)
    }

    Write-Host "Starting local HPC Compute Worker against $ApiBaseUrl (device=$WorkerDevice, poll=${PollInterval}s)..."
    $p = Start-Process -FilePath $exe -ArgumentList $argList -WorkingDirectory $RepoRoot -WindowStyle Hidden -RedirectStandardOutput $WorkerOutLog -RedirectStandardError $WorkerErrLog -PassThru
    Set-Content -LiteralPath $WorkerPidFile -Value "$($p.Id)" -Encoding Ascii

    $online = $false
    for ($i = 1; $i -le 12; $i++) {
        Start-Sleep -Seconds 2
        if ($p.HasExited) {
            Write-Host "WARN: Local worker exited early (code $($p.ExitCode)). Check logs: $WorkerErrLog"
            return $null
        }
        $sysCheck = Invoke-NativeCapture -ExePath "curl.exe" -Arguments @("-fsS", "--max-time", "5", "${ApiBaseUrl}/api/system")
        if ($sysCheck.ExitCode -eq 0 -and ($sysCheck.Output -match '"execution_source"\s*:\s*"remote_worker"')) {
            $online = $true
            break
        }
    }

    if ($online) {
        Write-Host "[OK] Local HPC Compute Worker ONLINE (PID $($p.Id)) -> execution_source=remote_worker"
    } else {
        Write-Host "[INFO] Local HPC Compute Worker started (PID $($p.Id)); heartbeat still initializing. Check logs if needed: $WorkerOutLog"
    }
    return $p
}

function Invoke-AwsChargeAudit {
    Write-Host "========================================================================"
    Write-Host "  AWS Active Resource & Charge Audit (profile=$AwsProfile, region=$AwsRegion)"
    Write-Host "========================================================================"

    $activeEc2 = Invoke-Aws @("ec2","describe-instances","--filters","Name=instance-state-name,Values=pending,running,stopping,shutting-down","--query","Reservations[].Instances[].[InstanceId,InstanceType,State.Name,PublicIpAddress]","--output","text")
    if ([string]::IsNullOrWhiteSpace($activeEc2)) {
        Write-Host "[OK] Running/Pending EC2 instances: NONE (0 compute charges accruing)"
    } else {
        Write-Host "[ACTIVE] Running/Pending EC2 instances:`n$activeEc2"
    }

    $allEc2 = Invoke-Aws @("ec2","describe-instances","--query","Reservations[].Instances[].[InstanceId,InstanceType,State.Name,PublicIpAddress]","--output","text")
    Write-Host "[INFO] All EC2 instances in ${AwsRegion}:`n$allEc2"

    $eips = Invoke-Aws @("ec2","describe-addresses","--query","Addresses[].[PublicIp,AllocationId,AssociationId]","--output","text")
    if ([string]::IsNullOrWhiteSpace($eips)) {
        Write-Host "[OK] Elastic IPs: NONE (no idle EIP hourly charges)"
    } else {
        Write-Host "[WARNING] Elastic IPs found:`n$eips"
    }

    $nats = Invoke-Aws @("ec2","describe-nat-gateways","--filter","Name=state,Values=pending,available","--query","NatGateways[].[NatGatewayId,State]","--output","text")
    if ([string]::IsNullOrWhiteSpace($nats)) {
        Write-Host "[OK] Active NAT Gateways: NONE"
    } else {
        Write-Host "[WARNING] Active NAT Gateways:`n$nats"
    }

    try {
        $lbs = Invoke-Aws @("elbv2","describe-load-balancers","--query","LoadBalancers[].[LoadBalancerName,Type,State.Code]","--output","text")
        if ([string]::IsNullOrWhiteSpace($lbs)) { Write-Host "[OK] Active ALB/NLB Load Balancers: NONE" }
        else { Write-Host "[WARNING] Active ALB/NLB:`n$lbs" }
    } catch { Write-Host "[INFO] ELBv2 check skipped: $($_.Exception.Message)" }

    try {
        $rds = Invoke-Aws @("rds","describe-db-instances","--query","DBInstances[].[DBInstanceIdentifier,DBInstanceStatus]","--output","text")
        if ([string]::IsNullOrWhiteSpace($rds)) { Write-Host "[OK] RDS DB Instances: NONE" }
        else { Write-Host "[WARNING] RDS DB Instances:`n$rds" }
    } catch { Write-Host "[INFO] RDS check skipped: $($_.Exception.Message)" }

    $vols = Invoke-Aws @("ec2","describe-volumes","--query","Volumes[].[VolumeId,Size,VolumeType,State]","--output","text")
    Write-Host "[INFO] EBS Volumes (stopped EC2 halts compute billing; root EBS volume persists until terminated):`n$vols"

    $snaps = Invoke-Aws @("ec2","describe-snapshots","--owner-ids","self","--query","Snapshots[].[SnapshotId,VolumeSize,State]","--output","text")
    if ([string]::IsNullOrWhiteSpace($snaps)) { Write-Host "[OK] Self-owned EBS Snapshots: NONE" }
    else { Write-Host "[INFO] Self-owned EBS Snapshots:`n$snaps" }

    $start = (Get-Date).ToUniversalTime().ToString("yyyy-MM-01")
    $end = (Get-Date).ToUniversalTime().AddDays(1).ToString("yyyy-MM-dd")
    $ceRes = Invoke-NativeCapture -ExePath $AwsExe -Arguments @(
        "--profile", $AwsProfile, "--region", "us-east-1",
        "ce", "get-cost-and-usage",
        "--time-period", "Start=$start,End=$end",
        "--granularity", "MONTHLY",
        "--metrics", "UnblendedCost",
        "--query", "ResultsByTime[0].Total.UnblendedCost",
        "--output", "json"
    )
    if ($ceRes.ExitCode -eq 0 -and -not [string]::IsNullOrWhiteSpace($ceRes.Output)) {
        Write-Host "[INFO] Month-to-date UnblendedCost ($start to $end): $($ceRes.Output -replace '\r?\n', ' ')"
    } else {
        Write-Host "[INFO] Cost Explorer query unavailable (check AWS Billing Console for credit balance)."
    }
    Write-Host "========================================================================"
}

switch ($Action) {
    "up" {
        Write-Host "=== Starting EC2 instance $InstanceId ($AwsRegion) ==="
        $st = Get-InstanceState
        Write-Host "Current EC2 state: $st"
        if ($st -eq "stopped") {
            $null = Invoke-Aws @("ec2","start-instances","--instance-ids",$InstanceId,"--output","json")
            Write-Host "Waiting for instance-running..."
            $null = Invoke-Aws @("ec2","wait","instance-running","--instance-ids",$InstanceId)
        } elseif ($st -ne "running") {
            $null = Invoke-Aws @("ec2","wait","instance-running","--instance-ids",$InstanceId)
        }
        Write-Host "Waiting for instance-status-ok..."
        $null = Invoke-Aws @("ec2","wait","instance-status-ok","--instance-ids",$InstanceId)

        $pubIp = Get-InstancePublicIp
        Write-Host "EC2 Public IP: $pubIp"

        $ipRes = Invoke-NativeCapture -ExePath "curl.exe" -Arguments @("-fsS", "--max-time", "10", "https://checkip.amazonaws.com")
        $myIp = $ipRes.Output.Trim()
        if ($ipRes.ExitCode -eq 0 -and $myIp -match '^\d+\.\d+\.\d+\.\d+$') {
            $sgRes = Invoke-NativeCapture -ExePath $AwsExe -Arguments @(
                "--profile", $AwsProfile, "--region", $AwsRegion,
                "ec2", "authorize-security-group-ingress",
                "--group-id", $SecurityGroupId,
                "--ip-permissions", "IpProtocol=tcp,FromPort=22,ToPort=22,IpRanges=[{CidrIp=${myIp}/32,Description=hpc-aws-control-up}]"
            )
            if ($sgRes.ExitCode -eq 0) {
                Write-Host "SSH port 22 authorized for ${myIp}/32 on $SecurityGroupId"
            } elseif ($sgRes.Output -match 'InvalidPermission\.Duplicate') {
                Write-Host "SSH port 22 already authorized for ${myIp}/32 on $SecurityGroupId"
            } else {
                Write-Host "WARN: Could not add SSH /32 rule on ${SecurityGroupId}: $($sgRes.Output)"
            }
        }

        if (Test-Path -LiteralPath $KeyPath -PathType Leaf) {
            Write-Host "Verifying cloud-hpc-deblur.service and nginx over SSH..."
            $sshRes = Invoke-NativeCapture -ExePath "ssh.exe" -Arguments @(
                "-i", $KeyPath,
                "-o", "BatchMode=yes",
                "-o", "IdentitiesOnly=yes",
                "-o", "StrictHostKeyChecking=accept-new",
                "-o", "ConnectTimeout=15",
                "--", "${SshUser}@${pubIp}",
                "sudo systemctl is-active --quiet cloud-hpc-deblur.service || sudo systemctl start cloud-hpc-deblur.service; sudo systemctl is-active --quiet nginx || sudo systemctl start nginx; systemctl is-active cloud-hpc-deblur.service nginx"
            )
            if (-not [string]::IsNullOrWhiteSpace($sshRes.Output)) {
                Write-Host $sshRes.Output
            }
            if ($sshRes.ExitCode -ne 0) { throw "SSH service check failed (exit $($sshRes.ExitCode))" }
        }

        $ok = $false
        $health = ""
        for ($i = 1; $i -le 10; $i++) {
            $hRes = Invoke-NativeCapture -ExePath "curl.exe" -Arguments @("-fsS", "--max-time", "5", "http://${pubIp}/api/health")
            if ($hRes.ExitCode -eq 0 -and -not [string]::IsNullOrWhiteSpace($hRes.Output)) {
                $health = $hRes.Output
                $ok = $true
                break
            }
            Start-Sleep -Seconds 2
        }
        if (-not $ok) { throw "http://${pubIp}/api/health did not respond" }
        Write-Host "/api/health: $health"

        if (-not $NoWorker) {
            $null = Start-ManagedWorker -ApiBaseUrl "http://${pubIp}"
        }

        $sysRes = Invoke-NativeCapture -ExePath "curl.exe" -Arguments @("-fsS", "--max-time", "10", "http://${pubIp}/api/system")
        if ($sysRes.ExitCode -ne 0) { throw "http://${pubIp}/api/system failed (exit $($sysRes.ExitCode)): $($sysRes.Output)" }
        Write-Host "/api/system: $($sysRes.Output)"
        Write-Host "`nApplication is UP at http://${pubIp}/"
        if ($NoWorker) {
            Write-Host "Local worker was skipped (-NoWorker). Start manually with:"
            Write-Host "  uv run python -m src.worker.client --api-url http://${pubIp} --poll-interval $PollInterval --device $WorkerDevice"
        } else {
            Write-Host "Local worker logs: $WorkerOutLog  |  $WorkerErrLog"
            Write-Host "Run '.\scripts\deploy\hpc_aws_control.ps1 down' when finished to stop both the local worker and EC2."
        }
    }

    "down" {
        Write-Host "=== Stopping local worker, application services, and EC2 instance $InstanceId ($AwsRegion) ==="
        Stop-ManagedWorker
        $st = Get-InstanceState
        Write-Host "Current EC2 state: $st"
        if ($st -eq "running") {
            $pubIp = Get-InstancePublicIp
            if ($pubIp -and $pubIp -ne "None" -and (Test-Path -LiteralPath $KeyPath -PathType Leaf)) {
                Write-Host "Gracefully stopping cloud-hpc-deblur.service and nginx on $pubIp..."
                $stopRes = Invoke-NativeCapture -ExePath "ssh.exe" -Arguments @(
                    "-i", $KeyPath,
                    "-o", "BatchMode=yes",
                    "-o", "IdentitiesOnly=yes",
                    "-o", "StrictHostKeyChecking=accept-new",
                    "-o", "ConnectTimeout=10",
                    "--", "${SshUser}@${pubIp}",
                    "sudo systemctl stop cloud-hpc-deblur.service nginx"
                )
                if ($stopRes.ExitCode -ne 0) {
                    Write-Host "WARN: Graceful SSH stop skipped (exit $($stopRes.ExitCode)); proceeding to EC2 stop."
                }
            }
            Write-Host "Stopping EC2 instance $InstanceId..."
            $null = Invoke-Aws @("ec2","stop-instances","--instance-ids",$InstanceId,"--output","json")
            Write-Host "Waiting for instance-stopped..."
            $null = Invoke-Aws @("ec2","wait","instance-stopped","--instance-ids",$InstanceId)
        } elseif ($st -eq "stopping") {
            $null = Invoke-Aws @("ec2","wait","instance-stopped","--instance-ids",$InstanceId)
        } else {
            Write-Host "EC2 instance is already in state: $st"
        }
        Write-Host "EC2 final state: $(Get-InstanceState)"
        Invoke-AwsChargeAudit
    }

    "status" {
        $workerProc = Get-ManagedWorkerProcess
        if ($workerProc) {
            Write-Host "Local HPC Compute Worker: RUNNING (PID $($workerProc.Id), log=$WorkerOutLog)"
        } else {
            Write-Host "Local HPC Compute Worker: STOPPED"
        }
        $st = Get-InstanceState
        $pubIp = Get-InstancePublicIp
        Write-Host "Instance ${InstanceId}: state=$st public_ip=$pubIp"
        if ($st -eq "running" -and $pubIp -and $pubIp -ne "None") {
            $hRes = Invoke-NativeCapture -ExePath "curl.exe" -Arguments @("-fsS", "--max-time", "5", "http://${pubIp}/api/health")
            if ($hRes.ExitCode -eq 0) {
                Write-Host "Live /api/health: $($hRes.Output)"
            } else {
                Write-Host "Live /api/health: (unreachable)"
            }
        }
        Invoke-AwsChargeAudit
    }
}
