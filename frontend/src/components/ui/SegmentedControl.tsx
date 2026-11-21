import { ToggleGroup } from 'radix-ui'
import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'

export interface SegmentedOption<T extends string> {
  value: T
  label: ReactNode
  icon?: ReactNode
}

interface SegmentedControlProps<T extends string> {
  options: SegmentedOption<T>[]
  value: T
  onValueChange: (value: T) => void
  /** Names the group for assistive technology. */
  label: string
  className?: string
  disabled?: boolean
}

export function SegmentedControl<T extends string>({
  options,
  value,
  onValueChange,
  label,
  className,
  disabled,
}: SegmentedControlProps<T>) {
  return (
    <ToggleGroup.Root
      type="single"
      disabled={disabled}
      aria-label={label}
      value={value}
      // A segmented control always has one option selected: ignore deselection.
      onValueChange={(next) => {
        if (next) onValueChange(next as T)
      }}
      className={cn(
        'inline-flex gap-0.5 rounded-md bg-glass-hover p-0.5 shadow-[inset_0_0_0_1px_var(--glass-divider)]',
        className,
      )}
    >
      {options.map((option) => (
        <ToggleGroup.Item
          key={option.value}
          value={option.value}
          className={cn(
            'inline-flex h-6 cursor-pointer items-center gap-1 rounded-sm px-2 text-xs font-semibold text-fg-muted',
            'transition-[background-color,color,box-shadow] duration-(--duration-fast) ease-out hover:text-fg',
            'focus-visible:shadow-focus focus-visible:outline-none disabled:cursor-default',
            'data-[state=on]:bg-raised data-[state=on]:text-fg data-[state=on]:shadow-[var(--shadow-control),inset_0_0_0_1px_var(--glass-divider)]',
          )}
        >
          {option.icon}
          {option.label}
        </ToggleGroup.Item>
      ))}
    </ToggleGroup.Root>
  )
}
