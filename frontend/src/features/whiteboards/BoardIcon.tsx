import { PageIcon } from '@/features/pages/PageIcon'

/** The chosen emoji, or the shared glyph for a whiteboard. */
export function BoardIcon({ icon, className }: { icon?: string | null; className?: string }) {
  return <PageIcon kind="whiteboard" icon={icon} className={className} />
}
