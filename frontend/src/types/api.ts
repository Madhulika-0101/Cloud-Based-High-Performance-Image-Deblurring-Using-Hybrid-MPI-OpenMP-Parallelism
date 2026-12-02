// API types matching the FastAPI backend schemas exactly.

export type ExecutionMode = 'sequential' | 'openmp' | 'mpi' | 'hybrid'
export type InferenceDevice = 'cpu' | 'cuda'
export type SchedulerType = 'static' | 'dynamic'
export type JobStatus = 'queued' | 'running' | 'completed' | 'failed'
export type JobStage =
  | 'queued'
  | 'preprocessing'
  | 'model_inference'
  | 'postprocessing'
  | 'metrics_evaluation'
  | 'completed'
  | 'failed'

export interface HealthResponse {
  status: string
  version: string
  timestamp: string
  hpc_engine_ready: boolean
  active_job_id: string | null
}

export interface CPUSystemInfo {
  model: string
  physical_cores: number
  logical_cores: number
  current_usage_percent: number
}

export interface MemorySystemInfo {
  total_gb: number
  available_gb: number
  used_percent: number
}

export interface DiskSystemInfo {
  total_gb: number
  free_gb: number
  used_percent: number
}

export interface GPUSystemInfo {
  available: boolean
  device_name: string | null
  total_vram_mb: number | null
  allocated_vram_mb: number | null
  reserved_vram_mb: number | null
  cuda_version: string | null
}

export interface HPCSystemInfo {
  openmp_supported: boolean
  max_openmp_threads: number
  mpi_supported: boolean
  mpi_vendor: string
  cpp_extension_loaded: boolean
  model_checkpoint_available: boolean
  execution_source?: string
  worker_online?: boolean
  worker_hostname?: string | null
  openmp_note?: string | null
  mpi_note?: string | null
  cpp_extension_note?: string | null
  model_checkpoint_note?: string | null
}

export interface ApiHubSystemInfo {
  role: string
  hostname: string
  os_name: string
  api_status: string
  cpu: CPUSystemInfo
  memory: MemorySystemInfo
  disk: DiskSystemInfo
  openmp_supported: boolean
  mpi_supported: boolean
  cpp_extension_loaded: boolean
  cuda_available: boolean
  note: string
}

export interface WorkerSystemInfo {
  online: boolean
  status: string
  hostname: string | null
  os_name: string | null
  last_heartbeat_at: string | null
  last_heartbeat_age_s: number | null
  device_type: string
  cpu: CPUSystemInfo | null
  memory: MemorySystemInfo | null
  gpu: GPUSystemInfo | null
  openmp_supported: boolean | null
  max_openmp_threads: number | null
  mpi_supported: boolean | null
  mpi_vendor: string | null
  cpp_extension_loaded: boolean | null
  model_checkpoint_available: boolean | null
  note: string
}

export interface SystemInfoResponse {
  cpu: CPUSystemInfo
  memory: MemorySystemInfo
  disk?: DiskSystemInfo
  gpu: GPUSystemInfo
  hpc: HPCSystemInfo
  api_hub?: ApiHubSystemInfo
  worker?: WorkerSystemInfo
  os_name: string
}

export interface JobSubmissionResponse {
  job_id: string
  status: JobStatus
  mode: ExecutionMode
  processes: number
  threads: number
  device: InferenceDevice
  submitted_at: string
  message: string
}

export interface JobStatusResponse {
  job_id: string
  status: JobStatus
  stage: JobStage
  elapsed_seconds: number
  submitted_at: string
  started_at: string | null
  completed_at: string | null
  logs: string[]
  error: string | null
}

export interface QualityMetrics {
  reference_available: boolean
  psnr_db: number | null
  ssim: number | null
  note: string | null
}

export interface TimingBreakdown {
  preprocessing_ms: number
  inference_ms: number
  postprocessing_ms: number
  metric_calculation_ms: number
  total_compute_ms: number
  total_wall_time_s: number
  mpi_comm_ms?: number | null
  network_transfer_ms?: number | null
  peak_rss_mb?: number | null
}

export interface ImageMetadata {
  original_height: number
  original_width: number
  padded_height: number
  padded_width: number
  channels: number
}

export interface ImageUrls {
  input_blurred: string
  reference_sharp: string | null
  restored_deblurred: string | null
  download_url: string | null
}

export interface JobConfiguration {
  mode: ExecutionMode
  processes: number
  threads: number
  total_workers: number
  device: InferenceDevice
  scheduler: SchedulerType
}

export interface JobResultResponse {
  job_id: string
  status: JobStatus
  configuration: JobConfiguration
  image_info: ImageMetadata
  urls: ImageUrls
  quality_metrics: QualityMetrics
  timing_breakdown: TimingBreakdown
}

export interface BenchmarkConfigRecord {
  mode: string
  processes: number
  threads: number
  total_workers: number
  device: string
  total_images: number
  wall_clock_time_s: number
  max_rank_time_s: number
  throughput_imgs_per_s: number
  mean_psnr_db: number
  mean_ssim: number
  mean_pre_ms: number
  mean_inf_ms: number
  mean_post_ms: number
  mean_metric_ms: number
  speedup: number
  parallel_efficiency_percent: number
}

export interface BenchmarkSummaryResponse {
  timestamp: string
  dataset_name: string
  total_configurations: number
  image_count: number
  configurations: BenchmarkConfigRecord[]
}

export interface ScalabilityRecord {
  label: string
  mode: string
  device: string
  num_procs: string
  num_threads: string
  image_limit: string
  mean_wall_s: string
  median_wall_s: string
  min_wall_s: string
  max_wall_s: string
  stdev_wall_s: string
  throughput_img_per_s: string
  status: string
  speedup: string
  parallel_efficiency: string
}

export interface ScalabilityResponse {
  total: number
  records: ScalabilityRecord[]
}

export interface PerImageRecord {
  mode: string
  processes: string
  threads: string
  image_id: string
  psnr: string
  ssim: string
  pre_ms: string
  inf_ms: string
  post_ms: string
  metric_ms: string
  total_ms: string
}

export interface PerImageResponse {
  total: number
  records: PerImageRecord[]
}

export interface ApiError {
  detail: string
}
