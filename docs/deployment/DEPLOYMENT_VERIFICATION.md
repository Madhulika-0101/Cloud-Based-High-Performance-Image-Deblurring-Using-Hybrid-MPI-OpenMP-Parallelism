# Phase 7.3.5 — Immediate Post-Deployment Hub Verification

**Deployment ID:** `20261202_164138`  
**Verification Time (UTC):** `2026-12-02T11:12:22Z – 11:13:04Z`  
**Target:** `http://13.238.195.73` (`i-0fab9342ccfbb34c2`)

---

## 1. Automated Hub Verification (Layers 1–5)

| Layer | Check | Observed Result | Status |
|---|---|---|---|
| **Layer 1** | Nginx availability (`GET /`) | HTTP 200 valid SPA HTML | **PASSED** |
| **Layer 2** | Frontend asset availability | 2 assets (`/assets/index-tIwmmKSu.js`, `/assets/index-vaHX-Szs.css`) HTTP 200, non-empty, zero `localhost:8000` | **PASSED** |
| **Layer 3** | API health (`GET /api/health`) | HTTP 200, `status=healthy`, `version=1.0.0` | **PASSED** |
| **Layer 4** | API system info (`GET /api/system`) | HTTP 200, `api_hub.role=api_hub`, `hpc.execution_source=api_hub_only`, `worker.online=False` | **PASSED** |
| **Layer 5** | Required API routes | `/api/jobs` (200), `/api/benchmarks` (200), `GET /api/jobs/worker/heartbeat` (405 FastAPI JSON `"Method Not Allowed"`) | **PASSED** |
| **Layers 6–9** | Worker heartbeat, polling, job dispatch, upload/retrieval | Verified separately in Phase 7.3.6 / 7.3.7 (`E2E_TEST_RESULTS.md`) | Separate phase |

---

## 2. Service Stability, Resources & Logs (Section 7.5)

- **API Service (`cloud-hpc-deblur.service`):** `ActiveState=active`, `SubState=running`, `MainPID=46469`, `NRestarts=0` (no restart loop), `MemoryCurrent=49.0 MB` (`49,025,024` bytes), `DropInPaths=/etc/systemd/system/cloud-hpc-deblur.service.d/99-hpc-worker-mode.conf`.
- **Nginx (`nginx.service`):** `active`.
- **Host Resources:** `1.9 GiB RAM` (`1.4 GiB available`), `2.0 GiB Swap` (`2.0 GiB free`), `/` disk `5.4G / 29G` (`20%`, `23G` free).
- **Journal Logs (`journalctl -u cloud-hpc-deblur.service -n 20`):** Clean shutdown of old PID `43908` and clean startup of PID `46469` at `11:12:15Z`, zero warnings/errors, all local and external probe requests returned expected `200`/`405` responses.
- **Manifest Final State:** `DEPLOYMENT_STATUS="VERIFIED"`, all 6 `STATE_*` fields `"COMPLETED"`, `DROPIN_CREATED_BY_DEPLOY="1"`.
