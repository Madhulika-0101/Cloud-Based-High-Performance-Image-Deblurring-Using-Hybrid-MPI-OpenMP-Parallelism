import { useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { getJobResult, getDownloadUrl, ApiError } from '../services/api'
import { useRecentJobs } from '../hooks/useApi'
import { Card } from '../components/Card'
import { Badge } from '../components/Badge'
import { formatDate, formatSeconds, modeLabel, stageLabelDisplay } from '../utils/format'
import type { JobStatus, JobResultResponse } from '../types/api'

function statusVariant(s: JobStatus): 'success' | 'danger' | 'accent' | 'warning' | 'muted' {
  switch (s) {
    case 'completed': return 'success'
    case 'failed': return 'danger'
    case 'running': return 'accent'
    case 'queued': return 'warning'
    default: return 'muted'
  }
}

export function HistoryPage() {
  const { jobs, loading, error, refresh } = useRecentJobs(50, 30_000)
  const [expandedJob, setExpandedJob] = useState<string | null>(null)
  const [result, setResult] = useState<JobResultResponse | null>(null)
  const [resultLoading, setResultLoading] = useState(false)
  const [resultError, setResultError] = useState<string | null>(null)

  const handleExpand = async (jobId: string) => {
    if (expandedJob === jobId) {
      setExpandedJob(null)
      setResult(null)
      return
    }
    setExpandedJob(jobId)
    setResult(null)
    setResultError(null)
    const job = jobs.find((j) => j.job_id === jobId)
    if (job?.status !== 'completed') return
    setResultLoading(true)
    try {
      const r = await getJobResult(jobId)
      setResult(r)
    } catch (e) {
      setResultError(e instanceof ApiError ? e.detail : 'Could not load result.')
    } finally {
      setResultLoading(false)
    }
  }

  return (
    <div className="p-6 space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-hpc-text text-xl font-bold">Job History</h1>
          <p className="text-hpc-textMuted text-sm mt-1">
            Recent HPC deblurring jobs — click a row to expand details.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void refresh()}
          className="flex items-center gap-2 px-3 py-1.5 bg-hpc-panel border border-hpc-border rounded text-hpc-textMuted hover:text-hpc-text text-sm transition-colors"
        >
          <RefreshCw size={14} />
          Refresh
        </button>
      </div>

      {loading && <div className="text-hpc-textMuted text-sm">Loading job history…</div>}
      {error && <div className="text-hpc-danger text-sm">Error: {error}</div>}

      {!loading && jobs.length === 0 && !error && (
        <Card>
          <div className="text-center text-hpc-textMuted py-8">
            No jobs found. Submit a job on the Deblur Image page.
          </div>
        </Card>
      )}

      {jobs.map((job) => {
        const isExpanded = expandedJob === job.job_id
        return (
          <div key={job.job_id} className="bg-hpc-card border border-hpc-border rounded-lg overflow-hidden">
            {/* Row header */}
            <button
              type="button"
              onClick={() => void handleExpand(job.job_id)}
              className="w-full flex items-center gap-4 px-4 py-3 hover:bg-hpc-panel/50 transition-colors text-left"
            >
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-3 flex-wrap">
                  <span className="font-mono text-hpc-text text-xs">{job.job_id}</span>
                  <Badge label={job.status} variant={statusVariant(job.status)} />
                  <Badge label={stageLabelDisplay(job.stage)} variant="muted" />
                </div>
                <div className="text-hpc-textMuted text-xs mt-1">{formatDate(job.submitted_at)}</div>
              </div>
              <div className="flex items-center gap-4 text-right flex-shrink-0">
                <div>
                  <div className="text-hpc-textMuted text-xs">Elapsed</div>
                  <div className="text-hpc-text font-mono text-sm">{formatSeconds(job.elapsed_seconds)}</div>
                </div>
                <span className="text-hpc-textMuted text-sm">{isExpanded ? '▲' : '▼'}</span>
              </div>
            </button>

            {/* Expanded detail */}
            {isExpanded && (
              <div className="border-t border-hpc-border px-4 py-4 space-y-4">
                {/* Basic info */}
                <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-xs">
                  <div>
                    <div className="text-hpc-textMuted">Status</div>
                    <div className="text-hpc-text font-medium capitalize">{job.status}</div>
                  </div>
                  <div>
                    <div className="text-hpc-textMuted">Stage</div>
                    <div className="text-hpc-text">{stageLabelDisplay(job.stage)}</div>
                  </div>
                  {job.started_at && (
                    <div>
                      <div className="text-hpc-textMuted">Started</div>
                      <div className="text-hpc-text">{formatDate(job.started_at)}</div>
                    </div>
                  )}
                  {job.completed_at && (
                    <div>
                      <div className="text-hpc-textMuted">Completed</div>
                      <div className="text-hpc-text">{formatDate(job.completed_at)}</div>
                    </div>
                  )}
                </div>

                {/* Error */}
                {job.error && (
                  <div className="bg-hpc-danger/10 border border-hpc-danger/30 rounded p-3 text-hpc-danger text-xs">
                    <strong>Error:</strong> {job.error}
                  </div>
                )}

                {/* Logs */}
                {job.logs.length > 0 && (
                  <div>
                    <div className="text-hpc-textMuted text-xs mb-1">Execution Logs</div>
                    <div className="bg-hpc-dark rounded p-3 font-mono text-xs text-hpc-textMuted space-y-0.5 max-h-40 overflow-y-auto">
                      {job.logs.map((l, i) => <div key={i}>{l}</div>)}
                    </div>
                  </div>
                )}

                {/* Result details for completed jobs */}
                {job.status === 'completed' && (
                  <>
                    {resultLoading && expandedJob === job.job_id && (
                      <div className="text-hpc-textMuted text-xs">Loading result…</div>
                    )}
                    {resultError && expandedJob === job.job_id && (
                      <div className="text-hpc-danger text-xs">{resultError}</div>
                    )}
                    {result && expandedJob === job.job_id && (
                      <div className="space-y-3">
                        {/* Config */}
                        <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-xs">
                          <div>
                            <div className="text-hpc-textMuted">Mode</div>
                            <div className="text-hpc-text font-medium">{modeLabel(result.configuration.mode)}</div>
                          </div>
                          <div>
                            <div className="text-hpc-textMuted">Workers</div>
                            <div className="text-hpc-text font-mono">{result.configuration.total_workers} ({result.configuration.processes}P×{result.configuration.threads}T)</div>
                          </div>
                          <div>
                            <div className="text-hpc-textMuted">Device</div>
                            <div className="text-hpc-text font-mono uppercase">{result.configuration.device}</div>
                          </div>
                          <div>
                            <div className="text-hpc-textMuted">Image Size</div>
                            <div className="text-hpc-text font-mono">{result.image_info.original_width}×{result.image_info.original_height}</div>
                          </div>
                        </div>

                        {/* Timings */}
                        <div className="grid grid-cols-2 md:grid-cols-3 gap-3 text-xs">
                          <div>
                            <div className="text-hpc-textMuted">Preprocessing</div>
                            <div className="text-hpc-text font-mono">{result.timing_breakdown.preprocessing_ms.toFixed(1)} ms</div>
                          </div>
                          <div>
                            <div className="text-hpc-textMuted">Inference</div>
                            <div className="text-hpc-text font-mono">{result.timing_breakdown.inference_ms.toFixed(1)} ms</div>
                          </div>
                          <div>
                            <div className="text-hpc-textMuted">Postprocessing</div>
                            <div className="text-hpc-text font-mono">{result.timing_breakdown.postprocessing_ms.toFixed(1)} ms</div>
                          </div>
                          <div>
                            <div className="text-hpc-textMuted">Total Compute</div>
                            <div className="text-hpc-accent font-mono font-bold">{result.timing_breakdown.total_compute_ms.toFixed(1)} ms</div>
                          </div>
                          <div>
                            <div className="text-hpc-textMuted">Wall Time</div>
                            <div className="text-hpc-text font-mono">{formatSeconds(result.timing_breakdown.total_wall_time_s)}</div>
                          </div>
                          {result.timing_breakdown.mpi_comm_ms != null && (
                            <div>
                              <div className="text-hpc-textMuted">MPI Comm</div>
                              <div className="text-hpc-text font-mono">{result.timing_breakdown.mpi_comm_ms.toFixed(1)} ms</div>
                            </div>
                          )}
                          {result.timing_breakdown.network_transfer_ms != null && (
                            <div>
                              <div className="text-hpc-textMuted">Transfer</div>
                              <div className="text-hpc-text font-mono">{result.timing_breakdown.network_transfer_ms.toFixed(1)} ms</div>
                            </div>
                          )}
                          {result.timing_breakdown.peak_rss_mb != null && (
                            <div>
                              <div className="text-hpc-textMuted">Peak RSS</div>
                              <div className="text-hpc-text font-mono">{result.timing_breakdown.peak_rss_mb.toFixed(1)} MB</div>
                            </div>
                          )}
                        </div>

                        {/* Quality */}
                        <div>
                          <div className="text-hpc-textMuted text-xs mb-1">Quality Metrics</div>
                          {result.quality_metrics.reference_available ? (
                            <div className="flex gap-6 text-xs">
                              <div>
                                <span className="text-hpc-textMuted">PSNR: </span>
                                <span className="text-hpc-success font-mono font-bold">{result.quality_metrics.psnr_db?.toFixed(2)} dB</span>
                              </div>
                              <div>
                                <span className="text-hpc-textMuted">SSIM: </span>
                                <span className="text-hpc-success font-mono font-bold">{result.quality_metrics.ssim?.toFixed(4)}</span>
                              </div>
                            </div>
                          ) : (
                            <div className="text-hpc-textMuted text-xs">
                              Not available — reference image not provided.
                            </div>
                          )}
                        </div>

                        {/* Download */}
                        <a
                          href={getDownloadUrl(result.job_id)}
                          download={`deblurred_${result.job_id}.png`}
                          className="inline-block px-4 py-1.5 bg-hpc-accent hover:bg-hpc-accentHover text-white text-sm rounded font-medium transition-colors"
                        >
                          Download Restored Image
                        </a>
                      </div>
                    )}
                  </>
                )}
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}
