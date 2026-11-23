import { NavLink } from '../components/NavLink'
import {
  LayoutDashboard,
  ImagePlay,
  BarChart3,
  History,
} from 'lucide-react'

interface SidebarProps {
  currentPage: string
  onNavigate: (page: string) => void
}

export function Sidebar({ currentPage, onNavigate }: SidebarProps) {
  const links = [
    { id: 'dashboard', label: 'Dashboard', Icon: LayoutDashboard },
    { id: 'deblur', label: 'Deblur Image', Icon: ImagePlay },
    { id: 'analytics', label: 'HPC Analytics', Icon: BarChart3 },
    { id: 'history', label: 'Job History', Icon: History },
  ]

  return (
    <aside className="flex flex-col w-56 min-h-screen bg-hpc-card border-r border-hpc-border flex-shrink-0">
      {/* Logo area */}
      <div className="px-4 py-5 border-b border-hpc-border">
        <div className="flex items-center gap-2">
          <div className="w-7 h-7 bg-hpc-accent rounded flex items-center justify-center">
            <span className="text-white text-xs font-bold">HPC</span>
          </div>
          <div>
            <div className="text-hpc-text text-sm font-semibold leading-tight">Cloud HPC</div>
            <div className="text-hpc-textMuted text-xs leading-tight">Image Deblurring</div>
          </div>
        </div>
      </div>

      {/* Nav items */}
      <nav className="flex-1 py-4 px-2 space-y-1">
        {links.map(({ id, label, Icon }) => (
          <NavLink
            key={id}
            label={label}
            Icon={Icon}
            active={currentPage === id}
            onClick={() => onNavigate(id)}
          />
        ))}
      </nav>

      {/* Footer */}
      <div className="px-4 py-3 border-t border-hpc-border">
        <div className="text-hpc-textMuted text-xs">NAFNet · MPI · OpenMP</div>
        <div className="text-hpc-textMuted text-xs opacity-60">v1.0.0</div>
      </div>
    </aside>
  )
}
