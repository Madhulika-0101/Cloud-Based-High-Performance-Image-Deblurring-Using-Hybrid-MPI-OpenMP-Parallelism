import { useState } from 'react'
import { Sidebar } from './layouts/Sidebar'
import { DashboardPage } from './pages/DashboardPage'
import { DeblurPage } from './pages/DeblurPage'
import { AnalyticsPage } from './pages/AnalyticsPage'
import { HistoryPage } from './pages/HistoryPage'
import { useHealth } from './hooks/useApi'
import { StatusDot } from './components/StatusDot'

type Page = 'dashboard' | 'deblur' | 'analytics' | 'history'

function App() {
  const [page, setPage] = useState<Page>('dashboard')
  const { health, connected } = useHealth(10_000)

  const renderPage = () => {
    switch (page) {
      case 'dashboard': return <DashboardPage />
      case 'deblur': return <DeblurPage />
      case 'analytics': return <AnalyticsPage />
      case 'history': return <HistoryPage />
    }
  }

  return (
    <div className="flex min-h-screen bg-hpc-dark text-hpc-text">
      <Sidebar currentPage={page} onNavigate={(p) => setPage(p as Page)} />
      <div className="flex-1 flex flex-col min-w-0">
        {/* Top bar */}
        <header className="h-11 border-b border-hpc-border bg-hpc-card flex items-center justify-between px-6 flex-shrink-0">
          <span className="text-hpc-textMuted text-xs font-mono">
            Cloud-Based HPC Image Deblurring · Phase 4
          </span>
          <StatusDot connected={connected} engineReady={health?.hpc_engine_ready} />
        </header>
        {/* Main scrollable content */}
        <main className="flex-1 overflow-y-auto">
          {renderPage()}
        </main>
      </div>
    </div>
  )
}

export default App
