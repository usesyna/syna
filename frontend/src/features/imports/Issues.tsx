import { ChevronRight } from 'lucide-react'
import { useId } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import type { ImportIssue } from './api'

// Past this many the list shows the first ones and says how many more there are.
const SHOWN = 100

interface IssuesProps {
  /** "7 items won't be imported". */
  title: string
  /** One sentence on what this kind of issue means. */
  explanation: string
  issues: ImportIssue[]
  tone: 'skip' | 'loss'
  /** The language of the reasons: the server writes them in English. */
  lang?: string
}

/** A row that opens what it summarises: the list language of the review and the report. */
export const disclosureRow = cn(
  '-mx-3 flex min-h-10 cursor-pointer list-none items-center gap-2 rounded-md px-3 py-2 text-sm font-semibold marker:hidden [&::-webkit-details-marker]:hidden',
  'transition-colors duration-(--duration-fast) ease-out hover:bg-subtle',
  'focus-visible:shadow-focus focus-visible:outline-none',
)

/** What the import leaves out or only partly keeps: a count first, the details when asked for. */
export function Issues({ title, explanation, issues, tone, lang = 'en' }: IssuesProps) {
  const { t } = useTranslation('imports')
  const id = useId()
  if (issues.length === 0) return null
  return (
    <details className="group border-b border-border">
      <summary className={disclosureRow}>
        <ChevronRight
          aria-hidden
          className="size-3.5 shrink-0 text-fg-subtle transition-transform duration-(--duration-fast) group-open:rotate-90 motion-reduce:transition-none"
        />
        <span
          aria-hidden
          className={cn(
            'size-2 shrink-0 rounded-full',
            tone === 'skip' ? 'bg-warning' : 'border-[1.5px] border-warning',
          )}
        />
        {title}
      </summary>
      <div className="pt-1 pb-3 pl-5.5">
        <p id={id} className="mb-2 text-sm text-fg-muted">
          {explanation}
        </p>
        <ul
          aria-describedby={id}
          className="max-h-72 divide-y divide-border overflow-y-auto rounded-lg bg-subtle px-3 text-sm"
        >
          {issues.slice(0, SHOWN).map((issue, index) => (
            <li key={`${issue.path}-${index}`} className="grid gap-0.5 py-1.5">
              <span className="font-mono text-xs break-all text-fg">{issue.path}</span>
              <span lang={lang} className="text-fg-muted">
                {issue.reason}
              </span>
            </li>
          ))}
        </ul>
        {issues.length > SHOWN ? (
          <p className="pt-2 text-xs text-fg-subtle">
            {t('issues.more', { count: issues.length - SHOWN })}
          </p>
        ) : null}
      </div>
    </details>
  )
}
