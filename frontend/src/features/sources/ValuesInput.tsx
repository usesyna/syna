import { X } from 'lucide-react'
import { useRef, useState } from 'react'
import type { ClipboardEvent, KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { inputClasses } from '@/components/ui/Input'
import { cn } from '@/lib/cn'
import { splitValues } from './ruleClauses'

/** The values as the rule keeps them: every chip, then what is still being typed. */
function joined(chips: string[], typing: string) {
  return splitValues([...chips, typing].join(',')).join(', ')
}

/**
 * Values typed as chips: Enter or a comma closes one, Backspace on an empty field removes the
 * last, and a pasted list splits on its commas. The text it gives is the comma-separated
 * list the rule has always taken, what is still typed included.
 */
export function ValuesInput({
  id,
  value,
  onChange,
  placeholder,
  className,
  ...described
}: {
  id: string
  value: string
  onChange: (value: string) => void
  placeholder?: string
  className?: string
  'aria-describedby'?: string
}) {
  const { t } = useTranslation('sources')
  const [state, setState] = useState(() => ({
    chips: splitValues(value),
    typing: '',
    given: value,
  }))
  // Changed from outside (a rule added, the form emptied): start again from it.
  if (value !== state.given) setState({ chips: splitValues(value), typing: '', given: value })
  const { chips, typing } = state
  const update = (next: string[], text: string) => {
    const given = joined(next, text)
    setState({ chips: next, typing: text, given })
    onChange(given)
  }
  // Every value the text closes with a comma becomes a chip; what follows the last stays typed.
  const type = (text: string) => {
    const parts = text.split(',')
    const rest = parts.pop() ?? ''
    update(splitValues([...chips, ...parts].join(',')), rest)
  }
  // While an input method composes, its keys and text belong to it: nothing closes a value.
  const composing = useRef(false)
  const close = () => {
    if (typing.trim()) update(splitValues([...chips, typing].join(',')), '')
  }
  const keyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (composing.current || event.nativeEvent.isComposing || event.keyCode === 229) return
    if (event.key === 'Enter' && typing.trim()) {
      // Closes the value; with nothing typed, Enter submits the rule as before.
      event.preventDefault()
      close()
    } else if (event.key === 'Backspace' && !typing && chips.length) {
      event.preventDefault()
      update(chips.slice(0, -1), '')
    }
  }
  const paste = (event: ClipboardEvent<HTMLInputElement>) => {
    const text = event.clipboardData.getData('text')
    if (!text.includes(',') && !text.includes('\n')) return
    event.preventDefault()
    // The list takes the place of what is selected, as a paste does.
    const { selectionStart, selectionEnd } = event.currentTarget
    const start = selectionStart ?? typing.length
    const end = selectionEnd ?? start
    type(`${typing.slice(0, start)}${text.replace(/\r?\n/g, ',')}${typing.slice(end)}`)
  }
  return (
    <div
      className={cn(
        inputClasses,
        'flex min-h-(--control-md) cursor-text flex-wrap items-center gap-1 px-1.5 py-1',
        'focus-within:border-focus focus-within:shadow-[inset_0_0_0_0.5px_var(--color-focus),0_0_0_3px_var(--color-focus-soft)]',
        className,
      )}
      onClick={(event) => {
        if (event.target === event.currentTarget) document.getElementById(id)?.focus()
      }}
    >
      {chips.map((chip) => (
        <span
          key={chip}
          className="inline-flex h-6 max-w-full items-center gap-1 rounded-xs bg-muted pr-1 pl-1.5 text-xs font-medium"
        >
          <span className="truncate">{chip}</span>
          <button
            type="button"
            aria-label={t('routing.removeValue', { value: chip })}
            onClick={() =>
              update(
                chips.filter((item) => item !== chip),
                typing,
              )
            }
            className="grid size-3.5 shrink-0 cursor-pointer place-items-center rounded-xs text-fg-subtle hover:text-fg"
          >
            <X aria-hidden className="size-3" />
          </button>
        </span>
      ))}
      <input
        id={id}
        {...described}
        value={typing}
        maxLength={500}
        placeholder={chips.length ? undefined : placeholder}
        onChange={(event) =>
          composing.current ? update(chips, event.target.value) : type(event.target.value)
        }
        onCompositionStart={() => {
          composing.current = true
        }}
        onCompositionEnd={(event) => {
          composing.current = false
          type(event.currentTarget.value)
        }}
        onKeyDown={keyDown}
        onPaste={paste}
        onBlur={close}
        className="h-6 min-w-16 flex-1 bg-transparent px-1 text-md outline-none placeholder:text-fg-subtle"
      />
    </div>
  )
}
