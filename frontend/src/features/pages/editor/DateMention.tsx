/* A date in the text; whoever can edit the page changes it and asks for a reminder here. */
import { createReactInlineContentSpec } from '@blocknote/react'
import { BellRing, CalendarDays } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useMe } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import { Input } from '@/components/ui/Input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { useMembers } from '@/features/people/api'
import { useReferences } from './references'
import { dateLabel, fieldsOf, fromFields } from './typedDates'

interface DateProps {
  date: string
  remind: string
}

export const dateMention = createReactInlineContentSpec(
  {
    type: 'dateMention',
    propSchema: { date: { default: '' }, remind: { default: '' } },
    content: 'none',
  },
  {
    render: ({ inlineContent, updateInlineContent, editor }) => (
      <span className="syna-reference">
        {editor.isEditable ? (
          <EditableDate
            {...inlineContent.props}
            onChange={(props) => updateInlineContent({ type: 'dateMention', props } as never)}
          />
        ) : (
          <DateChip {...inlineContent.props} />
        )}
      </span>
    ),
  },
)

const chip =
  'inline-flex max-w-full items-center gap-1 rounded-sm bg-subtle px-1 align-baseline text-fg-muted'

export function DateChip({ date, remind = '' }: { date: string; remind?: string }) {
  const { i18n } = useTranslation()
  if (!date) return null
  const Icon = remind ? BellRing : CalendarDays
  return (
    <time dateTime={date} className={chip}>
      <Icon aria-hidden className="size-3.5 shrink-0" />
      {dateLabel(date, i18n.language)}
    </time>
  )
}

function EditableDate({
  date,
  remind,
  onChange,
}: DateProps & { onChange: (p: DateProps) => void }) {
  const { t, i18n } = useTranslation('pages')
  const [open, setOpen] = useState(false)
  const label = dateLabel(date, i18n.language)
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={t('date.change', { date: label })}
          className="cursor-pointer rounded-sm hover:brightness-95"
        >
          <DateChip date={date} remind={remind} />
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-72 p-3">
        <DateFields
          date={date}
          remind={remind}
          onSave={(props) => {
            setOpen(false)
            onChange(props)
          }}
        />
      </PopoverContent>
    </Popover>
  )
}

function DateFields({ date, remind, onSave }: DateProps & { onSave: (props: DateProps) => void }) {
  const { t } = useTranslation('pages')
  const me = useMe().data?.user.id ?? ''
  const workspace = useReferences()?.workspace
  const members = useMembers(workspace?.id ?? '', Boolean(workspace)).data
  const [{ day, time }, setFields] = useState(() => fieldsOf(date))
  const [on, setOn] = useState(Boolean(remind))
  const other = remind && remind !== me
  const value = fromFields(day, time)
  return (
    <form
      className="grid gap-3"
      // The popover is drawn from the editor: its events must not reach it.
      onKeyDown={(event) => event.stopPropagation()}
      onSubmit={(event) => {
        event.preventDefault()
        event.stopPropagation()
        if (value) onSave({ date: value, remind: on && time ? remind || me : '' })
      }}
    >
      <div className="flex gap-2">
        <Input
          type="date"
          required
          value={day}
          aria-label={t('date.day')}
          onChange={(event) => setFields({ day: event.target.value, time })}
          className="min-w-0 flex-1"
        />
        <Input
          type="time"
          value={time}
          aria-label={t('date.time')}
          onChange={(event) => setFields({ day, time: event.target.value })}
          className="w-28"
        />
      </div>
      <Switch
        label={
          other
            ? t('date.remindOther', {
                name:
                  members?.find((member) => member.user_id === remind)?.name ??
                  t('references.person'),
              })
            : t('date.remindMe')
        }
        checked={on}
        onCheckedChange={(checked) => {
          setOn(checked)
          if (checked && !time) setFields({ day, time: '09:00' })
        }}
      />
      <Button type="submit" size="sm" disabled={!value} className="justify-self-end">
        {t('date.save')}
      </Button>
    </form>
  )
}
