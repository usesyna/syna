import { cn } from '@/lib/cn'

interface MarkProps {
  size?: number
  className?: string
}

/** The Syna mark: three memories joined at one live node. */
export function Mark({ size = 16, className }: MarkProps) {
  return (
    <svg
      aria-hidden
      width={size}
      height={size}
      viewBox="0 0 24 24"
      className={cn('shrink-0 [&_.pine]:fill-secondary-text', className)}
    >
      <path
        d="M5.5 6.5 12 12l7-5M12 12l-1.8 7.5"
        fill="none"
        stroke="currentColor"
        strokeWidth={1.8}
        strokeLinecap="round"
        opacity={0.55}
      />
      <circle cx="5" cy="6" r="2.6" fill="currentColor" />
      <circle cx="19.5" cy="6.5" r="2.6" fill="currentColor" />
      <circle className="pine" cx="10" cy="20" r="2.6" />
      <circle className="fill-accent" cx="12" cy="12" r="3.8" />
    </svg>
  )
}

/** The mark on an ink tile, used for the workspace and the brand. */
export function MarkTile({ className }: { className?: string }) {
  return (
    <span
      className={cn(
        'grid size-6 shrink-0 place-items-center rounded-sm bg-mark-tile text-on-mark-tile shadow-button',
        className,
      )}
    >
      <Mark className="[&_.pine]:fill-secondary-soft" />
    </span>
  )
}
