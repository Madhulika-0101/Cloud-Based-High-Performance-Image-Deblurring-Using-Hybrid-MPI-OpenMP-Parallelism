import { useState, useEffect, useCallback, useRef } from 'react'
import { getHealth, getSystemInfo, getJobStatus, listRecentJobs, ApiError } from '../services/api'
import type { HealthResponse, SystemInfoResponse, JobStatusResponse, JobStatus } from '../types/api'

// ── useHealth ────────────────────────────────────────────────────────────────

export function useHealth(pollMs = 10_000) {
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [connected, setConnected] = useState<boolean | null>(null)

  useEffect(() => {
    let alive = true
    const poll = async () => {
      try {
        const h = await getHealth()
        if (alive) { setHealth(h); setConnected(true) }
      } catch {
        if (alive) { setConnected(false) }
      }
    }
    void poll()
    const id = setInterval(() => void poll(), pollMs)
    return () => { alive = false; clearInterval(id) }
  }, [pollMs])

  return { health, connected }
}

// ── useSystemInfo ────────────────────────────────────────────────────────────

export function useSystemInfo(pollMs = 15_000) {
  const [sysInfo, setSysInfo] = useState<SystemInfoResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let alive = true
    const poll = async () => {
      try {
        const s = await getSystemInfo()
        if (alive) { setSysInfo(s); setLoading(false); setError(null) }
      } catch (e) {
        if (alive) { setError(e instanceof ApiError ? e.detail : 'Failed to fetch system info'); setLoading(false) }
      }
    }
    void poll()
    const id = setInterval(() => void poll(), pollMs)
    return () => { alive = false; clearInterval(id) }
  }, [pollMs])

  return { sysInfo, loading, error }
}

// ── useJobPoller ─────────────────────────────────────────────────────────────

type TerminalStatus = Extract<JobStatus, 'completed' | 'failed'>

export function useJobPoller(jobId: string | null, pollMs = 2000) {
  const [status, setStatus] = useState<JobStatusResponse | null>(null)
  const [done, setDone] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const stop = useCallback(() => {
    if (intervalRef.current) { clearInterval(intervalRef.current); intervalRef.current = null }
  }, [])

  useEffect(() => {
    if (!jobId) return

    let alive = true
    const poll = async () => {
      try {
        const s = await getJobStatus(jobId)
        if (!alive) return
        setStatus(s)
        const terminal: TerminalStatus[] = ['completed', 'failed']
        if (terminal.includes(s.status as TerminalStatus)) {
          stop()
          setDone(true)
          if (s.status === 'failed') setError(s.error ?? 'Job failed without a reason.')
        }
      } catch (e) {
        if (!alive) return
        setError(e instanceof ApiError ? e.detail : 'Failed to poll job status.')
        stop()
        setDone(true)
      }
    }

    void poll()
    intervalRef.current = setInterval(() => void poll(), pollMs)
    return () => {
      alive = false
      stop()
    }
  }, [jobId, pollMs, stop])

  return { status, done, error }
}

// ── useRecentJobs ────────────────────────────────────────────────────────────

export function useRecentJobs(limit = 20, refreshMs = 20_000) {
  const [jobs, setJobs] = useState<JobStatusResponse[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    try {
      const j = await listRecentJobs(limit)
      setJobs(j)
      setError(null)
    } catch (e) {
      setError(e instanceof ApiError ? e.detail : 'Failed to load job history.')
    } finally {
      setLoading(false)
    }
  }, [limit])

  useEffect(() => {
    let alive = true
    const fetchJobs = async () => {
      try {
        const j = await listRecentJobs(limit)
        if (alive) {
          setJobs(j)
          setError(null)
          setLoading(false)
        }
      } catch (e) {
        if (alive) {
          setError(e instanceof ApiError ? e.detail : 'Failed to load job history.')
          setLoading(false)
        }
      }
    }
    void fetchJobs()
    const id = setInterval(() => void fetchJobs(), refreshMs)
    return () => {
      alive = false
      clearInterval(id)
    }
  }, [limit, refreshMs])

  return { jobs, loading, error, refresh }
}
