interface StatusDotProps {
  connected: boolean | null
  engineReady?: boolean
}

export function StatusDot({ connected, engineReady }: StatusDotProps) {
  if (connected === null) {
    return (
      <span className="inline-flex items-center gap-1.5 text-hpc-textMuted text-xs">
        <span className="w-2 h-2 rounded-full bg-hpc-textMuted animate-pulse" />
        Connecting…
      </span>
    )
  }
  if (!connected) {
    return (
      <span className="inline-flex items-center gap-1.5 text-hpc-danger text-xs">
        <span className="w-2 h-2 rounded-full bg-hpc-danger" />
        Backend offline
      </span>
    )
  }
  if (engineReady === false) {
    return (
      <span className="inline-flex items-center gap-1.5 text-hpc-warning text-xs">
        <span className="w-2 h-2 rounded-full bg-hpc-warning animate-pulse" />
        Engine busy
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-1.5 text-hpc-success text-xs">
      <span className="w-2 h-2 rounded-full bg-hpc-success" />
      Backend connected
    </span>
  )
}
