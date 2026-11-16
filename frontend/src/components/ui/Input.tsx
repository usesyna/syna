import { ChevronDown, Search, X } from 'lucide-react'
import type { ComponentProps, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { IconButton } from './Button'
import { useFieldControl } from './FormField'
import { iconSm } from './icon'
import { Kbd } from './Kbd'

export const inputClasses = cn(
  'block w-full rounded-sm border border-border-control bg-surface text-md text-fg caret-accent',
  'transition-[border-color,box-shadow] duration-(--duration-fast) ease-out',
  'placeholder:text-fg-subtle',
  'enabled:hover:border-fg-disabled',
  'focus-visible:border-focus focus-visible:ring-3 focus-visible:ring-focus-soft focus-visible:outline-none',
  'aria-invalid:border-danger aria-invalid:enabled:hover:border-danger aria-invalid:focus-visible:ring-danger-soft',
  'disabled:cursor-not-allowed disabled:border-border disabled:bg-subtle disabled:text-fg-disabled disabled:placeholder:text-fg-disabled',
)

export function Input({ className, ...props }: ComponentProps<'input'>) {
  const field = useFieldControl()
  return (
    <input
      className={cn(inputClasses, 'h-(--control-md) px-2.5', className)}
      {...field}
      {...props}
    />
  )
}

export function Textarea({ className, ...props }: ComponentProps<'textarea'>) {
  const field = useFieldControl()
  return (
    <textarea
      className={cn(inputClasses, 'resize-y px-2.5 py-2 leading-normal', className)}
      {...field}
      {...props}
    />
  )
}

export function Select({ className, children, ...props }: ComponentProps<'select'>) {
  const field = useFieldControl()
  return (
    <span className={cn('relative block', className)}>
      <select
        className={cn(
          inputClasses,
          'h-(--control-md) cursor-pointer appearance-none pr-7.5 pl-2.5 disabled:cursor-not-allowed',
        )}
        {...field}
        {...props}
      >
        {children}
      </select>
      <ChevronDown
        aria-hidden
        className="pointer-events-none absolute top-1/2 right-2.25 -mt-2 text-fg-subtle"
      />
    </span>
  )
}

interface SearchFieldProps extends Omit<ComponentProps<'input'>, 'type' | 'onChange' | 'value'> {
  value: string
  onValueChange: (value: string) => void
  /** Accessible name; the placeholder alone is not a label. */
  label: string
  /** Shortcut hint shown while the field is empty, for example "⌘K". */
  shortcut?: ReactNode
}

export function SearchField({
  value,
  onValueChange,
  label,
  shortcut,
  className,
  ...props
}: SearchFieldProps) {
  const { t } = useTranslation()
  return (
    <span className={cn('relative block', className)}>
      <Search
        aria-hidden
        className="pointer-events-none absolute top-1/2 left-2.25 -mt-2 text-fg-subtle"
      />
      <input
        type="search"
        aria-label={label}
        value={value}
        onChange={(event) => onValueChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Escape' && value) {
            event.preventDefault()
            onValueChange('')
          }
        }}
        className={cn(
          inputClasses,
          'h-(--control-md) pr-11 pl-8 [&::-webkit-search-cancel-button]:appearance-none',
        )}
        {...props}
      />
      {value ? (
        <IconButton
          label={t('ui.clearSearch')}
          tooltip={false}
          size="xs"
          icon={<X aria-hidden className={iconSm} />}
          className="absolute top-1/2 right-1 -translate-y-1/2"
          onClick={() => onValueChange('')}
        />
      ) : shortcut ? (
        <Kbd className="absolute top-1/2 right-1.5 -translate-y-1/2">{shortcut}</Kbd>
      ) : null}
    </span>
  )
}
