interface CardProps {
  title?: string
  children: React.ReactNode
  className?: string
  titleRight?: React.ReactNode
}

export function Card({ title, children, className = '', titleRight }: CardProps) {
  return (
    <div className={`bg-hpc-card border border-hpc-border rounded-lg ${className}`}>
      {title !== undefined && (
        <div className="flex items-center justify-between px-4 py-3 border-b border-hpc-border">
          <span className="text-hpc-text text-sm font-semibold">{title}</span>
          {titleRight}
        </div>
      )}
      <div className="p-4">{children}</div>
    </div>
  )
}
