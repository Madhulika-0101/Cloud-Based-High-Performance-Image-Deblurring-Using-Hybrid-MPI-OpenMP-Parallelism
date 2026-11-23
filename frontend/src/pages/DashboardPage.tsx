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
      <div>
        <div className="flex items-center gap-2 mb-3">
          <span className="text-hpc-text text-sm font-semibold">Live System Telemetry</span>
          <Badge label="Live" variant="accent" />
        </div>
        {sysLoading ? (
          <div className="text-hpc-textMuted text-sm">Loading system info…</div>
        ) : sysInfo ? (
          <div className="space-y-4">
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <StatTile
                label="CPU"
                value={`${sysInfo.cpu.current_usage_percent.toFixed(1)}%`}
                sub={sysInfo.cpu.model.slice(0, 32)}
              />
              <StatTile
                label="Cores"
                value={`${sysInfo.cpu.physical_cores}P / ${sysInfo.cpu.logical_cores}L`}
                sub="Physical / Logical"
              />
              <StatTile
                label="RAM Used"
                value={`${sysInfo.memory.used_percent.toFixed(1)}%`}
                sub={`${(sysInfo.memory.total_gb - sysInfo.memory.available_gb).toFixed(1)} / ${sysInfo.memory.total_gb.toFixed(1)} GB`}
              />
              <StatTile
                label="GPU"
                value={sysInfo.gpu.available ? (sysInfo.gpu.device_name ?? 'Available') : 'Not Available'}
                sub={
                  sysInfo.gpu.available && sysInfo.gpu.total_vram_mb
                    ? `${(sysInfo.gpu.total_vram_mb / 1024).toFixed(1)} GB VRAM`
                    : 'CPU inference mode'
                }
              />
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <ProgressBar label="CPU Usage" value={sysInfo.cpu.current_usage_percent} />
              <ProgressBar
                label="RAM Usage"
                value={sysInfo.memory.used_percent}
                color={sysInfo.memory.used_percent > 85 ? 'bg-hpc-danger' : 'bg-hpc-accent'}
              />
            </div>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <StatTile
                label="OpenMP"
                value={sysInfo.hpc.openmp_supported ? `✓ ${sysInfo.hpc.max_openmp_threads}T` : '✗ N/A'}
                sub="Max threads"
              />
              <StatTile
                label="MPI"
                value={sysInfo.hpc.mpi_supported ? '✓ Available' : '✗ N/A'}
                sub={sysInfo.hpc.mpi_vendor}
              />
              <StatTile
                label="C++ Extension"
                value={sysInfo.hpc.cpp_extension_loaded ? '✓ Loaded' : '✗ Missing'}
                sub="deblur_kernels.pyd"
              />
              <StatTile
                label="NAFNet Model"
                value={sysInfo.hpc.model_checkpoint_available ? '✓ Ready' : '✗ Missing'}
                sub="GoPro width32"
              />
            </div>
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
