import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { ConfirmRetention } from './ConfirmRetention'
import { deletesMore, ruleOf } from './api'
import type { RetentionRule, RetentionTarget } from './api'
import { periodText } from './words'

const PERIODS = [30, 90, 180, 365, 730, 1095, 1825, 2555, 3650]
const FOREVER = 'forever'
const WORKSPACE = 'workspace'

/**
 * How long messages are kept, and which ones are kept anyway. A change that deletes more shows
 * what would go and is confirmed by typing; any other is saved as it is.
 */
export function RetentionForm({
  target,
  now,
  follows,
  workspace,
  saving,
  onSave,
}: {
  target: RetentionTarget
  /** The rule messages are under today. */
  now: RetentionRule
  /** A conversation without a rule of its own. */
  follows?: boolean
  /** The rule of the workspace, which a conversation may follow. */
  workspace?: RetentionRule
  saving: boolean
  /** Null: as the workspace. */
  onSave: (rule: RetentionRule | null, confirm?: string) => Promise<boolean>
}) {
  const { t } = useTranslation('retention')
  const helpId = useId()
  const start = follows ? WORKSPACE : now.days === null ? FOREVER : String(now.days)
  const [choice, setChoice] = useState(start)
  const [kept, setKept] = useState(() => ruleOf(now))
  const [asking, setAsking] = useState(false)
  const days = choice === FOREVER || choice === WORKSPACE ? null : Number(choice)
  const rule: RetentionRule | null = choice === WORKSPACE ? null : { ...kept, days }
  const next = rule ?? workspace ?? now
  const changed =
    choice !== start ||
    (days !== null &&
      (['keep_pinned', 'keep_saved', 'keep_used'] as const).some((key) => kept[key] !== now[key]))
  const more = deletesMore(next, now)
  const periods = [...new Set(now.days === null ? PERIODS : [...PERIODS, now.days])].sort(
    (a, b) => a - b,
  )
  return (
    <form
      className="grid max-w-110 gap-4"
      onSubmit={(event) => {
        event.preventDefault()
        if (more) setAsking(true)
        else void onSave(rule)
      }}
    >
      <FormField label={<span className="sr-only">{t('label')}</span>}>
        <Select
          aria-label={t('label')}
          aria-describedby={days === null ? undefined : helpId}
          value={choice}
          disabled={saving}
          onChange={(event) => setChoice(event.target.value)}
        >
          {workspace ? (
            <option value={WORKSPACE}>
              {t('here.workspace', { period: periodText(t, workspace.days).toLowerCase() })}
            </option>
          ) : null}
          <option value={FOREVER}>{t('period.forever')}</option>
          {periods.map((value) => (
            <option key={value} value={value}>
              {periodText(t, value)}
            </option>
          ))}
        </Select>
      </FormField>
      {days !== null ? (
        <>
          <p id={helpId} className="text-sm text-pretty text-fg-muted">
            {t(target.kind === 'workspace' ? 'form.help' : 'form.helpOne')}
          </p>
          <fieldset className="grid justify-items-start gap-2">
            <legend className="mb-1.5 text-sm font-semibold">{t('form.keep')}</legend>
            {(['pinned', 'saved', 'used'] as const).map((what) => (
              <Checkbox
                key={what}
                className="max-[760px]:min-h-9"
                label={t(`form.${what}`)}
                checked={kept[`keep_${what}`]}
                disabled={saving}
                onCheckedChange={(checked) =>
                  setKept({ ...kept, [`keep_${what}`]: checked === true })
                }
              />
            ))}
            {kept.keep_used ? null : (
              <p className="text-sm text-pretty text-fg-muted">{t('form.usedHelp')}</p>
            )}
          </fieldset>
        </>
      ) : null}
      <div>
        <Button type="submit" variant="primary" disabled={!changed} loading={saving && !asking}>
          {t(more ? 'form.review' : 'form.save')}
        </Button>
      </div>
      {asking ? (
        <ConfirmRetention
          target={target}
          rule={rule}
          days={next.days}
          saving={saving}
          onClose={() => setAsking(false)}
          onConfirm={async (typed) => {
            if (await onSave(rule, typed)) setAsking(false)
          }}
        />
      ) : null}
    </form>
  )
}
