import { cn } from '@/lib/cn'

interface MarkProps {
  size?: number
  className?: string
}

/**
 * The Syna mark: three memories pressed against one live node, like the atoms of a
 * space-filling model. The gaps are one pixel wide at the default size.
 */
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
        d="M9.35 8.02A4.64 4.64 0 1 0 8.9 15.96A6.11 6.11 0 0 1 9.35 8.02Z"
        fill="currentColor"
      />
      <path
        d="M17.99 7.85A3.51 3.51 0 1 0 13.12 6.18A6.11 6.11 0 0 1 17.99 7.85Z"
        fill="currentColor"
      />
      <path
        className="pine"
        d="M12.98 18.31A3.96 3.96 0 1 0 18.7 15.82A6.11 6.11 0 0 1 12.98 18.31Z"
      />
      <circle className="fill-accent" cx="13.75" cy="12.25" r="4.75" />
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
      {/* The tile is dark in both themes; the soft tone of the dark one would vanish on it. */}
      <Mark className="[&_.pine]:fill-secondary-soft in-data-[theme=dark]:[&_.pine]:fill-secondary-text" />
    </span>
  )
}
