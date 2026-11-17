import { cn } from '@/lib/cn'
import { useCustomEmoji } from './custom'

/**
 * An icon given as text by the API: an emoji, or the `:name:` of a custom one,
 * which is drawn as the picture of the workspace's emoji of that name.
 */
export function Glyph({ value, className }: { value: string; className?: string }) {
  const custom = useCustomEmoji().byValue.get(value)
  if (custom) {
    return (
      <img
        src={custom.url}
        alt=""
        aria-hidden
        className={cn('inline-block size-[1.15em] object-contain align-[-0.2em]', className)}
      />
    )
  }
  return (
    <span aria-hidden className={cn('leading-none', className)}>
      {value}
    </span>
  )
}
