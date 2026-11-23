interface BadgeProps {
  label: string
  variant?: 'default' | 'success' | 'danger' | 'warning' | 'accent' | 'muted'
}

const variants: Record<string, string> = {
  default: 'bg-hpc-panel text-hpc-text border-hpc-border',
  success: 'bg-hpc-success/15 text-hpc-success border-hpc-success/30',
  danger: 'bg-hpc-danger/15 text-hpc-danger border-hpc-danger/30',
  warning: 'bg-hpc-warning/15 text-hpc-warning border-hpc-warning/30',
  accent: 'bg-hpc-accent/15 text-hpc-accent border-hpc-accent/30',
  muted: 'bg-hpc-panel text-hpc-textMuted border-hpc-border',
}

export function Badge({ label, variant = 'default' }: BadgeProps) {
  return (
    <span
      className={`inline-block text-xs font-medium px-2 py-0.5 rounded border ${variants[variant]}`}
    >
      {label}
    </span>
  )
}
