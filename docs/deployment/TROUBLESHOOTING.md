# Troubleshooting Guide — Cloud-HPC Image Deblurring

| Symptom | Likely Cause | Resolution |
|---|---|---|
| `ssh: connect to host ... port 22: Connection timed out` | Workstation dynamic public IP changed; EC2 SG `sg-0e0007f4cddb1a637` restricts port 22 to old `/32` IP | Run `hpc_aws_control.ps1 up` (or `aws ec2 authorize-security-group-ingress --profile madhulika --region ap-southeast-2` for your current `/32` IP). |
| Public IP changed after `down` -> `up` | EC2 has no Elastic IP attached (intentional, avoids idle EIP hourly charges when stopped) | Always use the new IP printed by `hpc_aws_control.ps1 up` in your browser and `--api-url` worker flag. |
| UI shows "Compute Worker Offline" (`api_hub_only`) | Local Windows worker daemon is not running or heartbeat >15 s stale | Start `uv run python -m src.worker.client --api-url http://<EC2_IP> --poll-interval 2.0 --device cpu` from the repository root. |
| Job returns HTTP `409 Conflict` | Another job is currently running (single-job concurrency lock) | Wait for active job to complete (stale running jobs auto-recover after 120 s). |
| Job returns HTTP `400` on upload | Corrupt image bytes or unsupported format | Upload a valid PNG/JPEG/BMP image under 30 MB. |
| `05_rollback.sh` exits `2` (`FAILED_AMBIGUOUS`) | Admin edited `99-hpc-worker-mode.conf` or out-of-band files exist in `src/api` or `/var/www/cloud-hpc-deblur` | Follow `ROLLBACK_RUNBOOK.md` Section 3 manual inspection steps. |
| API fails to start after change | Check `sudo journalctl -u cloud-hpc-deblur.service -n 50 --no-pager` | Verify `--workers 1`, `HPC_WORKER_MODE=1`, and `.venv` packages (`fastapi`, `uvicorn`, `psutil`, `cv2`, `numpy`, `filelock`). |
