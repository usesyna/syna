import { useMemo } from 'react'
import { encode } from 'uqr'
import { cn } from '@/lib/cn'
import { useTheme } from '@/lib/theme'

/** Modules of empty space around the code that scanners need. */
const QUIET_ZONE = 4

/**
 * A QR code drawn here, in the browser: the value never leaves the page. It is always dark
 * on light, in both themes, because that is what every scanner reads best.
 */
export function QrCode({
  value,
  label,
  className,
}: {
  value: string
  label: string
  className?: string
}) {
  const { resolvedTheme } = useTheme()
  const { size, path } = useMemo(() => {
    const { data, size } = encode(value, { ecc: 'M', border: 0 })
    let path = ''
    data.forEach((row, y) =>
      row.forEach((dark, x) => {
        if (dark) path += `M${x} ${y}h1v1h-1z`
      }),
    )
    return { size, path }
  }, [value])
  const extent = size + QUIET_ZONE * 2
  return (
    <svg
      role="img"
      aria-label={label}
      viewBox={`${-QUIET_ZONE} ${-QUIET_ZONE} ${extent} ${extent}`}
      shapeRendering="crispEdges"
      className={cn(
        'size-44 rounded-md border border-border-strong',
        resolvedTheme === 'dark' ? 'bg-fg text-fg-inverse' : 'bg-raised text-fg',
        className,
      )}
    >
      <path d={path} fill="currentColor" />
    </svg>
  )
}
