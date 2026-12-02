# ==============================================================================
# Cloud-HPC Image Deblurring — Windows PowerShell 5.1 AWS Lifecycle Control
#
# Usage:
#   .\hpc_aws_control.ps1 up      # Start EC2, ensure SSH /32 + Nginx/API, verify
#   .\hpc_aws_control.ps1 down    # Stop services & EC2, audit AWS for zero active charges
#   .\hpc_aws_control.ps1 status  # Read-only EC2 status + full AWS active-resource audit
# ==============================================================================

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidateSet("up", "down", "status")]
    [string]$Action,

    [string]$AwsProfile = "madhulika",
    [string]$AwsRegion = "ap-southeast-2",
    [string]$InstanceId = "i-0fab9342ccfbb34c2",
    [string]$SecurityGroupId = "sg-0e0007f4cddb1a637",
    [string]$SshUser = "ubuntu",
    [string]$KeyPath = (Join-Path $env:USERPROFILE "Downloads\hpc-deblur-key.pem")
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$AwsExe = (Get-Command aws -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1)
if (-not $AwsExe) {
    $cand = Join-Path $env:LOCALAPPDATA "Programs\Amazon\AWSCLIV2\aws.exe"
    if (Test-Path -LiteralPath $cand -PathType Leaf) { $AwsExe = $cand }
}
if (-not $AwsExe) {
    throw "AWS CLI v2 (aws.exe) not found."
}

function Invoke-Aws {
    param([string[]]$AwsArgs)
    $out = & $AwsExe --profile $AwsProfile --region $AwsRegion @AwsArgs
    if ($LASTEXITCODE -ne 0) {
        throw "AWS CLI failed (exit $LASTEXITCODE): aws $($AwsArgs -join ' ')"
    }
    return ($out -join "`n").Trim()
}

function Get-InstanceState {
    return Invoke-Aws @("ec2","describe-instances","--instance-ids",$InstanceId,"--query","Reservations[0].Instances[0].State.Name","--output","text")
}

function Get-InstancePublicIp {
    return Invoke-Aws @("ec2","describe-instances","--instance-ids",$InstanceId,"--query","Reservations[0].Instances[0].PublicIpAddress","--output","text")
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
    try {
        $ceOut = & $AwsExe --profile $AwsProfile --region us-east-1 ce get-cost-and-usage --time-period "Start=$start,End=$end" --granularity MONTHLY --metrics UnblendedCost --query "ResultsByTime[0].Total.UnblendedCost" --output json 2>$null
        if ($LASTEXITCODE -eq 0 -and $ceOut) {
            Write-Host "[INFO] Month-to-date UnblendedCost ($start to $end): $($ceOut -join ' ')"
        } else {
            Write-Host "[INFO] Cost Explorer query unavailable (check AWS Billing Console for credit balance)."
        }
    } catch {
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

        $myIp = (& curl.exe -fsS --max-time 10 https://checkip.amazonaws.com).Trim()
        if ($myIp -match '^\d+\.\d+\.\d+\.\d+$') {
            & $AwsExe --profile $AwsProfile --region $AwsRegion ec2 authorize-security-group-ingress --group-id $SecurityGroupId --ip-permissions "IpProtocol=tcp,FromPort=22,ToPort=22,IpRanges=[{CidrIp=${myIp}/32,Description=hpc-aws-control-up}]" 2>$null | Out-Null
            Write-Host "SSH port 22 ensured for ${myIp}/32 on $SecurityGroupId"
        }

        if (Test-Path -LiteralPath $KeyPath -PathType Leaf) {
            Write-Host "Verifying cloud-hpc-deblur.service and nginx over SSH..."
            & ssh.exe -i $KeyPath -o BatchMode=yes -o IdentitiesOnly=yes -o ConnectTimeout=15 -- "${SshUser}@${pubIp}" "sudo systemctl is-active --quiet cloud-hpc-deblur.service || sudo systemctl start cloud-hpc-deblur.service; sudo systemctl is-active --quiet nginx || sudo systemctl start nginx; systemctl is-active cloud-hpc-deblur.service nginx"
            if ($LASTEXITCODE -ne 0) { throw "SSH service check failed (exit $LASTEXITCODE)" }
        }

        $ok = $false
        for ($i = 1; $i -le 10; $i++) {
            $health = & curl.exe -fsS --max-time 5 "http://${pubIp}/api/health" 2>$null
            if ($LASTEXITCODE -eq 0 -and $health) { $ok = $true; break }
            Start-Sleep -Seconds 2
        }
        if (-not $ok) { throw "http://${pubIp}/api/health did not respond" }
        Write-Host "/api/health: $health"
        $sys = & curl.exe -fsS --max-time 10 "http://${pubIp}/api/system"
        Write-Host "/api/system: $sys"
        Write-Host "`nApplication is UP at http://${pubIp}/"
        Write-Host "Start your local Windows HPC Compute Worker with:"
        Write-Host "  uv run python -m src.worker.client --api-url http://${pubIp} --poll-interval 2.0 --device cpu"
    }

    "down" {
        Write-Host "=== Stopping application services and EC2 instance $InstanceId ($AwsRegion) ==="
        $st = Get-InstanceState
        Write-Host "Current EC2 state: $st"
        if ($st -eq "running") {
            $pubIp = Get-InstancePublicIp
            if ($pubIp -and $pubIp -ne "None" -and (Test-Path -LiteralPath $KeyPath -PathType Leaf)) {
                Write-Host "Gracefully stopping cloud-hpc-deblur.service and nginx on $pubIp..."
                & ssh.exe -i $KeyPath -o BatchMode=yes -o IdentitiesOnly=yes -o ConnectTimeout=10 -- "${SshUser}@${pubIp}" "sudo systemctl stop cloud-hpc-deblur.service nginx"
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
        $st = Get-InstanceState
        $pubIp = Get-InstancePublicIp
        Write-Host "Instance ${InstanceId}: state=$st public_ip=$pubIp"
        if ($st -eq "running" -and $pubIp -and $pubIp -ne "None") {
            $h = & curl.exe -fsS --max-time 5 "http://${pubIp}/api/health" 2>&1
            Write-Host "Live /api/health: $h"
        }
        Invoke-AwsChargeAudit
    }
}
