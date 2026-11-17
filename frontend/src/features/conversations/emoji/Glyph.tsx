import { cn } from '@/lib/cn'

/**
 * An icon given as text by the API: an emoji, or the `:name:` of a custom one.
 * Custom emoji are drawn by `CustomGlyph` once the picker knows the workspace's set.
 */
export function Glyph({ value, className }: { value: string; className?: string }) {
  return (
    <span aria-hidden className={cn('leading-none', className)}>
      {value}
    </span>
  )
}
