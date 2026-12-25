import { RadioGroup } from 'radix-ui'
import { useState } from 'react'
import type { ComponentProps, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { cn } from '@/lib/cn'

/** A sentence inside an open line. */
export function Help({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <p className={cn('max-w-(--measure) text-sm text-pretty text-fg-muted', className)}>
      {children}
    </p>
  )
}

export interface Option<T extends string> {
  value: T
  label: ReactNode
  /** Only when the choice has a consequence nobody could guess. */
  hint?: ReactNode
  disabled?: boolean
}

/** One choice among a few: picking it saves. Arrow keys move between them. */
export function Choices<T extends string>({
  label,
  options,
  value,
  onChoose,
  disabled,
  inline,
}: {
  /** Names the group for screen readers: the name of the line. */
  label: string
  options: Option<T>[]
  value: T | null
  onChoose: (value: T) => void
  disabled?: boolean
  /** Side by side, for short words without hints. */
  inline?: boolean
}) {
  return (
    <RadioGroup.Root
      aria-label={label}
      value={value ?? ''}
      disabled={disabled}
      onValueChange={(next) => onChoose(next as T)}
      className={cn(inline ? 'flex flex-wrap gap-x-5 gap-y-1' : 'grid justify-items-start gap-0.5')}
    >
      {options.map((option) => (
        <label
          key={option.value}
          className="flex min-h-9 cursor-pointer items-start gap-2.5 py-1.5 text-md leading-snug has-disabled:cursor-default has-disabled:text-fg-disabled max-[760px]:min-h-11 max-[760px]:py-2.5"
        >
          <RadioGroup.Item
            value={option.value}
            disabled={option.disabled}
            className="mt-px grid size-4.5 shrink-0 cursor-pointer place-items-center rounded-full border-[1.5px] border-border-control bg-raised outline-none focus-visible:shadow-focus disabled:cursor-default data-[state=checked]:border-secondary data-[state=checked]:bg-secondary"
          >
            <RadioGroup.Indicator className="size-1.75 rounded-full bg-on-secondary" />
          </RadioGroup.Item>
          <span className="grid gap-0.5">
            <span className="font-[550]">{option.label}</span>
            {option.hint ? (
              <span className="max-w-(--measure) text-sm text-fg-muted">{option.hint}</span>
            ) : null}
          </span>
        </label>
      ))}
    </RadioGroup.Root>
  )
}

/** A text with its own "Save": Enter saves too, and a wrong value says what to do. */
export function SaveField({
  label,
  value: saved,
  help,
  validate,
  onSave,
  saving,
  suffix,
  className,
  ...input
}: Omit<ComponentProps<typeof Input>, 'value' | 'onChange'> & {
  /** For screen readers: the name of the line. */
  label: string
  value: string
  help?: ReactNode
  /** What is wrong with a value, or null. Gets it without spaces around. */
  validate?: (value: string) => string | null | undefined
  onSave: (value: string) => void
  saving?: boolean
  /** Beside the field, such as "days". */
  suffix?: ReactNode
}) {
  const { t } = useTranslation('settings')
  const [text, setText] = useState(saved)
  const [checked, setChecked] = useState(false)
  const trimmed = text.trim()
  const error = checked ? validate?.(trimmed) : null
  return (
    <form
      noValidate
      className={cn('max-w-110', className)}
      onSubmit={(event) => {
        event.preventDefault()
        setChecked(true)
        if (!validate?.(trimmed)) onSave(trimmed)
      }}
    >
      <FormField
        label={<span className="sr-only">{label}</span>}
        help={help}
        error={error ?? undefined}
      >
        <span className="flex items-center gap-2">
          <Input
            aria-label={label}
            value={text}
            onChange={(event) => setText(event.target.value)}
            {...input}
          />
          {suffix ? <span className="shrink-0 text-sm text-fg-muted">{suffix}</span> : null}
          <Button type="submit" variant="primary" loading={saving}>
            {t('page.save')}
          </Button>
        </span>
      </FormField>
    </form>
  )
}
