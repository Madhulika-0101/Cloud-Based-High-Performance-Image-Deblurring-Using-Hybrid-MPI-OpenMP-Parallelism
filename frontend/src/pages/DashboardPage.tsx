import { useHealth, useSystemInfo, useRecentJobs } from '../hooks/useApi'
import { Card } from '../components/Card'
import { StatTile } from '../components/StatTile'
import { ProgressBar } from '../components/ProgressBar'
import { Badge } from '../components/Badge'
import { StatusDot } from '../components/StatusDot'
import { formatDate, statusColor } from '../utils/format'

const HISTORICAL_SPEEDUPS = [
  { label: 'Sequential P1T1', speedup: 1.0, compute: 1.0 },
  { label: 'OpenMP P1T2',     speedup: 1.0621, compute: 1.0624 },
  { label: 'OpenMP P1T4',     speedup: 0.9638, compute: 0.9584 },
  { label: 'MPI P2T1',        speedup: 1.4558, compute: 1.5503 },
  { label: 'MPI P4T1',        speedup: 2.0859, compute: 2.4164 },
  { label: 'Hybrid P2T2',     speedup: 1.4927, compute: 1.6194 },
  { label: 'Hybrid P2T4',     speedup: 1.4731, compute: 1.5687 },
  { label: 'Hybrid P4T2',     speedup: 2.1531, compute: 2.5072 },
  { label: 'CUDA P1T1',       speedup: 6.809,  compute: 24.7078 },
]

export function DashboardPage() {
  const { health, connected } = useHealth(10_000)
  const { sysInfo, loading: sysLoading } = useSystemInfo(15_000)
  const { jobs } = useRecentJobs(10, 20_000)

  const recentJobs = jobs.slice(0, 6)

  return (
    <div className="p-6 space-y-6">
      {/* Header */}
      <div className="flex items-start justify-between">
        <div>
          <h1 className="text-hpc-text text-xl font-bold leading-tight">
            Cloud-Based HPC Image Deblurring
          </h1>
          <p className="text-hpc-textMuted text-sm mt-1">
            NAFNet · Hybrid MPI-OpenMP · C++ OpenMP kernels · PyTorch
          </p>
        </div>
        <div className="text-right space-y-1">
          <StatusDot connected={connected} engineReady={health?.hpc_engine_ready} />
          {health?.active_job_id && (
            <div className="text-hpc-warning text-xs">
              Active job: <span className="font-mono">{health.active_job_id}</span>
            </div>
          )}
        </div>
      </div>

      {/* System telemetry row */}
      <div className="space-y-4">
        <div className="flex items-center gap-2 flex-wrap">
          <span className="text-hpc-text text-sm font-semibold">Live System Telemetry</span>
          <Badge label="Live" variant="accent" />
          {sysInfo?.worker?.online || sysInfo?.hpc.worker_online ? (
            <Badge
              label={`Worker Online${(sysInfo.worker?.hostname ?? sysInfo.hpc.worker_hostname) ? ` · ${sysInfo.worker?.hostname ?? sysInfo.hpc.worker_hostname}` : ''}`}
              variant="success"
            />
          ) : (
            <Badge label="Worker Offline" variant="warning" />
          )}
        </div>
        {sysInfo && !(sysInfo.worker?.online ?? sysInfo.hpc.worker_online) && sysInfo.hpc.execution_source === 'api_hub_only' && (
          <div
            role="alert"
            className="bg-hpc-warning/10 border border-hpc-warning/40 rounded-lg p-3 text-xs text-hpc-warning"
          >
            <strong>Compute Worker Offline:</strong> No remote HPC worker heartbeat is active. Submitted jobs will
            remain queued on the API hub until the compute worker connects.
          </div>
        )}
        {sysLoading ? (
          <div className="text-hpc-textMuted text-sm">Loading system info…</div>
        ) : sysInfo ? (
          <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
            {/* EC2 API Hub Card */}
            <Card title="EC2 API Host (Control & Storage Hub)">
              <div className="space-y-3">
                <div className="flex items-center justify-between flex-wrap gap-2">
                  <div className="text-xs text-hpc-textMuted">
                    Host: <span className="font-mono text-hpc-text">{sysInfo.api_hub?.hostname ?? 'API Host'}</span>
                    {' · '}
                    <span>{sysInfo.api_hub?.os_name ?? sysInfo.os_name}</span>
                  </div>
                  <Badge
                    label={`API: ${sysInfo.api_hub?.api_status ?? health?.status ?? 'healthy'}`}
                    variant="success"
                  />
                </div>
                {(() => {
                  const hubCpu = sysInfo.api_hub?.cpu ?? sysInfo.cpu
                  const hubMem = sysInfo.api_hub?.memory ?? sysInfo.memory
                  const hubDisk = sysInfo.api_hub?.disk ?? sysInfo.disk
                  const hubOmp = sysInfo.api_hub?.openmp_supported ?? (sysInfo.hpc.execution_source === 'local_host' ? sysInfo.hpc.openmp_supported : false)
                  const hubMpi = sysInfo.api_hub?.mpi_supported ?? (sysInfo.hpc.execution_source === 'local_host' ? sysInfo.hpc.mpi_supported : false)
                  const hubCpp = sysInfo.api_hub?.cpp_extension_loaded ?? (sysInfo.hpc.execution_source === 'local_host' ? sysInfo.hpc.cpp_extension_loaded : false)
                  const hubCuda = sysInfo.api_hub?.cuda_available ?? sysInfo.gpu.available
                  return (
                    <>
                      <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
                        <StatTile
                          label="API Host CPU"
                          value={`${hubCpu.current_usage_percent.toFixed(1)}%`}
                          sub={`${hubCpu.physical_cores}P / ${hubCpu.logical_cores}L · ${hubCpu.model.slice(0, 24)}`}
                        />
                        <StatTile
                          label="API Host RAM"
                          value={`${hubMem.used_percent.toFixed(1)}%`}
                          sub={`${(hubMem.total_gb - hubMem.available_gb).toFixed(2)} / ${hubMem.total_gb.toFixed(2)} GB`}
                        />
                        <StatTile
                          label="API Host Disk"
                          value={hubDisk ? `${hubDisk.used_percent.toFixed(1)}%` : 'N/A'}
                          sub={hubDisk ? `${hubDisk.free_gb.toFixed(1)} GB free / ${hubDisk.total_gb.toFixed(1)} GB` : 'Disk telemetry unavailable'}
                        />
                      </div>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        <ProgressBar label="API Host CPU Usage" value={hubCpu.current_usage_percent} />
                        <ProgressBar
                          label="API Host RAM Usage"
                          value={hubMem.used_percent}
                          color={hubMem.used_percent > 85 ? 'bg-hpc-danger' : 'bg-hpc-accent'}
                        />
                      </div>
                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
                        <div className="bg-hpc-panel border border-hpc-border rounded p-2">
                          <div className="text-hpc-textMuted">OpenMP</div>
                          <div className="text-hpc-text font-mono font-semibold">{hubOmp ? 'Available' : 'Not on API hub'}</div>
                        </div>
                        <div className="bg-hpc-panel border border-hpc-border rounded p-2">
                          <div className="text-hpc-textMuted">MPI</div>
                          <div className="text-hpc-text font-mono font-semibold">{hubMpi ? 'Available' : 'Not on API hub'}</div>
                        </div>
                        <div className="bg-hpc-panel border border-hpc-border rounded p-2">
                          <div className="text-hpc-textMuted">C++ Extension</div>
                          <div className="text-hpc-text font-mono font-semibold">{hubCpp ? 'Loaded' : 'Not on API hub'}</div>
                        </div>
                        <div className="bg-hpc-panel border border-hpc-border rounded p-2">
                          <div className="text-hpc-textMuted">CUDA GPU</div>
                          <div className="text-hpc-text font-mono font-semibold">{hubCuda ? 'Available' : 'Not on API hub'}</div>
                        </div>
                      </div>
                      <p className="text-hpc-textMuted text-xs">
                        {sysInfo.api_hub?.note ?? 'EC2 API hub handles HTTP requests, job persistence, and result storage.'}
                      </p>
                    </>
                  )
                })()}
              </div>
            </Card>

            {/* Connected WSL2 Compute Worker Card */}
            <Card title="Connected Compute Worker (WSL2 / HPC Node)">
              {(() => {
                const w = sysInfo.worker
                const wOnline = w?.online ?? sysInfo.hpc.worker_online ?? false
                const lastHbText = w?.last_heartbeat_at
                  ? `${w.last_heartbeat_age_s !== null && w.last_heartbeat_age_s !== undefined ? `${w.last_heartbeat_age_s.toFixed(1)}s ago` : ''} (${formatDate(w.last_heartbeat_at)})`
                  : 'No heartbeat received yet'
                return (
                  <div className="space-y-3">
                    <div className="flex items-center justify-between flex-wrap gap-2">
                      <div className="text-xs text-hpc-textMuted">
                        Worker: <span className="font-mono text-hpc-text">{w?.hostname ?? sysInfo.hpc.worker_hostname ?? 'Not connected'}</span>
                        {w?.os_name ? ` · ${w.os_name}` : ''}
                      </div>
                      <Badge
                        label={wOnline ? 'Online' : 'Offline'}
                        variant={wOnline ? 'success' : 'warning'}
                      />
                    </div>
                    <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
                      <StatTile
                        label="Last Heartbeat"
                        value={wOnline ? (w?.last_heartbeat_age_s !== null && w?.last_heartbeat_age_s !== undefined ? `${w.last_heartbeat_age_s.toFixed(1)}s ago` : 'Active') : 'Offline'}
                        sub={lastHbText}
                      />
                      <StatTile
                        label="Device Type"
                        value={w?.device_type ?? (wOnline ? 'CPU' : 'Unavailable')}
                        sub={wOnline ? 'Active worker target' : 'Worker offline'}
                      />
                      <StatTile
                        label="Worker CUDA"
                        value={
                          wOnline
                            ? (w?.gpu?.available ? (w.gpu.device_name ?? 'Available') : 'Unavailable')
                            : 'Unavailable'
                        }
                        sub={
                          wOnline
                            ? (w?.gpu?.available && w.gpu.total_vram_mb
                              ? `${(w.gpu.total_vram_mb / 1024).toFixed(1)} GB VRAM · CUDA ${w.gpu.cuda_version ?? ''}`
                              : 'No CUDA GPU detected on worker')
                            : 'Worker offline — GPU status unknown'
                        }
                      />
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      <StatTile
                        label="Worker CPU"
                        value={
                          wOnline && w?.cpu
                            ? `${w.cpu.current_usage_percent.toFixed(1)}% · ${w.cpu.physical_cores}P/${w.cpu.logical_cores}L`
                            : 'Unavailable'
                        }
                        sub={
                          wOnline && w?.cpu
                            ? w.cpu.model
                            : 'Worker offline — connect WSL2 worker to report CPU'
                        }
                      />
                      <StatTile
                        label="Worker RAM"
                        value={
                          wOnline && w?.memory
                            ? `${w.memory.used_percent.toFixed(1)}%`
                            : 'Unavailable'
                        }
                        sub={
                          wOnline && w?.memory
                            ? `${(w.memory.total_gb - w.memory.available_gb).toFixed(1)} / ${w.memory.total_gb.toFixed(1)} GB`
                            : 'Worker offline — connect WSL2 worker to report memory'
                        }
                      />
                    </div>
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
                      <StatTile
                        label="OpenMP"
                        value={
                          wOnline
                            ? (w?.openmp_supported ? `✓ ${w.max_openmp_threads ?? '?'}T` : '✗ Unavailable')
                            : '✗ Offline'
                        }
                        sub={wOnline ? (sysInfo.hpc.openmp_note ?? 'Worker OpenMP runtime') : 'Requires online worker'}
                      />
                      <StatTile
                        label="MPI"
                        value={
                          wOnline
                            ? (w?.mpi_supported ? '✓ Available' : '✗ Unavailable')
                            : '✗ Offline'
                        }
                        sub={wOnline ? (w?.mpi_vendor ?? sysInfo.hpc.mpi_note ?? 'MPI runtime') : 'Requires online worker'}
                      />
                      <StatTile
                        label="C++ Extension"
                        value={
                          wOnline
                            ? (w?.cpp_extension_loaded ? '✓ Loaded' : '✗ Missing')
                            : '✗ Offline'
                        }
                        sub={wOnline ? (sysInfo.hpc.cpp_extension_note ?? 'deblur_kernels') : 'Requires online worker'}
                      />
                      <StatTile
                        label="NAFNet Model"
                        value={
                          wOnline
                            ? (w?.model_checkpoint_available ? '✓ Ready' : '✗ Missing')
                            : '✗ Offline'
                        }
                        sub={wOnline ? (sysInfo.hpc.model_checkpoint_note ?? 'GoPro width32') : 'Stored on worker'}
                      />
                    </div>
                    <p className="text-hpc-textMuted text-xs">
                      {w?.note ?? 'Connect WSL2 compute worker to execute jobs.'}
                    </p>
                  </div>
                )
              })()}
            </Card>
          </div>
        ) : (
          <div className="text-hpc-danger text-sm">Could not load system telemetry.</div>
        )}
      </div>

      {/* Historical benchmark summary */}
      <div>
        <div className="flex items-center gap-2 mb-3">
          <span className="text-hpc-text text-sm font-semibold">Historical Benchmark Results</span>
          <Badge label="Measured · 4 images · 1280×720" variant="muted" />
        </div>
        <p className="text-hpc-textMuted text-xs mb-3">
          End-to-end wall speedup vs. sequential baseline (includes model loading and startup).
          Compute speedup measures rank-only compute time — a different timing scope.
          Synthetic-image PSNR/SSIM does not reflect natural image restoration quality.
        </p>
        <div className="overflow-x-auto">
          <table className="w-full text-sm border-collapse">
            <thead>
              <tr className="border-b border-hpc-border">
                <th className="text-left text-hpc-textMuted font-medium py-2 pr-4">Configuration</th>
                <th className="text-right text-hpc-textMuted font-medium py-2 pr-4">Wall Speedup</th>
                <th className="text-right text-hpc-textMuted font-medium py-2">Compute Speedup</th>
              </tr>
            </thead>
            <tbody>
              {HISTORICAL_SPEEDUPS.map((row) => (
                <tr key={row.label} className="border-b border-hpc-border/50 hover:bg-hpc-panel/40 transition-colors">
                  <td className="py-2 pr-4 text-hpc-text font-mono text-xs">{row.label}</td>
                  <td className="py-2 pr-4 text-right">
                    <span className={`font-mono text-xs ${row.speedup >= 2 ? 'text-hpc-success' : row.speedup < 1 ? 'text-hpc-warning' : 'text-hpc-text'}`}>
                      {row.speedup.toFixed(4)}×
                    </span>
                  </td>
                  <td className="py-2 text-right">
                    <span className={`font-mono text-xs ${row.compute >= 5 ? 'text-hpc-success' : row.compute < 1 ? 'text-hpc-warning' : 'text-hpc-text'}`}>
                      {row.compute.toFixed(4)}×
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="text-hpc-textMuted text-xs mt-2">
          ⚠ GPU steady-state inference speedup was ~35.6× in a separate measurement (excludes startup).
          Never mix wall-clock and compute timing scopes.
        </p>
      </div>

      {/* Recent jobs */}
      <Card title="Recent Jobs" className="mt-2">
        {recentJobs.length === 0 ? (
          <div className="text-hpc-textMuted text-sm text-center py-4">
            No jobs yet. Submit a job on the Deblur Image page.
          </div>
        ) : (
          <div className="space-y-2">
            {recentJobs.map((job) => (
              <div
                key={job.job_id}
                className="flex items-center justify-between py-2 border-b border-hpc-border/40 last:border-0"
              >
                <div>
                  <span className="text-hpc-text font-mono text-xs">{job.job_id}</span>
                  <div className="text-hpc-textMuted text-xs">{formatDate(job.submitted_at)}</div>
                </div>
                <div className="flex items-center gap-3">
                  <span className="text-hpc-textMuted text-xs">{job.elapsed_seconds.toFixed(1)}s</span>
                  <span className={`text-xs font-medium capitalize ${statusColor(job.status)}`}>
                    {job.status}
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>

      {/* OS info footer */}
      {sysInfo && (
        <div className="text-hpc-textMuted text-xs">
          OS: {sysInfo.os_name}
        </div>
      )}
    </div>
  )
}
