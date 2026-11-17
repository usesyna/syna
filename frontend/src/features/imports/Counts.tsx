import { useTranslation } from 'react-i18next'
import { formatBytes, formatNumber } from '@/lib/format'

interface CountsProps {
  pages: number
  databases: number
  attachments: number
  attachmentBytes: number
  /** "Pages" in the review, "Pages created" in the report. */
  variant: 'review' | 'report'
}

/** The three numbers of an archive or of what an import made of it. */
export function Counts({ pages, databases, attachments, attachmentBytes, variant }: CountsProps) {
  const { t, i18n } = useTranslation('imports')
  const items = [
    { key: 'pages', value: pages, note: null },
    { key: 'databases', value: databases, note: null },
    {
      key: 'attachments',
      value: attachments,
      note: attachments ? formatBytes(attachmentBytes, i18n.language) : null,
    },
  ] as const
  return (
    <dl className="grid grid-cols-3 gap-x-4 border-y border-border py-4">
      {items.map((item) => (
        <div key={item.key} className="grid gap-0.5">
          <dt className="text-xs font-semibold text-fg-subtle">
            {t(`counts.${variant}.${item.key}`)}
          </dt>
          <dd className="font-display text-3xl leading-tight font-bold tracking-display tabular-nums">
            {formatNumber(item.value, i18n.language)}
            {item.note ? (
              <span className="ml-1.5 font-text text-xs font-medium text-fg-subtle">
                {item.note}
              </span>
            ) : null}
          </dd>
        </div>
      ))}
    </dl>
  )
}
