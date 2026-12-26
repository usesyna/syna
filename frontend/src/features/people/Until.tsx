import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Input } from '@/components/ui/Input'
import { cn } from '@/lib/cn'
import { isLastDay, isNear, today, useUntilWords } from './ends'

const touch = 'max-[760px]:h-11'

/** The last day of an access, beside what it gives: chosen on the spot, gone with one press. */
export function Until({
  value,
  of,
  zone,
  onChange,
  disabled,
}: {
  /** A date as the server keeps it, `2027-03-31`. */
  value: string | null
  /** What ends, for screen readers. */
  of: string
  /** The time zone of the workspace: its days are the ones that count. */
  zone: string
  onChange: (value: string | null) => void
  disabled?: boolean
}) {
  const { t } = useTranslation('settings')
  const until = useUntilWords()
  const [text, setText] = useState<string | null>(null)
  const wrong = Boolean(text) && !isLastDay(text!, zone)

  if (text === null)
    return (
      <Button
        size="sm"
        variant="ghost"
        disabled={disabled}
        className={cn(
          touch,
          value ? (isNear(value, zone) ? 'text-warning-text' : 'text-fg') : 'text-fg-muted',
        )}
        aria-label={
          value
            ? t('wsPeople.ends.change', { of, until: until(value) })
            : t('wsPeople.ends.addTo', { of })
        }
        onClick={() => setText(value ?? '')}
      >
        <span className="first-letter:uppercase">
          {value ? until(value) : t('wsPeople.ends.add')}
        </span>
      </Button>
    )

  function done() {
    if (wrong) return
    if (text && text !== value) onChange(text)
    setText(null)
  }
  return (
    <span className="grid gap-1">
      <span className="flex items-center gap-1">
        <Input
          type="date"
          autoFocus
          aria-label={t('wsPeople.ends.field', { of })}
          aria-invalid={wrong || undefined}
          min={today(zone)}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onBlur={done}
          onKeyDown={(event) => {
            if (event.key !== 'Enter' && event.key !== 'Escape') return
            event.preventDefault()
            if (event.key === 'Enter') done()
            else setText(null)
          }}
          className="w-auto max-[760px]:h-11"
        />
        {value ? (
          <Button
            size="sm"
            variant="ghost"
            className={touch}
            // Before the field loses the focus and saves what it holds.
            onPointerDown={(event) => event.preventDefault()}
            onClick={() => {
              setText(null)
              onChange(null)
            }}
          >
            {t('wsPeople.ends.clear')}
          </Button>
        ) : null}
      </span>
      {wrong ? (
        <span role="alert" className="text-sm text-danger-text">
          {t('wsPeople.ends.wrong')}
        </span>
      ) : null}
    </span>
  )
}
