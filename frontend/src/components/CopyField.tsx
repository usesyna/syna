import { Check, Copy } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Input } from '@/components/ui/Input'

/** A value to copy, such as a link or a token, with a copy button next to it. */
export function CopyField({ value, label }: { value: string; label: string }) {
  const { t } = useTranslation()
  const [state, setState] = useState<'idle' | 'copied' | 'failed'>('idle')

  useEffect(() => {
    if (state !== 'copied') return
    const timer = window.setTimeout(() => setState('idle'), 2000)
    return () => window.clearTimeout(timer)
  }, [state])

  async function copy() {
    try {
      await navigator.clipboard.writeText(value)
      setState('copied')
    } catch {
      setState('failed')
    }
  }

  return (
    <div className="grid gap-1.5">
      <div className="flex gap-2">
        <Input
          readOnly
          aria-label={label}
          value={value}
          spellCheck={false}
          className="min-w-0 flex-1 font-mono text-sm"
          onFocus={(event) => event.target.select()}
        />
        <Button onClick={() => void copy()}>
          {state === 'copied' ? <Check aria-hidden /> : <Copy aria-hidden />}
          {state === 'copied' ? t('ui.copied') : t('ui.copy')}
        </Button>
      </div>
      <p aria-live="polite" className="text-xs text-danger-text empty:hidden">
        {state === 'failed' ? t('ui.copyFailed') : ''}
      </p>
    </div>
  )
}
