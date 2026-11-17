import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import type { Property } from '../model/types'
import { parseNumber } from '../model/values'

/** One value for many rows: text-like properties and checkboxes. */
export function InlineBulkField({
  prop,
  onApply,
}: {
  prop: Property
  onApply: (value: unknown) => void
}) {
  const { t, i18n } = useTranslation('databases')
  const [text, setText] = useState('')
  const [checked, setChecked] = useState(true)
  const [invalid, setInvalid] = useState(false)

  function submit() {
    if (prop.type === 'checkbox') return onApply(checked)
    if (prop.type === 'number') {
      if (!text.trim()) return onApply(null)
      const number = parseNumber(text, i18n.language)
      if (number === null) return setInvalid(true)
      return onApply(number)
    }
    onApply(text.trim() ? (prop.type === 'text' ? text : text.trim()) : null)
  }

  return (
    <form
      className="grid w-64 gap-2 p-2"
      onSubmit={(event) => {
        event.preventDefault()
        submit()
      }}
    >
      {prop.type === 'checkbox' ? (
        <Switch
          checked={checked}
          onCheckedChange={setChecked}
          label={prop.name}
          className="text-sm"
        />
      ) : (
        <input
          autoFocus
          aria-label={prop.name}
          aria-invalid={invalid || undefined}
          value={text}
          inputMode={prop.type === 'number' ? 'decimal' : undefined}
          placeholder={t('rows.bulkPlaceholder')}
          onChange={(event) => {
            setText(event.target.value)
            setInvalid(false)
          }}
          className="h-(--control-sm) rounded-sm border border-border-control bg-surface px-2 text-sm caret-accent outline-none focus-visible:border-focus aria-invalid:border-danger"
        />
      )}
      {invalid ? <p className="text-xs text-danger-text">{t('cell.notANumber')}</p> : null}
      <Button type="submit" size="sm" variant="primary">
        {t('rows.applyToAll')}
      </Button>
    </form>
  )
}
