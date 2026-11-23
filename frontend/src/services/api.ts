/**
 * Central API service layer.
 * All backend calls go through here — never hardcode localhost in components.
 */

import type {
  HealthResponse,
  SystemInfoResponse,
  JobSubmissionResponse,
  JobStatusResponse,
  JobResultResponse,
  BenchmarkSummaryResponse,
  ScalabilityResponse,
  PerImageResponse,
  ExecutionMode,
  InferenceDevice,
  SchedulerType,
} from '../types/api'

const BASE = import.meta.env.VITE_API_BASE_URL ?? ''

// Using a plain Error subclass compatible with erasableSyntaxOnly.
export class ApiError extends Error {
  status: number
  detail: string

  constructor(status: number, detail: string) {
    super(detail)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const url = `${BASE}${path}`
  const res = await fetch(url, { ...init })
  if (!res.ok) {
    let detail = `HTTP ${res.status}`
    try {
      const body = (await res.json()) as { detail?: string }
      if (body.detail) detail = body.detail
    } catch {
      /* ignore parse errors */
    }
    throw new ApiError(res.status, detail)
  }
  return res.json() as Promise<T>
}

// ── Health ──────────────────────────────────────────────────────────────────

export function getHealth(): Promise<HealthResponse> {
  return request<HealthResponse>('/api/health')
}

// ── System ──────────────────────────────────────────────────────────────────

export function getSystemInfo(): Promise<SystemInfoResponse> {
  return request<SystemInfoResponse>('/api/system')
}

// ── Jobs ────────────────────────────────────────────────────────────────────

export interface SubmitJobParams {
  image: File
  referenceImage?: File | null
  mode: ExecutionMode
  processes: number
  threads: number
  device: InferenceDevice
  scheduler: SchedulerType
}

export async function submitJob(params: SubmitJobParams): Promise<JobSubmissionResponse> {
  const form = new FormData()
  form.append('image', params.image)
  if (params.referenceImage) {
    form.append('reference_image', params.referenceImage)
  }
  form.append('mode', params.mode)
  form.append('processes', String(params.processes))
  form.append('threads', String(params.threads))
  form.append('device', params.device)
  form.append('scheduler', params.scheduler)

  return request<JobSubmissionResponse>('/api/jobs', {
    method: 'POST',
    body: form,
  })
}

export function getJobStatus(jobId: string): Promise<JobStatusResponse> {
  return request<JobStatusResponse>(`/api/jobs/${jobId}`)
}

export function getJobResult(jobId: string): Promise<JobResultResponse> {
  return request<JobResultResponse>(`/api/jobs/${jobId}/result`)
}

export function listRecentJobs(limit = 20): Promise<JobStatusResponse[]> {
  return request<JobStatusResponse[]>(`/api/jobs?limit=${limit}`)
}

/** Resolves an API relative path (e.g. /outputs/...) against the configured API base. */
export function resolveAssetUrl(path: string | null | undefined): string {
  if (!path) return ''
  if (path.startsWith('http://') || path.startsWith('https://')) return path
  return `${BASE}${path.startsWith('/') ? '' : '/'}${path}`
}

/** Returns the full URL for a job's restored image (served as static file). */
export function getRestoredImageUrl(jobId: string): string {
  return `${BASE}/outputs/jobs/${jobId}/restored_deblur.png`
}

/** Returns the full URL for a job's blurry input image. */
export function getBlurredImageUrl(jobId: string): string {
  return `${BASE}/outputs/jobs/${jobId}/input_blur.png`
}

/** Returns the download URL for a completed job. */
export function getDownloadUrl(jobId: string): string {
  return `${BASE}/api/jobs/${jobId}/download`
}

// ── Benchmarks ──────────────────────────────────────────────────────────────

export function getBenchmarkSummary(): Promise<BenchmarkSummaryResponse> {
  return request<BenchmarkSummaryResponse>('/api/benchmarks')
}

export function getScalabilityData(): Promise<ScalabilityResponse> {
  return request<ScalabilityResponse>('/api/benchmarks/scalability')
}

export function getPerImageData(): Promise<PerImageResponse> {
  return request<PerImageResponse>('/api/benchmarks/per-image')
}

/** Returns the URL for a benchmark plot PNG. */
export function getBenchmarkPlotUrl(plotName: string): string {
  return `${BASE}/api/benchmarks/plots/${plotName}`
}
