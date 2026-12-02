# Operations Runbook — Cloud-HPC Image Deblurring (AWS EC2 + Windows Worker)

**EC2 Instance:** `i-0fab9342ccfbb34c2` (`t3.small`, Ubuntu 24.04.5 LTS, `ap-southeast-2`)  
**Security Group:** `sg-0e0007f4cddb1a637` (`hpc-deblur-sg`)  
**AWS CLI Profile:** `madhulika`

---

## 1. Starting the Application (`up`)

From Windows PowerShell:
```powershell
& '<REPO_ROOT>\scripts\deploy\hpc_aws_control.ps1' up
```
Or from WSL2 / Git Bash:
```bash
bash <REPO_ROOT>/scripts/deploy/hpc_aws_control.sh up
```
What `up` does:
1. Starts EC2 instance `i-0fab9342ccfbb34c2` and waits for `instance-running` + `instance-status-ok`.
2. Retrieves the current public IP (note: without an Elastic IP, AWS assigns a new ephemeral public IP each time a stopped instance starts!).
3. Authorizes your workstation's current `/32` IP for SSH port 22 on `sg-0e0007f4cddb1a637`.
4. Verifies `cloud-hpc-deblur.service` and `nginx` are active (starting them if needed) and verifies `/api/health`, `/api/system`, and `/`.
5. Prints the exact command to launch your local Windows HPC Compute Worker against the live EC2 URL:
   ```powershell
   uv run python -m src.worker.client --api-url http://<EC2_PUBLIC_IP> --poll-interval 2.0 --device cpu
   ```

---

## 2. Stopping the Application & Verifying Zero Active Charges (`down`)

1. Stop your local Windows worker (`Ctrl+C`).
2. Run:
   ```powershell
   & '<REPO_ROOT>\scripts\deploy\hpc_aws_control.ps1' down
   ```
   (Or `bash .../hpc_aws_control.sh down`.)
3. Confirm the built-in AWS audit output reports:
   - `[OK] Running/Pending EC2 instances: NONE (0 compute charges accruing)`
   - `[OK] Elastic IPs: NONE`
   - `[OK] Active NAT Gateways: NONE`
   - `[OK] Active ALB/NLB Load Balancers: NONE`
   - `[OK] RDS DB Instances: NONE`

---

## 3. Read-Only Status & Billing Hygiene Check (`status`)

```powershell
& '<REPO_ROOT>\scripts\deploy\hpc_aws_control.ps1' status
```
