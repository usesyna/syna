import { useEffect, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { CODE_LENGTH, CodeInput } from './CodeInput'

interface CodeEntryProps {
  /** Receives the six digits, or the recovery code as typed. */
  onSubmit: (code: string) => void
  submitLabel: ReactNode
  pending?: boolean
  /** The refusal of the last attempt: the field is cleared and shows what to do next. */
  error?: unknown
  /** Replaces the sentence derived from `error`. */
  errorText?: ReactNode
  /** Offer "use a recovery code instead". */
  allowRecovery?: boolean
  /** Blocks the form, for example while the person has to wait. */
  disabled?: boolean
  autoFocus?: boolean
  /** Extra buttons next to the submit button, such as Cancel. */
  secondary?: ReactNode
  /** Replaces the usual help under the field. */
  help?: ReactNode
  /** Buttons stretch over the full width of the form. */
  block?: boolean
  /** Fields that come before the code, inside the same form, such as a password. */
  before?: ReactNode
  destructive?: boolean
}

/**
 * Asks for a code of the authenticator app: six digits that submit as soon as the last one
 * is in, or a recovery code. Used wherever a second step is checked.
 */
export function CodeEntry({
  onSubmit,
  submitLabel,
  pending = false,
  error,
  errorText,
  allowRecovery = false,
  disabled = false,
  autoFocus = true,
  secondary,
  help,
  block = false,
  before,
  destructive = false,
}: CodeEntryProps) {
  const { t } = useTranslation()
  const [recovery, setRecovery] = useState(false)
  const [digits, setDigits] = useState('')
  const [recoveryCode, setRecoveryCode] = useState('')
  const [empty, setEmpty] = useState(false)
  const digitsRef = useRef<HTMLInputElement>(null)
  const recoveryRef = useRef<HTMLInputElement>(null)

  // A refused code is cleared, so the next attempt starts from the first digit.
  const [seenError, setSeenError] = useState(error)
  if (error !== seenError) {
    setSeenError(error)
    if (error) {
      setDigits('')
      setRecoveryCode('')
    }
  }
  useEffect(() => {
    if (error) (recovery ? recoveryRef : digitsRef).current?.focus()
    // Only a new refusal moves the focus, not switching between the two kinds of code.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [error])

  // Switching between the two kinds of code starts over: the last refusal was about the other one.
  const [dismissed, setDismissed] = useState<unknown>(undefined)
  const message = errorText ?? (error && error !== dismissed ? errorMessage(error) : undefined)
  const shownError = message ?? (empty ? t('code.incomplete') : undefined)
  const busy = pending || disabled

  function submit(event?: FormEvent) {
    event?.preventDefault()
    if (busy) return
    const code = recovery ? recoveryCode.trim() : digits
    if (recovery ? !code : code.length < CODE_LENGTH) {
      setEmpty(true)
      return
    }
    setEmpty(false)
    onSubmit(code)
  }

  function toggle() {
    setRecovery((value) => !value)
    setEmpty(false)
    setDismissed(error)
  }

  return (
    <form onSubmit={submit} noValidate className="grid gap-4">
      {before}
      {recovery ? (
        <FormField
          label={t('code.recoveryLabel')}
          help={help ?? t('code.recoveryHelp')}
          error={shownError}
        >
          <Input
            ref={recoveryRef}
            autoFocus
            autoComplete="off"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            disabled={busy}
            placeholder="xxxx-xxxx-xxxx-xxxx"
            className="font-mono"
            value={recoveryCode}
            onChange={(event) => {
              setRecoveryCode(event.target.value)
              setEmpty(false)
            }}
          />
        </FormField>
      ) : (
        <FormField label={t('code.label')} help={help ?? t('code.help')} error={shownError}>
          <CodeInput
            inputRef={digitsRef}
            autoFocus={autoFocus}
            value={digits}
            disabled={busy}
            onValueChange={(value) => {
              setDigits(value)
              setEmpty(false)
            }}
            onComplete={(value) => {
              if (!busy) onSubmit(value)
            }}
          />
        </FormField>
      )}
      <div className={block ? 'grid gap-2' : 'flex flex-wrap items-center gap-2'}>
        <Button
          type="submit"
          variant={destructive ? 'destructive' : 'primary'}
          size="lg"
          loading={pending}
          disabled={disabled}
        >
          {submitLabel}
        </Button>
        {secondary}
      </div>
      {allowRecovery ? (
        <button
          type="button"
          onClick={toggle}
          className="justify-self-start rounded-xs text-sm font-medium text-secondary-text underline-offset-2 hover:underline"
        >
          {recovery ? t('code.useApp') : t('code.useRecovery')}
        </button>
      ) : null}
    </form>
  )
}
