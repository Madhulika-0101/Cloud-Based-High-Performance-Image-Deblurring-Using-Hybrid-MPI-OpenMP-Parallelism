interface StatTileProps {
  label: string
  value: string | number
  sub?: string
  accent?: boolean
}

export function StatTile({ label, value, sub, accent }: StatTileProps) {
  return (
    <div className="bg-hpc-panel border border-hpc-border rounded-lg p-3">
      <div className="text-hpc-textMuted text-xs mb-1">{label}</div>
      <div className={`text-lg font-mono font-bold ${accent ? 'text-hpc-accent' : 'text-hpc-text'}`}>
        {value}
      </div>
      {sub && <div className="text-hpc-textMuted text-xs mt-0.5 truncate">{sub}</div>}
    </div>
  )
}
