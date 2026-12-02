# Rollback Runbook — Cloud-HPC Image Deblurring

**Deployed Timestamp:** `20261202_164138`  
**Manifest on EC2:** `/home/ubuntu/backups/manifests/deploy_20261202_164138.json`  
**Backups on EC2:** `/home/ubuntu/backups/api_20261202_164138.tar.gz`, `/home/ubuntu/backups/www_20261202_164138.tar.gz`, `/home/ubuntu/backups/systemd_20261202_164138/cloud-hpc-deblur.service.bak`

---

## 1. Standard Automated Rollback (From Windows PowerShell)

```powershell
& '<REPO_ROOT>\scripts\deploy\rollback_phase7_3_1.ps1' `
    -KeyPath '<PATH_TO_SSH_KEY.pem>' `
    -Ec2Host 'ubuntu@<CURRENT_EC2_IP>' `
    -BaseUrl 'http://<CURRENT_EC2_IP>' `
    -DeployTs '20261202_164138' `
    -Reason 'manual_rollback'
```

## 2. Exit Code Interpretation
- **Exit `0`:** Rollback completed cleanly, original API & frontend fingerprints restored, deployment-created `99-hpc-worker-mode.conf` removed (only after SHA-256 ownership verification), systemd reloaded, API restarted, Nginx reloaded, and external `/api/health` verified.
- **Exit `1`:** Pre-flight argument/manifest validation failed before mutating anything.
- **Exit `2` (`FAILED_AMBIGUOUS`):** Rollback halted because a file was modified externally (e.g., admin edited `99-hpc-worker-mode.conf` or unrelated files exist in `/var/www/cloud-hpc-deblur` or `src/api`). Do **NOT** force-delete; inspect the stderr message and manifest first.

## 3. Manual Recovery Fallback (If Automated Rollback Halts with Exit 2)
1. SSH into EC2 and inspect `/home/ubuntu/backups/manifests/deploy_20261202_164138.json`.
2. Restore API from `src/api.prev_20261202_164138` (or extract `/home/ubuntu/backups/api_20261202_164138.tar.gz` after verifying SHA-256 `ad428b269638dd03ebd89ab7bd23eb08343f3750293c149550aa3ef6208fce47`).
3. Restore frontend from `/var/www/cloud-hpc-deblur.prev_20261202_164138` (or extract `www_20261202_164138.tar.gz`, SHA-256 `949396e6bd6690af5a9e64258b1e26eab2c566d1c3490ff269c5e33c598c7cc5`).
4. Remove `/etc/systemd/system/cloud-hpc-deblur.service.d/99-hpc-worker-mode.conf` only if confirmed not administrator-modified.
5. Run: `sudo systemctl daemon-reload && sudo systemctl restart cloud-hpc-deblur.service && sudo nginx -t && sudo systemctl reload nginx`.
