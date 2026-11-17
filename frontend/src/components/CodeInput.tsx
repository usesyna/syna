import { useRef, useState } from 'react'
import type { Ref } from 'react'
import { cn } from '@/lib/cn'
import { useFieldControl } from '@/components/ui/FormField'

export const CODE_LENGTH = 6

/** The digits of what was typed or pasted, such as "123 456" or "123-456", at most six. */
export function digitsOf(value: string): string {
  return value.replace(/\D/g, '').slice(0, CODE_LENGTH)
}

interface CodeInputProps {
  value: string
  onValueChange: (value: string) => void
  /** Called once, as soon as the sixth digit is in. */
  onComplete?: (value: string) => void
  disabled?: boolean
  autoFocus?: boolean
  inputRef?: Ref<HTMLInputElement>
  className?: string
}

/**
 * A six-digit code drawn as six cells over one real input, so that paste, autofill and
 * screen readers all see a single text field. Put it inside a FormField for its label.
 */
export function CodeInput({
  value,
  onValueChange,
  onComplete,
  disabled,
  autoFocus,
  inputRef,
  className,
}: CodeInputProps) {
  const field = useFieldControl()
  const [focused, setFocused] = useState(false)
  const lastCompleted = useRef('')
  const active = Math.min(value.length, CODE_LENGTH - 1)

  function change(raw: string) {
    const next = digitsOf(raw)
    onValueChange(next)
    if (next.length < CODE_LENGTH) {
      lastCompleted.current = ''
    } else if (next !== lastCompleted.current) {
      lastCompleted.current = next
      onComplete?.(next)
    }
  }

  return (
    <div className={cn('relative grid max-w-72 grid-cols-6 gap-1.5 sm:gap-2', className)}>
      {Array.from({ length: CODE_LENGTH }, (_, index) => {
        const current = focused && !disabled && index === active
        return (
          <span
            key={index}
            aria-hidden
            className={cn(
              'grid h-12 place-items-center rounded-sm border bg-surface font-mono text-2xl font-medium text-fg tabular-nums',
              'transition-[border-color,box-shadow] duration-(--duration-fast) ease-out',
              current ? 'border-focus ring-3 ring-focus-soft' : 'border-border-control',
              field?.['aria-invalid'] && !current && 'border-danger',
              disabled && 'border-border bg-subtle text-fg-disabled',
            )}
          >
            {value[index] ?? ''}
          </span>
        )
      })}
      <input
        {...field}
        ref={inputRef}
        type="text"
        inputMode="numeric"
        pattern="[0-9]*"
        autoComplete="one-time-code"
        autoCapitalize="none"
        autoCorrect="off"
        spellCheck={false}
        autoFocus={autoFocus}
        disabled={disabled}
        value={value}
        onChange={(event) => change(event.target.value)}
        onFocus={(event) => {
          setFocused(true)
          const end = event.target.value.length
          event.target.setSelectionRange(end, end)
        }}
        onBlur={() => setFocused(false)}
        // The cells show where the next digit goes, so the caret always stays at the end.
        onSelect={(event) => {
          const end = event.currentTarget.value.length
          event.currentTarget.setSelectionRange(end, end)
        }}
        className="absolute inset-0 size-full cursor-text bg-transparent text-transparent caret-transparent opacity-0 outline-none"
      />
    </div>
  )
}
