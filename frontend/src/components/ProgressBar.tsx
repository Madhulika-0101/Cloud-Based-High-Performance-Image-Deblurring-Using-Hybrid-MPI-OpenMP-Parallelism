interface ProgressBarProps {
  value: number      // 0–100
  color?: string     // tailwind bg class
  label?: string
}

export function ProgressBar({ value, color = 'bg-hpc-accent', label }: ProgressBarProps) {
  const pct = Math.max(0, Math.min(100, value))
  return (
    <div className="space-y-1">
      {label && (
        <div className="flex justify-between text-xs text-hpc-textMuted">
          <span>{label}</span>
          <span>{pct.toFixed(1)}%</span>
        </div>
      )}
      <div className="h-2 bg-hpc-panel rounded-full overflow-hidden border border-hpc-border">
        <div
          className={`h-full ${color} rounded-full transition-all duration-500`}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  )
}
