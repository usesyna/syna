import { RadioGroup } from 'radix-ui'
import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'

export interface Choice<T extends string> {
  value: T
  label: ReactNode
  /** What picking this option means, in a sentence. */
  description?: ReactNode
}

interface ChoiceListProps<T extends string> {
  /** Names the group; also its visible legend. */
  legend: ReactNode
  /** A sentence under the legend. */
  help?: ReactNode
  choices: Choice<T>[]
  value: T
  onValueChange: (value: T) => void
  className?: string
}

/** One choice among a few, each explained in plain words. Arrow keys move between them. */
export function ChoiceList<T extends string>({
  legend,
  help,
  choices,
  value,
  onValueChange,
  className,
}: ChoiceListProps<T>) {
  return (
    <fieldset className={cn('grid gap-1.5', className)}>
      <legend className="mb-1.5 text-sm font-semibold">{legend}</legend>
      {help ? <p className="-mt-1 mb-1 text-xs leading-snug text-fg-subtle">{help}</p> : null}
      <RadioGroup.Root
        value={value}
        onValueChange={(next) => onValueChange(next as T)}
        className="grid gap-1.5"
      >
        {choices.map((choice) => (
          <label
            key={choice.value}
            className={cn(
              'flex cursor-pointer items-start gap-2.5 rounded-md border border-border-strong bg-raised px-3 py-2.5',
              'transition-[background-color,border-color,box-shadow] duration-(--duration-fast) ease-out hover:border-border-control',
              'has-data-[state=checked]:border-secondary-text has-data-[state=checked]:bg-secondary-soft has-data-[state=checked]:shadow-[inset_0_0_0_0.5px_var(--color-secondary-text)]',
              'has-focus-visible:shadow-focus',
            )}
          >
            <RadioGroup.Item
              value={choice.value}
              className={cn(
                'mt-0.5 grid size-4 shrink-0 cursor-pointer place-items-center rounded-full border-[1.5px] border-border-control bg-raised focus-visible:outline-none',
                'data-[state=checked]:border-secondary',
              )}
            >
              <RadioGroup.Indicator className="size-2 rounded-full bg-secondary" />
            </RadioGroup.Item>
            <span className="grid gap-0.5 leading-snug">
              <span className="text-md font-medium text-fg">{choice.label}</span>
              {choice.description ? (
                <span className="text-sm text-fg-muted">{choice.description}</span>
              ) : null}
            </span>
          </label>
        ))}
      </RadioGroup.Root>
    </fieldset>
  )
}
