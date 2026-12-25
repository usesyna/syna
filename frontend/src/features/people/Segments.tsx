import { ToggleGroup } from 'radix-ui'
import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'

export interface Segment<T extends string> {
  value: T
  label: ReactNode
  /** Why it cannot be chosen. */
  blocked?: string
}

/** A few short words side by side, one chosen. The arrow keys move without choosing. */
export function Segments<T extends string>({
  label,
  options,
  value,
  onChoose,
  disabled,
  className,
}: {
  /** Names the group for screen readers. */
  label: string
  options: Segment<T>[]
  value: T
  onChoose: (value: T) => void
  disabled?: boolean
  className?: string
}) {
  return (
    <ToggleGroup.Root
      type="single"
      aria-label={label}
      value={value}
      disabled={disabled}
      onValueChange={(next) => {
        if (next && next !== value) onChoose(next as T)
      }}
      className={cn(
        'inline-flex max-w-full flex-wrap gap-0.5 justify-self-start rounded-md bg-muted p-0.5',
        className,
      )}
    >
      {options.map((option) => (
        <ToggleGroup.Item
          key={option.value}
          value={option.value}
          disabled={Boolean(option.blocked)}
          title={option.blocked}
          className="inline-flex h-7 cursor-pointer items-center rounded-sm px-3 text-sm font-semibold text-fg-muted transition-[background-color,color] duration-(--duration-fast) outline-none hover:text-fg focus-visible:shadow-focus disabled:cursor-default disabled:text-fg-disabled data-[state=on]:bg-raised data-[state=on]:text-fg data-[state=on]:shadow-[var(--shadow-control),inset_0_0_0_1px_var(--color-border-control)] max-[760px]:h-10.5"
        >
          {option.label}
        </ToggleGroup.Item>
      ))}
    </ToggleGroup.Root>
  )
}
