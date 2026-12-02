#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Cloud-HPC Image Deblurring — AWS EC2 & Application Lifecycle Control Script
#
# Usage:
#   ./hpc_aws_control.sh up      # Start EC2 instance, authorize current /32 SSH IP,
#                                # ensure Nginx + API hub are running, verify endpoints
#   ./hpc_aws_control.sh down    # Gracefully stop app services, stop EC2 instance,
#                                # wait until stopped, audit AWS to confirm zero active
#                                # compute instances or chargeable running services
#   ./hpc_aws_control.sh status  # Read-only EC2 status + full AWS active-resource audit
#
# Requirements:
#   - AWS CLI v2 configured with profile `madhulika` (override via AWS_PROFILE)
#   - curl, ssh (for `up` and graceful service stop on `down`)
# ==============================================================================

AWS_PROFILE="${AWS_PROFILE:-madhulika}"
AWS_REGION="${AWS_REGION:-ap-southeast-2}"
INSTANCE_ID="${INSTANCE_ID:-i-0fab9342ccfbb34c2}"
SECURITY_GROUP_ID="${SECURITY_GROUP_ID:-sg-0e0007f4cddb1a637}"
SSH_USER="${SSH_USER:-ubuntu}"
SSH_KEY_PATH="${SSH_KEY_PATH:-$HOME/hpc-deblur-key.pem}"
AWS_BIN="${AWS_BIN:-$(command -v aws || true)}"

if [ "$#" -ne 1 ]; then
    echo "Usage: $0 <up|down|status>" >&2
    exit 1
fi
ACTION="$1"

if [ ! -x "$AWS_BIN" ] && ! command -v "$AWS_BIN" >/dev/null 2>&1; then
    echo "ERROR: AWS CLI not found at '$AWS_BIN'. Set AWS_BIN or install AWS CLI v2." >&2
    exit 1
fi

aws_cmd() {
    "$AWS_BIN" --profile "$AWS_PROFILE" --region "$AWS_REGION" "$@"
}

get_instance_state() {
    aws_cmd ec2 describe-instances \
        --instance-ids "$INSTANCE_ID" \
        --query "Reservations[0].Instances[0].State.Name" \
        --output text | tr -d '\r'
}

get_instance_public_ip() {
    aws_cmd ec2 describe-instances \
        --instance-ids "$INSTANCE_ID" \
        --query "Reservations[0].Instances[0].PublicIpAddress" \
        --output text | tr -d '\r'
}

audit_aws_charges_and_active_resources() {
    echo "========================================================================"
    echo "  AWS Active Resource & Charge Audit (profile=$AWS_PROFILE, region=$AWS_REGION)"
    echo "========================================================================"

    local active_ec2
    active_ec2="$(aws_cmd ec2 describe-instances \
        --filters "Name=instance-state-name,Values=pending,running,stopping,shutting-down" \
        --query "Reservations[].Instances[].[InstanceId,InstanceType,State.Name,PublicIpAddress]" \
        --output text | tr -d '\r')"
    if [ -z "$active_ec2" ]; then
        echo "[OK] Running/Pending EC2 instances: NONE (0 compute charges accruing)"
    else
        echo "[ACTIVE] Running/Pending EC2 instances:"
        echo "$active_ec2"
    fi

    local all_ec2
    all_ec2="$(aws_cmd ec2 describe-instances \
        --query "Reservations[].Instances[].[InstanceId,InstanceType,State.Name,PublicIpAddress]" \
        --output text | tr -d '\r')"
    echo "[INFO] All EC2 instances in $AWS_REGION:"
    echo "${all_ec2:-  (none)}"

    local eips
    eips="$(aws_cmd ec2 describe-addresses \
        --query "Addresses[].[PublicIp,AllocationId,AssociationId]" \
        --output text | tr -d '\r')"
    if [ -z "$eips" ]; then
        echo "[OK] Elastic IPs: NONE (no idle EIP hourly charges)"
    else
        echo "[WARNING] Elastic IPs found (unattached EIPs incur hourly charges!):"
        echo "$eips"
    fi

    local nat_gws
    nat_gws="$(aws_cmd ec2 describe-nat-gateways \
        --filter "Name=state,Values=pending,available" \
        --query "NatGateways[].[NatGatewayId,State]" \
        --output text | tr -d '\r')"
    if [ -z "$nat_gws" ]; then
        echo "[OK] Active NAT Gateways: NONE"
    else
        echo "[WARNING] Active NAT Gateways:"
        echo "$nat_gws"
    fi

    local albs
    albs="$(aws_cmd elbv2 describe-load-balancers \
        --query "LoadBalancers[].[LoadBalancerName,Type,State.Code]" \
        --output text 2>/dev/null | tr -d '\r' || true)"
    if [ -z "$albs" ]; then
        echo "[OK] Active ALB/NLB Load Balancers: NONE"
    else
        echo "[WARNING] Active ALB/NLB Load Balancers:"
        echo "$albs"
    fi

    local rds_dbs
    rds_dbs="$(aws_cmd rds describe-db-instances \
        --query "DBInstances[].[DBInstanceIdentifier,DBInstanceStatus]" \
        --output text 2>/dev/null | tr -d '\r' || true)"
    if [ -z "$rds_dbs" ]; then
        echo "[OK] RDS DB Instances: NONE"
    else
        echo "[WARNING] RDS DB Instances:"
        echo "$rds_dbs"
    fi

    local volumes
    volumes="$(aws_cmd ec2 describe-volumes \
        --query "Volumes[].[VolumeId,Size,VolumeType,State]" \
        --output text | tr -d '\r')"
    echo "[INFO] EBS Volumes (note: stopped EC2 stops compute billing; persistent root EBS gp3 storage remains until terminated):"
    echo "${volumes:-  (none)}"

    local snapshots
    snapshots="$(aws_cmd ec2 describe-snapshots \
        --owner-ids self \
        --query "Snapshots[].[SnapshotId,VolumeSize,State]" \
        --output text | tr -d '\r')"
    echo "[INFO] Self-owned EBS Snapshots: ${snapshots:-NONE}"

    # Best-effort Cost Explorer query for current month (requires ce:GetCostAndUsage)
    local month_start tomorrow
    month_start="$(date -u +%Y-%m-01)"
    tomorrow="$(date -u -d '+1 day' +%Y-%m-%d 2>/dev/null || python3 -c 'import datetime; print((datetime.date.today()+datetime.timedelta(days=1)).isoformat())')"
    echo "[INFO] Month-to-date Cost Explorer check ($month_start to $tomorrow):"
    if ! "$AWS_BIN" --profile "$AWS_PROFILE" --region us-east-1 ce get-cost-and-usage \
        --time-period "Start=${month_start},End=${tomorrow}" \
        --granularity MONTHLY \
        --metrics "UnblendedCost" \
        --query "ResultsByTime[0].Total.UnblendedCost" \
        --output json 2>/dev/null; then
        echo "  (Cost Explorer unavailable or IAM ce:GetCostAndUsage not enabled; check AWS Billing Console)"
    fi
    echo "========================================================================"
}

cmd_up() {
    echo "=== Starting EC2 instance $INSTANCE_ID ($AWS_REGION) ==="
    local cur_state
    cur_state="$(get_instance_state)"
    echo "Current EC2 state: $cur_state"

    if [ "$cur_state" = "stopped" ]; then
        aws_cmd ec2 start-instances --instance-ids "$INSTANCE_ID" --output json >/dev/null
        echo "Waiting for instance to enter 'running' state..."
        aws_cmd ec2 wait instance-running --instance-ids "$INSTANCE_ID"
    elif [ "$cur_state" != "running" ]; then
        echo "Waiting for instance state '$cur_state' to reach 'running'..."
        aws_cmd ec2 wait instance-running --instance-ids "$INSTANCE_ID"
    fi

    echo "Waiting for EC2 system & instance status checks to pass..."
    aws_cmd ec2 wait instance-status-ok --instance-ids "$INSTANCE_ID"

    local pub_ip
    pub_ip="$(get_instance_public_ip)"
    echo "EC2 Public IP: $pub_ip"

    # Ensure current workstation /32 IP is authorized on TCP port 22
    local my_ip
    my_ip="$(curl -fsS --max-time 10 https://checkip.amazonaws.com | tr -d '\r\n')"
    if [[ "$my_ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        aws_cmd ec2 authorize-security-group-ingress \
            --group-id "$SECURITY_GROUP_ID" \
            --ip-permissions "IpProtocol=tcp,FromPort=22,ToPort=22,IpRanges=[{CidrIp=${my_ip}/32,Description=hpc-aws-control-up}]" \
            >/dev/null 2>&1 || true
        echo "SSH port 22 ensured for ${my_ip}/32 on $SECURITY_GROUP_ID"
    fi

    # Verify & start application services (cloud-hpc-deblur.service + nginx)
    if [ -f "$SSH_KEY_PATH" ]; then
        echo "Verifying application services over SSH..."
        ssh -i "$SSH_KEY_PATH" -o BatchMode=yes -o IdentitiesOnly=yes -o ConnectTimeout=15 \
            -o StrictHostKeyChecking=accept-new -- "${SSH_USER}@${pub_ip}" \
            "sudo systemctl is-active --quiet cloud-hpc-deblur.service || sudo systemctl start cloud-hpc-deblur.service; \
             sudo systemctl is-active --quiet nginx || sudo systemctl start nginx; \
             systemctl is-active cloud-hpc-deblur.service nginx"
    else
        echo "NOTE: SSH key not found at '$SSH_KEY_PATH' — skipping SSH service verification (services are systemd-enabled and start on boot)."
    fi

    echo "=== Verifying live HTTP application endpoints ==="
    local ok=0
    for attempt in 1 2 3 4 5 6 7 8 9 10; do
        if curl -fsS --max-time 5 "http://${pub_ip}/api/health" >/dev/null 2>&1; then
            ok=1
            break
        fi
        sleep 2
    done
    if [ "$ok" -ne 1 ]; then
        echo "ERROR: http://${pub_ip}/api/health did not respond within timeout" >&2
        exit 1
    fi

    echo -n "/api/health: "
    curl -fsS --max-time 10 "http://${pub_ip}/api/health"
    echo ""
    echo -n "/api/system: "
    curl -fsS --max-time 10 "http://${pub_ip}/api/system"
    echo ""
    echo "Frontend UI: http://${pub_ip}/ (HTTP $(curl -s -o /dev/null -w '%{http_code}' "http://${pub_ip}/"))"
    echo ""
    echo "Application is UP. Start your local Windows HPC Compute Worker with:"
    echo "  uv run python -m src.worker.client --api-url http://${pub_ip} --poll-interval 2.0 --device cpu"
}

cmd_down() {
    echo "=== Stopping application services and EC2 instance $INSTANCE_ID ($AWS_REGION) ==="
    local cur_state
    cur_state="$(get_instance_state)"
    echo "Current EC2 state: $cur_state"

    if [ "$cur_state" = "running" ]; then
        local pub_ip
        pub_ip="$(get_instance_public_ip)"
        if [ -n "$pub_ip" ] && [ "$pub_ip" != "None" ] && [ -f "$SSH_KEY_PATH" ]; then
            echo "Gracefully stopping cloud-hpc-deblur.service and nginx on ${pub_ip}..."
            ssh -i "$SSH_KEY_PATH" -o BatchMode=yes -o IdentitiesOnly=yes -o ConnectTimeout=10 \
                -- "${SSH_USER}@${pub_ip}" \
                "sudo systemctl stop cloud-hpc-deblur.service nginx" || echo "WARN: Graceful SSH stop skipped; proceeding to EC2 stop."
        fi
        echo "Stopping EC2 instance $INSTANCE_ID..."
        aws_cmd ec2 stop-instances --instance-ids "$INSTANCE_ID" --output json >/dev/null
        echo "Waiting for instance to enter 'stopped' state..."
        aws_cmd ec2 wait instance-stopped --instance-ids "$INSTANCE_ID"
    elif [ "$cur_state" = "stopping" ]; then
        echo "Instance already stopping; waiting for 'stopped' state..."
        aws_cmd ec2 wait instance-stopped --instance-ids "$INSTANCE_ID"
    elif [ "$cur_state" = "stopped" ]; then
        echo "EC2 instance $INSTANCE_ID is already stopped."
    else
        echo "WARNING: Unexpected instance state '$cur_state'" >&2
    fi

    echo "EC2 final state: $(get_instance_state)"
    audit_aws_charges_and_active_resources
}

cmd_status() {
    local cur_state pub_ip
    cur_state="$(get_instance_state)"
    pub_ip="$(get_instance_public_ip)"
    echo "Instance $INSTANCE_ID: state=$cur_state public_ip=$pub_ip"
    if [ "$cur_state" = "running" ] && [ -n "$pub_ip" ] && [ "$pub_ip" != "None" ]; then
        echo -n "Live /api/health: "
        curl -fsS --max-time 5 "http://${pub_ip}/api/health" 2>&1 || echo "(unreachable)"
        echo ""
    fi
    audit_aws_charges_and_active_resources
}

case "$ACTION" in
    up)     cmd_up ;;
    down)   cmd_down ;;
    status) cmd_status ;;
    *)
        echo "ERROR: Invalid argument '$ACTION'. Expected: up | down | status" >&2
        exit 1
        ;;
esac
