import type { LucideIcon } from 'lucide-react'

interface NavLinkProps {
  label: string
  Icon: LucideIcon
  active: boolean
  onClick: () => void
}

export function NavLink({ label, Icon, active, onClick }: NavLinkProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={[
        'w-full flex items-center gap-3 px-3 py-2 rounded text-sm transition-colors text-left',
        active
          ? 'bg-hpc-accent/20 text-hpc-accent font-medium'
          : 'text-hpc-textMuted hover:text-hpc-text hover:bg-hpc-panel',
      ].join(' ')}
    >
      <Icon size={16} />
      {label}
    </button>
  )
}
