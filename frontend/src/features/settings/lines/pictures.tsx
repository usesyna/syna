import { RadioGroup } from 'radix-ui'
import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'

/** One choice among a few that are better seen than read. Arrow keys move between them. */
export function PictureChoices<T extends string>({
  label,
  options,
  value,
  onChoose,
  disabled,
  className,
}: {
  label: string
  options: { value: T; label: ReactNode; picture: ReactNode }[]
  value: T
  onChoose: (value: T) => void
  disabled?: boolean
  className?: string
}) {
  return (
    <RadioGroup.Root
      aria-label={label}
      value={value}
      disabled={disabled}
      onValueChange={(next) => onChoose(next as T)}
      className={cn(
        'grid max-w-120 grid-cols-[repeat(auto-fit,minmax(6.5rem,1fr))] gap-3',
        className,
      )}
    >
      {options.map((option) => (
        <RadioGroup.Item
          key={option.value}
          value={option.value}
          className="group/picture cursor-pointer text-left text-sm outline-none disabled:cursor-default"
        >
          <span
            aria-hidden
            className="relative block h-15 overflow-hidden rounded-md bg-surface shadow-[inset_0_0_0_1px_var(--color-border-strong)] group-focus-visible/picture:shadow-focus group-data-[state=checked]/picture:outline-2 group-data-[state=checked]/picture:outline-offset-2 group-data-[state=checked]/picture:outline-secondary"
          >
            {option.picture}
          </span>
          <span className="mt-1.5 block group-data-[state=checked]/picture:font-semibold">
            {option.label}
          </span>
        </RadioGroup.Item>
      ))}
    </RadioGroup.Root>
  )
}
