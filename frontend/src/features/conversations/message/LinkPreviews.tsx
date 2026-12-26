import { ExternalLink, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Tooltip } from '@/components/ui/Tooltip'
import { cn } from '@/lib/cn'
import type { Message } from '../api'

type Preview = Message['link_previews'][number]

function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return url
  }
}

/** Only web addresses open from here: a preview never carries anything else. */
function safeHref(url: string): string | undefined {
  try {
    const parsed = new URL(url)
    return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? parsed.href : undefined
  } catch {
    return undefined
  }
}

/**
 * What the server read of the links of a message: site, title, description.
 * Text only: the instance never loads or proxies a remote picture. The author
 * can take a preview away.
 */
export function LinkPreviews({
  previews,
  onRemove,
  compact = false,
}: {
  previews: Preview[]
  /** Given only to the author of the message. */
  onRemove?: (url: string) => void
  compact?: boolean
}) {
  const { t } = useTranslation('conversations')
  if (!previews.length) return null
  return (
    <ul className={cn('mt-1.5 grid max-w-[34rem] gap-1.5', compact && 'max-w-full')}>
      {previews.map((preview) => {
        const href = safeHref(preview.url)
        const site = preview.site_name || hostOf(preview.url)
        const title = preview.title || hostOf(preview.url)
        return (
          <li
            key={preview.url}
            className="group/preview relative rounded-md border border-border border-l-2 border-l-secondary-text/50 bg-subtle py-2 pr-9 pl-3"
          >
            <p className="flex items-center gap-1 text-xs text-fg-subtle">
              <span className="truncate">{site}</span>
              <ExternalLink aria-hidden className="size-3 shrink-0 opacity-70" />
            </p>
            {href ? (
              <a
                href={href}
                target="_blank"
                rel="noopener noreferrer nofollow"
                className="mt-0.5 line-clamp-2 text-sm font-semibold text-secondary-text hover:underline focus-visible:shadow-focus focus-visible:outline-none"
              >
                {title}
              </a>
            ) : (
              <p className="mt-0.5 line-clamp-2 text-sm font-semibold text-fg">{title}</p>
            )}
            {preview.description ? (
              <p className="mt-0.5 line-clamp-2 text-sm text-fg-muted">{preview.description}</p>
            ) : null}
            {onRemove ? (
              <Tooltip content={t('previews.remove')}>
                <button
                  type="button"
                  aria-label={t('previews.removeLabel', { site })}
                  onClick={() => onRemove(preview.url)}
                  className="absolute top-1.5 right-1.5 grid size-6 cursor-pointer place-items-center rounded-sm text-fg-subtle opacity-0 transition-opacity duration-(--duration-fast) group-hover/preview:opacity-100 group-focus-within/preview:opacity-100 hover:bg-muted hover:text-fg focus-visible:opacity-100 focus-visible:shadow-focus pointer-coarse:opacity-100 focus-visible:outline-none"
                >
                  <X aria-hidden className="size-3.5" />
                </button>
              </Tooltip>
            ) : null}
          </li>
        )
      })}
    </ul>
  )
}
