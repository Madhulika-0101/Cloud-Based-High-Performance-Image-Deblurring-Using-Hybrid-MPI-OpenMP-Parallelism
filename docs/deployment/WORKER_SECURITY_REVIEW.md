# Phase 7.3.6 — Worker Security Review

**Date:** 2026-12-02  
**Scope:** Security audit of `src/worker/client.py`, `src/worker/mpi_runner.py`, `src/api/routes/jobs.py`, and `src/api/job_manager.py`.

---

## 1. Existing Security Controls Verified

1. **Strict Job ID Validation (`src/api/job_manager.py:25-30`):** `^job_\d{8}_\d{6}_[a-zA-Z0-9]+$` prevents path traversal in job output/result paths.
2. **Concurrency Lock (`src/api/routes/jobs.py:56`):** Rejects concurrent submissions with HTTP `409 Conflict` to protect the `t3.small` API hub and compute node from overload.
3. **Upload Validation (`src/api/routes/jobs.py` + Nginx `client_max_body_size 30M`):** Validates image decoding (corrupt PNGs rejected with HTTP `400`).
4. **Worker Subprocess Isolation (`src/worker/client.py:185-233`):** Validates `processes <= logical_cores` and `processes * threads <= 2 * logical_cores`; executes MPI inside a `tempfile.TemporaryDirectory` using argv lists (`subprocess.run` without `shell=True`); enforces a 300 s timeout.
5. **No Secrets in URLs or Logs:** No API keys or AWS credentials appear in URLs, query parameters, or worker stdout logs.

---

## 2. Known Security Gap & Recommended Remediation (Not Silently Mutated)

- **Finding (`HIGH` for public internet exposure):** Worker endpoints (`/api/jobs/worker/heartbeat`, `/api/jobs/worker/poll`, `/api/jobs/worker/{job_id}/complete`, `/api/jobs/worker/{job_id}/fail`) are currently **unauthenticated over plain HTTP** on port 80 (`0.0.0.0/0`).
  - **Risk:** Any internet client could spoof worker heartbeats, claim pending jobs via `/worker/poll`, or submit forged deblurred results via `/worker/{job_id}/complete`.
  - **Why not changed during Phase 7.3.5:** Changing the API/worker protocol requires coordinated changes to `src/api/routes/jobs.py`, `src/worker/client.py`, systemd environment secrets, and automated tests (explicitly out of scope for silent modification during deployment).
  - **Recommended Production Remediation (Next Security Iteration):**
    1. Terminate TLS (HTTPS via Let's Encrypt/Certbot + Nginx on port 443) so bearer tokens are never transmitted in cleartext.
    2. Require a high-entropy shared secret (`HPC_WORKER_TOKEN` stored in a root-readable `0600` EnvironmentFile on EC2 and env var on the Windows worker) validated via constant-time `hmac.compare_digest` on `Authorization: Bearer <token>` in a FastAPI dependency for all `/api/jobs/worker/*` routes.
    3. Restrict CORS `allow_origins` in `src/api/app.py` (currently includes `"*"`) to the deployed origin.
    4. Remove the stale SSH rule (`<PREVIOUS_OPERATOR_IP>/32`) and IPv6 port 8000 rule from `sg-0e0007f4cddb1a637` if unused, and keep the EC2 instance **stopped** when not actively demoing (`hpc_aws_control.sh down`).
