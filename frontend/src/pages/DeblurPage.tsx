import { useState, useRef, useCallback, useEffect } from 'react'
import { Upload, X, ChevronDown, AlertTriangle } from 'lucide-react'
import { submitJob, getJobResult, getRestoredImageUrl, getBlurredImageUrl, getDownloadUrl, resolveAssetUrl, ApiError } from '../services/api'
import { useJobPoller, useSystemInfo } from '../hooks/useApi'
import { Card } from '../components/Card'
import { Badge } from '../components/Badge'
import { ProgressBar } from '../components/ProgressBar'
import { formatMs, formatSeconds, modeLabel, stageLabelDisplay } from '../utils/format'
import type { ExecutionMode, InferenceDevice, SchedulerType, JobResultResponse, JobStage } from '../types/api'

const STAGE_ORDER: JobStage[] = [
  'queued', 'preprocessing', 'model_inference',
  'postprocessing', 'metrics_evaluation', 'completed',
]

function stageProgress(stage: JobStage): number {
  const idx = STAGE_ORDER.indexOf(stage)
  if (idx < 0 || stage === 'failed') return 0
  return Math.round((idx / (STAGE_ORDER.length - 1)) * 100)
}

export function DeblurPage() {
  const { sysInfo } = useSystemInfo(15_000)

  // ── File state ────────────────────────────────────────────────────────────
  const [blurFile, setBlurFile] = useState<File | null>(null)
  const [refFile, setRefFile] = useState<File | null>(null)
  const [blurPreview, setBlurPreview] = useState<string | null>(null)

  // ── Config state ──────────────────────────────────────────────────────────
  const [mode, setMode] = useState<ExecutionMode>('sequential')
  const [processes, setProcesses] = useState(1)
  const [threads, setThreads] = useState(1)
  const [device, setDevice] = useState<InferenceDevice>('cpu')
  const [scheduler, setScheduler] = useState<SchedulerType>('static')

  // ── Submission state ──────────────────────────────────────────────────────
  const [submitting, setSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [jobId, setJobId] = useState<string | null>(null)

  // ── Result state ──────────────────────────────────────────────────────────
  const [result, setResult] = useState<JobResultResponse | null>(null)
  const [sliderPos, setSliderPos] = useState(50)
  const sliderRef = useRef<HTMLDivElement>(null)

  const { status: jobStatus, done, error: pollError } = useJobPoller(jobId, 2000)

  // Once done, fetch the full result
  useEffect(() => {
    if (!done || !jobId || jobStatus?.status === 'failed') return
    getJobResult(jobId)
      .then((r) => setResult(r))
      .catch(() => { /* result not available */ })
  }, [done, jobId, jobStatus?.status])

  // ── Helpers ───────────────────────────────────────────────────────────────
  const handleBlurFile = useCallback((f: File) => {
    if (f.size > 25 * 1024 * 1024) {
      setSubmitError('Image file exceeds maximum allowed size of 25 MB.')
      return
    }
    setBlurFile(f)
    setBlurPreview(URL.createObjectURL(f))
    setResult(null)
    setJobId(null)
    setSubmitError(null)
  }, [])

  const handleDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault()
    const f = e.dataTransfer.files[0]
    if (f) handleBlurFile(f)
  }, [handleBlurFile])

  const handleSubmit = useCallback(async () => {
    if (!blurFile) return
    setSubmitting(true)
    setSubmitError(null)
    setResult(null)
    setJobId(null)
    try {
      const resp = await submitJob({
        image: blurFile,
        referenceImage: refFile,
        mode,
        processes,
        threads,
        device,
        scheduler,
      })
      setJobId(resp.job_id)
    } catch (e) {
      if (e instanceof ApiError) {
        if (e.status === 409) {
          setSubmitError('HPC engine is busy — only one job runs at a time. Please wait and retry.')
        } else if (e.status === 400) {
          setSubmitError(`Validation error: ${e.detail}`)
        } else {
          setSubmitError(`Server error (${e.status}): ${e.detail}`)
        }
      } else {
        setSubmitError('Could not reach the backend. Is FastAPI running?')
      }
    } finally {
      setSubmitting(false)
    }
  }, [blurFile, refFile, mode, processes, threads, device, scheduler])

  // Comparison slider
  const handleSliderDrag = useCallback((e: React.MouseEvent) => {
    if (!sliderRef.current) return
    const rect = sliderRef.current.getBoundingClientRect()
    const x = e.clientX - rect.left
    setSliderPos(Math.round((x / rect.width) * 100))
  }, [])

  const workerOnline = sysInfo?.worker?.online ?? sysInfo?.hpc.worker_online ?? false
  const isHubOnly = sysInfo?.hpc.execution_source === 'api_hub_only'
  const isWorkerOfflineInHubMode = Boolean(sysInfo && !workerOnline && isHubOnly)
  const maxCores = workerOnline
    ? (sysInfo?.worker?.cpu?.logical_cores ?? sysInfo?.hpc.max_openmp_threads ?? 16)
    : sysInfo?.hpc.execution_source === 'api_hub_only'
      ? 16
      : (sysInfo?.cpu.logical_cores ?? 16)
  const cudaAvailable = workerOnline
    ? (sysInfo?.worker?.gpu?.available ?? false)
    : (sysInfo?.gpu.available ?? false)
  const mpiSupported = workerOnline
    ? (sysInfo?.worker?.mpi_supported ?? true)
    : sysInfo?.hpc.execution_source === 'api_hub_only'
      ? true
      : (sysInfo?.hpc.mpi_supported ?? true)

  const processOptions = [2, 4, 8].filter((p) => p <= maxCores)
  const threadOptions = [2, 4, 8, 16].filter((t) => t <= maxCores)
  const effectiveProcessOptions = processOptions.length > 0 ? processOptions : [1]
  const effectiveThreadOptions = threadOptions.length > 0 ? threadOptions : [1]

  const handleModeChange = (nextMode: ExecutionMode) => {
    setMode(nextMode)
    if (nextMode === 'sequential') {
      setProcesses(1)
      setThreads(1)
    } else if (nextMode === 'openmp') {
      setProcesses(1)
      setThreads(effectiveThreadOptions[0])
    } else if (nextMode === 'mpi') {
      setProcesses(effectiveProcessOptions[0])
      setThreads(1)
    } else {
      setProcesses(effectiveProcessOptions[0])
      setThreads(effectiveThreadOptions[0])
    }
  }

  return (
    <div className="p-6 space-y-6">
      <div>
        <h1 className="text-hpc-text text-xl font-bold">Deblur Image</h1>
        <p className="text-hpc-textMuted text-sm mt-1">
          Upload a blurry image, configure the HPC execution mode, and run NAFNet deblurring.
        </p>
      </div>

      {isWorkerOfflineInHubMode && (
        <div
          role="alert"
          className="bg-hpc-warning/10 border border-hpc-warning/40 rounded-lg p-3.5 flex items-start gap-3 text-xs"
        >
          <AlertTriangle size={18} className="text-hpc-warning flex-shrink-0 mt-0.5" />
          <div className="space-y-1">
            <div className="text-hpc-warning font-semibold">
              Compute Worker Offline — Jobs Will Queue Until Worker Reconnects
            </div>
            <p className="text-hpc-textMuted">
              The EC2 API hub does not run NAFNet, OpenMP, or MPI locally. Submitted jobs will remain in{' '}
              <span className="font-mono text-hpc-text">queued</span> state until the remote HPC compute worker
              connects and sends a heartbeat ({sysInfo?.worker?.note ?? 'no heartbeat received yet'}).
            </p>
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-6">
        {/* ── Left: Upload + Config ── */}
        <div className="space-y-4">
          {/* Blurry image upload */}
          <Card title="Blurry Image (required)">
            <div
              onDrop={handleDrop}
              onDragOver={(e) => e.preventDefault()}
              className="border-2 border-dashed border-hpc-border rounded-lg p-6 text-center cursor-pointer hover:border-hpc-accent/60 transition-colors"
              onClick={() => document.getElementById('blur-input')?.click()}
            >
              <input
                id="blur-input"
                type="file"
                accept=".png,.jpg,.jpeg,.bmp,.webp"
                className="hidden"
                onChange={(e) => { if (e.target.files?.[0]) handleBlurFile(e.target.files[0]) }}
              />
              {blurPreview ? (
                <div className="relative">
                  <img src={blurPreview} alt="Blurry preview" className="max-h-48 mx-auto rounded object-contain" />
                  <button
                    type="button"
                    className="absolute top-0 right-0 bg-hpc-danger/80 rounded-full p-0.5 text-white"
                    onClick={(e) => { e.stopPropagation(); setBlurFile(null); setBlurPreview(null) }}
                  >
                    <X size={14} />
                  </button>
                  <p className="text-hpc-textMuted text-xs mt-2">{blurFile?.name}</p>
                </div>
              ) : (
                <>
                  <Upload size={32} className="mx-auto text-hpc-textMuted mb-2" />
                  <p className="text-hpc-textMuted text-sm">Drop or click to upload a blurry image</p>
                  <p className="text-hpc-textMuted text-xs mt-1">PNG, JPEG, BMP, WebP · max 25 MB</p>
                </>
              )}
            </div>
          </Card>

          {/* Optional reference image */}
          <Card title="Reference Image (optional — enables PSNR/SSIM)">
            <div className="flex items-center gap-3">
              <div
                className="flex-1 border border-dashed border-hpc-border rounded p-3 text-center cursor-pointer hover:border-hpc-accent/40 transition-colors"
                onClick={() => document.getElementById('ref-input')?.click()}
              >
                <input
                  id="ref-input"
                  type="file"
                  accept=".png,.jpg,.jpeg,.bmp,.webp"
                  className="hidden"
                  onChange={(e) => { if (e.target.files?.[0]) setRefFile(e.target.files[0]) }}
                />
                <p className="text-hpc-textMuted text-xs">
                  {refFile ? refFile.name : 'Upload sharp ground-truth image'}
                </p>
              </div>
              {refFile && (
                <button
                  type="button"
                  onClick={() => setRefFile(null)}
                  className="text-hpc-danger hover:text-hpc-danger/80"
                >
                  <X size={16} />
                </button>
              )}
            </div>
            <p className="text-hpc-textMuted text-xs mt-2">
              Without a reference image, PSNR and SSIM cannot be calculated.
            </p>
          </Card>

          {/* Execution config */}
          <Card title="Execution Configuration">
            <div className="space-y-4">
              {/* Mode */}
              <div>
                <label className="text-hpc-textMuted text-xs block mb-1">Execution Mode</label>
                <div className="grid grid-cols-2 gap-2">
                  {(['sequential', 'openmp', 'mpi', 'hybrid'] as ExecutionMode[]).map((m) => (
                    <button
                      key={m}
                      type="button"
                      onClick={() => handleModeChange(m)}
                      className={[
                        'py-2 px-3 rounded border text-sm font-medium transition-colors',
                        mode === m
                          ? 'bg-hpc-accent/20 border-hpc-accent text-hpc-accent'
                          : 'bg-hpc-panel border-hpc-border text-hpc-textMuted hover:text-hpc-text',
                      ].join(' ')}
                    >
                      {modeLabel(m)}
                    </button>
                  ))}
                </div>
              </div>

              {/* Process / thread counts */}
              <div className="grid grid-cols-2 gap-4">
                {(mode === 'mpi' || mode === 'hybrid') && (
                  <div>
                    <label className="text-hpc-textMuted text-xs block mb-1">MPI Processes</label>
                    <select
                      className="w-full bg-hpc-panel border border-hpc-border rounded px-3 py-2 text-hpc-text text-sm"
                      value={processes}
                      onChange={(e) => setProcesses(Number(e.target.value))}
                    >
                      {effectiveProcessOptions.map((p) => (
                        <option key={p} value={p}>{p}</option>
                      ))}
                    </select>
                  </div>
                )}
                {(mode === 'openmp' || mode === 'hybrid') && (
                  <div>
                    <label className="text-hpc-textMuted text-xs block mb-1">OpenMP Threads</label>
                    <select
                      className="w-full bg-hpc-panel border border-hpc-border rounded px-3 py-2 text-hpc-text text-sm"
                      value={threads}
                      onChange={(e) => setThreads(Number(e.target.value))}
                    >
                      {effectiveThreadOptions.map((t) => (
                        <option key={t} value={t}>{t}</option>
                      ))}
                    </select>
                  </div>
                )}
              </div>

              {(mode === 'mpi' || mode === 'hybrid') && workerOnline && !mpiSupported && (
                <div className="bg-hpc-warning/10 border border-hpc-warning/30 rounded p-2.5 text-hpc-warning text-xs">
                  Connected worker reports MPI unavailable ({sysInfo?.worker?.mpi_vendor ?? 'missing runtime/mpi4py'}). Submitting in {modeLabel(mode)} mode will be rejected.
                </div>
              )}

              {/* Device */}
              <div>
                <label className="text-hpc-textMuted text-xs block mb-1">Inference Device</label>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => setDevice('cpu')}
                    className={[
                      'py-2 px-3 rounded border text-sm font-medium transition-colors',
                      device === 'cpu'
                        ? 'bg-hpc-accent/20 border-hpc-accent text-hpc-accent'
                        : 'bg-hpc-panel border-hpc-border text-hpc-textMuted hover:text-hpc-text',
                    ].join(' ')}
                  >
                    CPU
                  </button>
                  <button
                    type="button"
                    disabled={!cudaAvailable}
                    onClick={() => { if (cudaAvailable) setDevice('cuda') }}
                    title={!cudaAvailable ? 'CUDA not available on this host' : undefined}
                    className={[
                      'py-2 px-3 rounded border text-sm font-medium transition-colors',
                      !cudaAvailable
                        ? 'opacity-40 cursor-not-allowed bg-hpc-panel border-hpc-border text-hpc-textMuted'
                        : device === 'cuda'
                          ? 'bg-hpc-success/20 border-hpc-success text-hpc-success'
                          : 'bg-hpc-panel border-hpc-border text-hpc-textMuted hover:text-hpc-text',
                    ].join(' ')}
                  >
                    CUDA {!cudaAvailable && '(unavailable)'}
                  </button>
                </div>
              </div>

              {/* Scheduler */}
              <div>
                <label className="text-hpc-textMuted text-xs block mb-1">Workload Scheduler</label>
                <div className="relative">
                  <select
                    className="w-full appearance-none bg-hpc-panel border border-hpc-border rounded px-3 py-2 text-hpc-text text-sm pr-8"
                    value={scheduler}
                    onChange={(e) => setScheduler(e.target.value as SchedulerType)}
                  >
                    <option value="static">Static</option>
                    <option value="dynamic">Dynamic</option>
                  </select>
                  <ChevronDown size={14} className="absolute right-2 top-1/2 -translate-y-1/2 text-hpc-textMuted pointer-events-none" />
                </div>
              </div>

              {/* Submit */}
              <button
                type="button"
                disabled={!blurFile || submitting || !!jobId && !done}
                onClick={() => void handleSubmit()}
                className={[
                  'w-full py-2.5 rounded font-semibold text-sm transition-colors',
                  blurFile && !submitting && !(!!jobId && !done)
                    ? 'bg-hpc-accent hover:bg-hpc-accentHover text-white'
                    : 'bg-hpc-panel text-hpc-textMuted cursor-not-allowed',
                ].join(' ')}
              >
                {submitting ? 'Submitting…' : (jobId && !done) ? 'Job running…' : 'Submit Job'}
              </button>

              {submitError && (
                <div className="bg-hpc-danger/10 border border-hpc-danger/30 rounded p-3 text-hpc-danger text-sm">
                  {submitError}
                </div>
              )}
            </div>
          </Card>
        </div>

        {/* ── Right: Status + Results ── */}
        <div className="space-y-4">
          {/* Job status */}
          {jobId && jobStatus && (
            <Card title="Job Status">
              <div className="space-y-3">
                <div className="flex items-center justify-between">
                  <span className="font-mono text-hpc-text text-xs">{jobId}</span>
                  <Badge
                    label={jobStatus.status}
                    variant={
                      jobStatus.status === 'completed' ? 'success'
                      : jobStatus.status === 'failed' ? 'danger'
                      : jobStatus.status === 'running' ? 'accent'
                      : 'warning'
                    }
                  />
                </div>
                <div className="space-y-1">
                  <div className="flex justify-between text-xs text-hpc-textMuted">
                    <span>{stageLabelDisplay(jobStatus.stage)}</span>
                    <span>{jobStatus.elapsed_seconds.toFixed(1)}s elapsed</span>
                  </div>
                  <ProgressBar value={stageProgress(jobStatus.stage)} />
                </div>
                {jobStatus.status === 'queued' && isWorkerOfflineInHubMode && (
                  <div className="bg-hpc-warning/10 border border-hpc-warning/30 rounded p-2 text-hpc-warning text-xs">
                    Waiting for an online compute worker to claim and execute this queued job…
                  </div>
                )}
                {/* Log tail */}
                {jobStatus.logs.length > 0 && (
                  <div className="bg-hpc-dark rounded p-2 font-mono text-xs text-hpc-textMuted space-y-0.5 max-h-32 overflow-y-auto">
                    {jobStatus.logs.slice(-6).map((l, i) => (
                      <div key={i}>{l}</div>
                    ))}
                  </div>
                )}
                {pollError && (
                  <div className="text-hpc-danger text-xs">{pollError}</div>
                )}
              </div>
            </Card>
          )}

          {/* Result */}
          {result && (
            <>
              {/* Timing */}
              <Card title="Timing Breakdown">
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <div className="text-hpc-textMuted text-xs">Preprocessing</div>
                    <div className="text-hpc-text font-mono text-sm">{formatMs(result.timing_breakdown.preprocessing_ms)}</div>
                  </div>
                  <div>
                    <div className="text-hpc-textMuted text-xs">NAFNet Inference</div>
                    <div className="text-hpc-text font-mono text-sm">{formatMs(result.timing_breakdown.inference_ms)}</div>
                  </div>
                  <div>
                    <div className="text-hpc-textMuted text-xs">Postprocessing</div>
                    <div className="text-hpc-text font-mono text-sm">{formatMs(result.timing_breakdown.postprocessing_ms)}</div>
                  </div>
                  <div>
                    <div className="text-hpc-textMuted text-xs">Metric Calculation</div>
                    <div className="text-hpc-text font-mono text-sm">{formatMs(result.timing_breakdown.metric_calculation_ms)}</div>
                  </div>
                  <div>
                    <div className="text-hpc-textMuted text-xs">Total Compute</div>
                    <div className="text-hpc-accent font-mono font-bold text-sm">{formatMs(result.timing_breakdown.total_compute_ms)}</div>
                  </div>
                  <div>
                    <div className="text-hpc-textMuted text-xs">Wall Time</div>
                    <div className="text-hpc-text font-mono text-sm">{formatSeconds(result.timing_breakdown.total_wall_time_s)}</div>
                  </div>
                  {result.timing_breakdown.mpi_comm_ms != null && (
                    <div>
                      <div className="text-hpc-textMuted text-xs">MPI Comm Overhead</div>
                      <div className="text-hpc-text font-mono text-sm">{formatMs(result.timing_breakdown.mpi_comm_ms)}</div>
                    </div>
                  )}
                  {result.timing_breakdown.network_transfer_ms != null && (
                    <div>
                      <div className="text-hpc-textMuted text-xs">Worker Transfer</div>
                      <div className="text-hpc-text font-mono text-sm">{formatMs(result.timing_breakdown.network_transfer_ms)}</div>
                    </div>
                  )}
                  {result.timing_breakdown.peak_rss_mb != null && (
                    <div>
                      <div className="text-hpc-textMuted text-xs">Peak Worker RSS</div>
                      <div className="text-hpc-text font-mono text-sm">{result.timing_breakdown.peak_rss_mb.toFixed(1)} MB</div>
                    </div>
                  )}
                </div>
              </Card>

              {/* Quality metrics */}
              <Card title="Quality Metrics">
                {result.quality_metrics.reference_available ? (
                  <div className="grid grid-cols-2 gap-4">
                    <div>
                      <div className="text-hpc-textMuted text-xs">PSNR</div>
                      <div className="text-hpc-success font-mono font-bold text-lg">
                        {result.quality_metrics.psnr_db?.toFixed(2)} dB
                      </div>
                    </div>
                    <div>
                      <div className="text-hpc-textMuted text-xs">SSIM</div>
                      <div className="text-hpc-success font-mono font-bold text-lg">
                        {result.quality_metrics.ssim?.toFixed(4)}
                      </div>
                    </div>
                    {result.quality_metrics.note && (
                      <div className="col-span-2 text-hpc-textMuted text-xs">{result.quality_metrics.note}</div>
                    )}
                  </div>
                ) : (
                  <div className="text-hpc-textMuted text-sm">
                    Not available — reference image not provided.
                    <div className="text-xs mt-1 opacity-70">{result.quality_metrics.note}</div>
                  </div>
                )}
              </Card>

              {/* Image comparison slider */}
              <Card title="Before / After Comparison">
                <div
                  ref={sliderRef}
                  className="relative h-64 overflow-hidden rounded cursor-col-resize select-none"
                  onMouseMove={(e) => { if (e.buttons === 1) handleSliderDrag(e) }}
                >
                  {/* Restored (full width, bottom layer) */}
                  <img
                    src={resolveAssetUrl(result.urls.restored_deblurred ?? getRestoredImageUrl(result.job_id))}
                    alt="Restored"
                    className="absolute inset-0 w-full h-full object-contain"
                  />
                  {/* Blurry (clipped, top layer) */}
                  <div
                    className="absolute inset-0 overflow-hidden"
                    style={{ width: `${sliderPos}%` }}
                  >
                    <img
                      src={resolveAssetUrl(result.urls.input_blurred ?? getBlurredImageUrl(result.job_id))}
                      alt="Blurry"
                      className="absolute inset-0 w-full h-full object-contain"
                      style={{ width: `${100 / (sliderPos / 100)}%` }}
                    />
                  </div>
                  {/* Divider */}
                  <div
                    className="absolute top-0 bottom-0 w-0.5 bg-white/80 shadow"
                    style={{ left: `${sliderPos}%` }}
                  >
                    <div className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 w-6 h-6 rounded-full bg-white shadow flex items-center justify-center">
                      <span className="text-hpc-dark text-xs font-bold">⇔</span>
                    </div>
                  </div>
                  {/* Labels */}
                  <span className="absolute bottom-2 left-2 text-xs bg-black/60 text-white rounded px-1.5 py-0.5">Blurry</span>
                  <span className="absolute bottom-2 right-2 text-xs bg-black/60 text-white rounded px-1.5 py-0.5">Restored</span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={100}
                  value={sliderPos}
                  onChange={(e) => setSliderPos(Number(e.target.value))}
                  className="w-full mt-2 accent-hpc-accent"
                />
                <div className="mt-3 text-center">
                  <a
                    href={getDownloadUrl(result.job_id)}
                    download={`deblurred_${result.job_id}.png`}
                    className="inline-block px-4 py-2 bg-hpc-accent hover:bg-hpc-accentHover text-white text-sm rounded font-medium transition-colors"
                  >
                    Download Restored Image
                  </a>
                </div>
              </Card>

              {/* Image metadata */}
              <Card title="Image Metadata">
                <div className="grid grid-cols-2 gap-2 text-xs">
                  <div className="text-hpc-textMuted">Original Size</div>
                  <div className="text-hpc-text font-mono">{result.image_info.original_width}×{result.image_info.original_height}</div>
                  <div className="text-hpc-textMuted">Padded Size</div>
                  <div className="text-hpc-text font-mono">{result.image_info.padded_width}×{result.image_info.padded_height}</div>
                  <div className="text-hpc-textMuted">Channels</div>
                  <div className="text-hpc-text font-mono">{result.image_info.channels}</div>
                  <div className="text-hpc-textMuted">Mode</div>
                  <div className="text-hpc-text font-mono capitalize">{result.configuration.mode}</div>
                  <div className="text-hpc-textMuted">Workers</div>
                  <div className="text-hpc-text font-mono">{result.configuration.total_workers} ({result.configuration.processes}P×{result.configuration.threads}T)</div>
                </div>
              </Card>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
