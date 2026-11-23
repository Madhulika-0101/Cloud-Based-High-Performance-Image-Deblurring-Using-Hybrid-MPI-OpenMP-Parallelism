import type { JobStatus, JobStage, ExecutionMode } from '../types/api'

export function formatBytes(bytes: number, decimals = 1): string {
  if (bytes === 0) return '0 B'
  const k = 1024
  const sizes = ['B', 'KB', 'MB', 'GB', 'TB']
  const i = Math.floor(Math.log(bytes) / Math.log(k))
  return `${parseFloat((bytes / Math.pow(k, i)).toFixed(decimals))} ${sizes[i]}`
}

export function formatMs(ms: number): string {
  if (ms < 1000) return `${ms.toFixed(1)} ms`
  return `${(ms / 1000).toFixed(2)} s`
}

export function formatSeconds(s: number): string {
  if (s < 60) return `${s.toFixed(1)} s`
  const m = Math.floor(s / 60)
  const rem = s % 60
  return `${m}m ${rem.toFixed(0)}s`
}

export function modeLabel(mode: ExecutionMode | string): string {
  const labels: Record<string, string> = {
    sequential: 'Sequential',
    openmp: 'OpenMP',
    mpi: 'MPI',
    hybrid: 'Hybrid MPI-OpenMP',
  }
  return labels[mode] ?? mode
}

export function configLabel(mode: string, processes: number, threads: number): string {
  if (mode === 'sequential') return 'Sequential P1T1'
  if (mode === 'openmp') return `OpenMP P1T${threads}`
  if (mode === 'mpi') return `MPI P${processes}T1`
  if (mode === 'hybrid') return `Hybrid P${processes}T${threads}`
  return mode
}

export function statusColor(status: JobStatus): string {
  switch (status) {
    case 'completed': return 'text-hpc-success'
    case 'failed': return 'text-hpc-danger'
    case 'running': return 'text-hpc-accent'
    case 'queued': return 'text-hpc-warning'
    default: return 'text-hpc-textMuted'
  }
}

export function stageLabelDisplay(stage: JobStage): string {
  const map: Record<JobStage, string> = {
    queued: 'Queued',
    preprocessing: 'Preprocessing',
    model_inference: 'NAFNet Inference',
    postprocessing: 'Postprocessing',
    metrics_evaluation: 'Metrics Evaluation',
    completed: 'Completed',
    failed: 'Failed',
  }
  return map[stage] ?? stage
}

export function formatDate(iso: string): string {
  try {
    return new Date(iso).toLocaleString()
  } catch {
    return iso
  }
}

export function modeChartColor(mode: string): string {
  const colors: Record<string, string> = {
    sequential: '#6b7280',
    openmp: '#3b82f6',
    mpi: '#8b5cf6',
    hybrid: '#06b6d4',
    cuda: '#10b981',
  }
  return colors[mode] ?? '#9ca3af'
}

export function clamp(val: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, val))
}
