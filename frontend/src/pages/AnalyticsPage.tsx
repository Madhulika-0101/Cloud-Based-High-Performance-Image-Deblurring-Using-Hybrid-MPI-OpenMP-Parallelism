import { useState, useEffect } from 'react'
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer,
  LineChart, Line, Legend, ScatterChart, Scatter,
} from 'recharts'
import { getBenchmarkSummary, getScalabilityData, getPerImageData, getBenchmarkPlotUrl } from '../services/api'
import type { BenchmarkSummaryResponse, ScalabilityResponse, PerImageResponse } from '../types/api'
import { Card } from '../components/Card'
import { Badge } from '../components/Badge'
import { modeChartColor, configLabel, formatMs } from '../utils/format'
import { ApiError } from '../services/api'

const PLOT_FILES = [
  { name: 'execution_time_vs_config.png', label: 'Execution Time vs Configuration' },
  { name: 'speedup_vs_workers.png', label: 'Speedup vs Workers' },
  { name: 'parallel_efficiency_vs_workers.png', label: 'Parallel Efficiency vs Workers' },
  { name: 'mode_comparison_breakdown.png', label: 'Mode Comparison Breakdown' },
  { name: 'throughput_vs_config.png', label: 'Throughput vs Configuration' },
]

export function AnalyticsPage() {
  const [bench, setBench] = useState<BenchmarkSummaryResponse | null>(null)
  const [scalability, setScalability] = useState<ScalabilityResponse | null>(null)
  const [perImage, setPerImage] = useState<PerImageResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [activeTab, setActiveTab] = useState<'charts' | 'plots' | 'per-image'>('charts')

  useEffect(() => {
    Promise.all([
      getBenchmarkSummary(),
      getScalabilityData(),
      getPerImageData(),
    ])
      .then(([b, s, p]) => { setBench(b); setScalability(s); setPerImage(p) })
      .catch((e) => setError(e instanceof ApiError ? e.detail : 'Failed to load analytics data.'))
      .finally(() => setLoading(false))
  }, [])

  if (loading) {
    return <div className="p-6 text-hpc-textMuted">Loading analytics data…</div>
  }
  if (error) {
    return <div className="p-6 text-hpc-danger">Error: {error}</div>
  }
  if (!bench) return null

  // ── Chart data prep ────────────────────────────────────────────────────────
  const wallTimeData = bench.configurations.map((c) => ({
    name: configLabel(c.mode, c.processes, c.threads) + (c.device === 'cuda' ? ' (GPU)' : ''),
    wall_s: c.wall_clock_time_s,
    compute_s: c.max_rank_time_s,
    fill: modeChartColor(c.device === 'cuda' ? 'cuda' : c.mode),
  }))

  const speedupData = bench.configurations.map((c) => ({
    name: configLabel(c.mode, c.processes, c.threads) + (c.device === 'cuda' ? ' (GPU)' : ''),
    wall_speedup: c.speedup,
    workers: c.total_workers,
    fill: modeChartColor(c.device === 'cuda' ? 'cuda' : c.mode),
  }))

  const efficiencyData = bench.configurations.map((c) => ({
    name: configLabel(c.mode, c.processes, c.threads) + (c.device === 'cuda' ? ' (GPU)' : ''),
    efficiency: c.parallel_efficiency_percent,
    fill: modeChartColor(c.device === 'cuda' ? 'cuda' : c.mode),
  }))

  const timingBreakdownData = bench.configurations.map((c) => ({
    name: configLabel(c.mode, c.processes, c.threads) + (c.device === 'cuda' ? ' (GPU)' : ''),
    pre: c.mean_pre_ms,
    inf: c.mean_inf_ms,
    post: c.mean_post_ms,
    metric: c.mean_metric_ms,
  }))

  // Scalability line data
  const scalabilityLineData = scalability?.records.map((r) => ({
    label: r.label,
    mode: r.mode,
    workers: Number(r.num_procs) * Number(r.num_threads),
    speedup: Number(r.speedup),
    efficiency: Number(r.parallel_efficiency),
    wall_s: Number(r.mean_wall_s),
  })) ?? []

  return (
    <div className="p-6 space-y-6">
      <div className="flex items-start justify-between">
        <div>
          <h1 className="text-hpc-text text-xl font-bold">HPC Analytics</h1>
          <p className="text-hpc-textMuted text-sm mt-1">
            Historical benchmark results — 9 configurations, 4 synthetic 1280×720 images.
          </p>
        </div>
        <div className="text-right">
          <div className="text-hpc-textMuted text-xs">{bench.dataset_name}</div>
          <div className="text-hpc-textMuted text-xs">{bench.timestamp.slice(0, 19)} UTC</div>
        </div>
      </div>

      {/* Disclaimer */}
      <div className="bg-hpc-warning/10 border border-hpc-warning/30 rounded-lg p-3">
        <p className="text-hpc-warning text-xs">
          <strong>Timing scope note:</strong> Wall speedup includes model loading and startup.
          Compute speedup measures rank-only compute time — these scopes must not be compared.
          PSNR/SSIM values are from synthetic benchmark images and do not reflect natural image restoration quality.
        </p>
      </div>

      {/* Tabs */}
      <div className="flex gap-2 border-b border-hpc-border">
        {(['charts', 'plots', 'per-image'] as const).map((t) => (
          <button
            key={t}
            type="button"
            onClick={() => setActiveTab(t)}
            className={[
              'px-4 py-2 text-sm font-medium border-b-2 transition-colors',
              activeTab === t
                ? 'border-hpc-accent text-hpc-accent'
                : 'border-transparent text-hpc-textMuted hover:text-hpc-text',
            ].join(' ')}
          >
            {t === 'charts' ? 'Recharts' : t === 'plots' ? 'Benchmark Plots' : 'Per-Image Metrics'}
          </button>
        ))}
      </div>

      {/* ── Recharts tab ── */}
      {activeTab === 'charts' && (
        <div className="space-y-6">
          {/* Wall time comparison */}
          <Card title="End-to-End Wall Clock Time (s) — All Configurations">
            <div className="text-hpc-textMuted text-xs mb-3">
              Includes model loading and startup overhead. CUDA row uses sequential mode on GPU.
            </div>
            <ResponsiveContainer width="100%" height={260}>
              <BarChart data={wallTimeData} layout="vertical" margin={{ left: 120, right: 20 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#374151" />
                <XAxis type="number" tick={{ fill: '#9ca3af', fontSize: 11 }} />
                <YAxis type="category" dataKey="name" tick={{ fill: '#9ca3af', fontSize: 10 }} width={120} />
                <Tooltip
                  contentStyle={{ backgroundColor: '#111827', border: '1px solid #374151', fontSize: 12 }}
                  formatter={(v: unknown) => [`${(v as number).toFixed(2)} s`]}
                />
                <Bar dataKey="wall_s" name="Wall time (s)" fill="#3b82f6" radius={[0, 3, 3, 0]}>
                  {wallTimeData.map((entry, idx) => (
                    <rect key={idx} fill={entry.fill} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </Card>

          {/* Speedup */}
          <Card title="Wall Speedup vs Sequential Baseline">
            <div className="text-hpc-textMuted text-xs mb-3">
              Wall speedup = sequential_wall_time / config_wall_time. Includes startup.
            </div>
            <ResponsiveContainer width="100%" height={260}>
              <BarChart data={speedupData} layout="vertical" margin={{ left: 120, right: 20 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#374151" />
                <XAxis type="number" tick={{ fill: '#9ca3af', fontSize: 11 }} />
                <YAxis type="category" dataKey="name" tick={{ fill: '#9ca3af', fontSize: 10 }} width={120} />
                <Tooltip
                  contentStyle={{ backgroundColor: '#111827', border: '1px solid #374151', fontSize: 12 }}
                  formatter={(v: unknown) => [`${(v as number).toFixed(3)}×`]}
                />
                <Bar dataKey="wall_speedup" name="Wall Speedup" fill="#8b5cf6" radius={[0, 3, 3, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </Card>

          {/* Parallel efficiency */}
          <Card title="Parallel Efficiency (%) — Wall-Clock Scope">
            <div className="text-hpc-textMuted text-xs mb-3">
              Efficiency = (speedup / total_workers) × 100. High startup cost suppresses efficiency.
            </div>
            <ResponsiveContainer width="100%" height={260}>
              <BarChart data={efficiencyData} layout="vertical" margin={{ left: 120, right: 20 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#374151" />
                <XAxis type="number" tick={{ fill: '#9ca3af', fontSize: 11 }} />
                <YAxis type="category" dataKey="name" tick={{ fill: '#9ca3af', fontSize: 10 }} width={120} />
                <Tooltip
                  contentStyle={{ backgroundColor: '#111827', border: '1px solid #374151', fontSize: 12 }}
                  formatter={(v: unknown) => [`${(v as number).toFixed(1)}%`]}
                />
                <Bar dataKey="efficiency" name="Parallel Efficiency %" fill="#10b981" radius={[0, 3, 3, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </Card>

          {/* Timing breakdown stacked */}
          <Card title="Mean Timing Breakdown per Image (ms)">
            <div className="text-hpc-textMuted text-xs mb-3">
              Preprocessing, inference, postprocessing, and metric evaluation time per image across configurations.
            </div>
            <ResponsiveContainer width="100%" height={320}>
              <BarChart data={timingBreakdownData} layout="vertical" margin={{ left: 120, right: 20 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#374151" />
                <XAxis type="number" tick={{ fill: '#9ca3af', fontSize: 11 }} />
                <YAxis type="category" dataKey="name" tick={{ fill: '#9ca3af', fontSize: 10 }} width={120} />
                <Tooltip
                  contentStyle={{ backgroundColor: '#111827', border: '1px solid #374151', fontSize: 12 }}
                  formatter={(v: unknown) => [formatMs(v as number)]}
                />
                <Legend wrapperStyle={{ color: '#9ca3af', fontSize: 11 }} />
                <Bar dataKey="pre" name="Preprocessing" stackId="a" fill="#3b82f6" />
                <Bar dataKey="inf" name="Inference" stackId="a" fill="#8b5cf6" />
                <Bar dataKey="post" name="Postprocessing" stackId="a" fill="#06b6d4" />
                <Bar dataKey="metric" name="Metrics" stackId="a" fill="#10b981" radius={[0, 3, 3, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </Card>

          {/* Scalability line chart */}
          {scalabilityLineData.length > 0 && (
            <Card title="Scalability — Speedup vs Worker Count (Scalability Experiment)">
              <div className="text-hpc-textMuted text-xs mb-3">
                From scalability_results.csv — different timing conditions than the benchmark matrix above.
              </div>
              <ResponsiveContainer width="100%" height={260}>
                <LineChart data={scalabilityLineData} margin={{ left: 10, right: 20 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#374151" />
                  <XAxis dataKey="workers" type="number" tick={{ fill: '#9ca3af', fontSize: 11 }} label={{ value: 'Workers', position: 'insideBottom', offset: -5, fill: '#9ca3af' }} />
                  <YAxis tick={{ fill: '#9ca3af', fontSize: 11 }} />
                  <Tooltip
                    contentStyle={{ backgroundColor: '#111827', border: '1px solid #374151', fontSize: 12 }}
                    formatter={(v: unknown) => [`${(v as number).toFixed(3)}×`]}
                  />
                  <Line type="monotone" dataKey="speedup" name="Speedup" stroke="#3b82f6" strokeWidth={2} dot={{ r: 4 }} />
                </LineChart>
              </ResponsiveContainer>
            </Card>
          )}

          {/* Summary table */}
          <Card title="Full Benchmark Matrix">
            <div className="overflow-x-auto">
              <table className="w-full text-xs border-collapse">
                <thead>
                  <tr className="border-b border-hpc-border">
                    {['Config', 'Device', 'P', 'T', 'Workers', 'Wall(s)', 'Speedup', 'Efficiency', 'PSNR', 'SSIM'].map((h) => (
                      <th key={h} className="text-left text-hpc-textMuted font-medium py-2 pr-3">{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {bench.configurations.map((c) => (
                    <tr key={`${c.mode}-${c.processes}-${c.threads}-${c.device}`} className="border-b border-hpc-border/40 hover:bg-hpc-panel/40">
                      <td className="py-1.5 pr-3 text-hpc-text font-medium capitalize">{c.mode}</td>
                      <td className="py-1.5 pr-3 text-hpc-textMuted uppercase">{c.device}</td>
                      <td className="py-1.5 pr-3 text-hpc-text font-mono">{c.processes}</td>
                      <td className="py-1.5 pr-3 text-hpc-text font-mono">{c.threads}</td>
                      <td className="py-1.5 pr-3 text-hpc-text font-mono">{c.total_workers}</td>
                      <td className="py-1.5 pr-3 text-hpc-text font-mono">{c.wall_clock_time_s.toFixed(2)}</td>
                      <td className="py-1.5 pr-3 font-mono text-hpc-accent">{c.speedup.toFixed(3)}×</td>
                      <td className="py-1.5 pr-3 font-mono text-hpc-text">{c.parallel_efficiency_percent.toFixed(1)}%</td>
                      <td className="py-1.5 pr-3 text-hpc-textMuted font-mono" title="Synthetic-image PSNR — not meaningful for natural images">{c.mean_psnr_db.toFixed(2)}</td>
                      <td className="py-1.5 text-hpc-textMuted font-mono" title="Synthetic-image SSIM — not meaningful for natural images">{c.mean_ssim.toFixed(4)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="text-hpc-textMuted text-xs mt-2 italic">
                PSNR/SSIM values are from synthetic benchmark pairs and do not reflect natural image restoration quality.
              </p>
            </div>
          </Card>
        </div>
      )}

      {/* ── Benchmark Plots tab ── */}
      {activeTab === 'plots' && (
        <div className="space-y-4">
          <Badge label="Matplotlib plots generated from actual benchmark data" variant="muted" />
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {PLOT_FILES.map((p) => (
              <Card key={p.name} title={p.label}>
                <img
                  src={getBenchmarkPlotUrl(p.name)}
                  alt={p.label}
                  className="w-full rounded"
                  onError={(e) => { (e.target as HTMLImageElement).style.display = 'none' }}
                />
              </Card>
            ))}
          </div>
        </div>
      )}

      {/* ── Per-Image tab ── */}
      {activeTab === 'per-image' && perImage && (
        <div className="space-y-4">
          <Badge label={`${perImage.total} per-image records across all configurations`} variant="muted" />
          <div className="overflow-x-auto">
            <table className="w-full text-xs border-collapse">
              <thead>
                <tr className="border-b border-hpc-border">
                  {['Mode', 'P', 'T', 'Image ID', 'PSNR', 'SSIM', 'Pre(ms)', 'Inf(ms)', 'Post(ms)', 'Total(ms)'].map((h) => (
                    <th key={h} className="text-left text-hpc-textMuted font-medium py-2 pr-3 whitespace-nowrap">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {perImage.records.map((r, idx) => (
                  <tr key={idx} className="border-b border-hpc-border/30 hover:bg-hpc-panel/40">
                    <td className="py-1.5 pr-3 text-hpc-text capitalize">{r.mode}</td>
                    <td className="py-1.5 pr-3 text-hpc-text font-mono">{r.processes}</td>
                    <td className="py-1.5 pr-3 text-hpc-text font-mono">{r.threads}</td>
                    <td className="py-1.5 pr-3 text-hpc-textMuted font-mono">{r.image_id}</td>
                    <td className="py-1.5 pr-3 text-hpc-textMuted font-mono" title="Synthetic-image PSNR">{Number(r.psnr).toFixed(2)}</td>
                    <td className="py-1.5 pr-3 text-hpc-textMuted font-mono" title="Synthetic-image SSIM">{Number(r.ssim).toFixed(4)}</td>
                    <td className="py-1.5 pr-3 text-hpc-text font-mono">{Number(r.pre_ms).toFixed(1)}</td>
                    <td className="py-1.5 pr-3 text-hpc-text font-mono">{Number(r.inf_ms).toFixed(0)}</td>
                    <td className="py-1.5 pr-3 text-hpc-text font-mono">{Number(r.post_ms).toFixed(1)}</td>
                    <td className="py-1.5 text-hpc-accent font-mono font-bold">{Number(r.total_ms).toFixed(0)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="text-hpc-textMuted text-xs mt-2 italic">
              PSNR/SSIM are from synthetic benchmark image pairs — not representative of natural image restoration quality.
            </p>
          </div>
          {/* Scatter: inference time per image per mode */}
          <Card title="Inference Time per Image — All Modes">
            <ResponsiveContainer width="100%" height={260}>
              <ScatterChart margin={{ left: 10, right: 20 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#374151" />
                <XAxis dataKey="idx" type="number" name="Record" tick={{ fill: '#9ca3af', fontSize: 11 }} />
                <YAxis dataKey="inf_ms" type="number" name="Inference ms" tick={{ fill: '#9ca3af', fontSize: 11 }} />
                <Tooltip
                  contentStyle={{ backgroundColor: '#111827', border: '1px solid #374151', fontSize: 12 }}
                  formatter={(v: unknown, name: unknown) => [name === 'inf_ms' ? formatMs(v as number) : String(v), String(name)]}
                />
                <Scatter
                  name="Inference"
                  data={perImage.records.map((r, i) => ({ idx: i, inf_ms: Number(r.inf_ms), mode: r.mode }))}
                  fill="#3b82f6"
                />
              </ScatterChart>
            </ResponsiveContainer>
          </Card>
        </div>
      )}
    </div>
  )
}
