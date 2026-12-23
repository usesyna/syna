import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { useDatabaseContext } from '../context'

const MAX_PROPERTIES = 10

/** Who reads the rows: everyone who reads the database, or the people named in each row. */
export function RowAccessDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation('databases')
  const { database, actions } = useDatabaseContext()
  const people = database.properties.filter((prop) => prop.type === 'person')
  const [limited, setLimited] = useState(database.restricted_by !== null)
  const [chosen, setChosen] = useState<string[]>(database.restricted_by ?? [])
  const [saving, setSaving] = useState(false)
  const next = limited ? chosen : null
  const unchanged = JSON.stringify(next) === JSON.stringify(database.restricted_by)
  const valid = !limited || (chosen.length > 0 && chosen.length <= MAX_PROPERTIES)
  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="w-120">
        <DialogHeader title={t('rowAccess.title')} />
        <DialogBody>
          <fieldset className="grid gap-2">
            <legend className="sr-only">{t('rowAccess.title')}</legend>
            {([false, true] as const).map((option) => (
              <label
                key={String(option)}
                className="flex cursor-pointer items-start gap-2.5 rounded-md border border-border p-3 text-sm has-checked:border-secondary has-checked:bg-secondary-soft has-focus-visible:outline-2 has-focus-visible:outline-focus"
              >
                <input
                  type="radio"
                  name="row-access"
                  className="mt-0.5 accent-secondary"
                  checked={limited === option}
                  disabled={option && people.length === 0}
                  onChange={() => {
                    setLimited(option)
                    if (option && chosen.length === 0 && people.length === 1) {
                      setChosen([people[0]!.id])
                    }
                  }}
                />
                <span className="grid gap-0.5">
                  <span className="font-semibold">
                    {t(option ? 'rowAccess.limited' : 'rowAccess.everyone')}
                  </span>
                  <span className="text-fg-muted">
                    {t(option ? 'rowAccess.limitedHelp' : 'rowAccess.everyoneHelp')}
                  </span>
                </span>
              </label>
            ))}
          </fieldset>
          {people.length === 0 ? (
            <p className="text-sm text-fg-muted">{t('rowAccess.noPeople')}</p>
          ) : null}
          {limited ? (
            <div role="group" aria-label={t('rowAccess.properties')} className="grid gap-2">
              <p className="text-xs font-semibold text-fg-subtle">{t('rowAccess.properties')}</p>
              {people.map((prop) => (
                <Checkbox
                  key={prop.id}
                  label={prop.name}
                  checked={chosen.includes(prop.id)}
                  onCheckedChange={(checked) =>
                    setChosen(
                      checked ? [...chosen, prop.id] : chosen.filter((id) => id !== prop.id),
                    )
                  }
                />
              ))}
            </div>
          ) : null}
          <DialogDescription>{t('rowAccess.note')}</DialogDescription>
        </DialogBody>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            {t('rowAccess.cancel')}
          </Button>
          <Button
            variant="primary"
            disabled={!valid || unchanged || saving}
            onClick={() => {
              setSaving(true)
              void actions.update({ restricted_by: next }).finally(onClose)
            }}
          >
            {t('rowAccess.save')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
