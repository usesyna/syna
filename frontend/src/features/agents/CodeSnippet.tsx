import { Check, Copy } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'

interface CodeSnippetProps {
  /** What it is or where it goes, such as a file name; also names the code for assistive technology. */
  title: string
  /** What is shown, and what the copy button copies. */
  code: string
  /** False while the text is not ready to be used. */
  copyable?: boolean
}

/** A command or a file to paste, on a reading surface, with a copy button. */
export function CodeSnippet({ title, code, copyable = true }: CodeSnippetProps) {
  const { t } = useTranslation('agents')
  const [state, setState] = useState<'idle' | 'copied' | 'failed'>('idle')

  useEffect(() => {
    if (state !== 'copied') return
    const timer = window.setTimeout(() => setState('idle'), 2000)
    return () => window.clearTimeout(timer)
  }, [state])

  async function copy() {
    try {
      await navigator.clipboard.writeText(code)
      setState('copied')
    } catch {
      setState('failed')
    }
  }

  return (
    <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-1.5">
      <div className="paper overflow-hidden rounded-lg">
        <div className="flex min-h-9 items-center justify-between gap-3 border-b border-border py-1 pr-1.5 pl-4">
          <span className="truncate font-mono text-xs text-fg-subtle">{title}</span>
          {copyable ? (
            <Button
              size="sm"
              variant="ghost"
              className="max-[760px]:h-11"
              onClick={() => void copy()}
            >
              {state === 'copied' ? <Check aria-hidden /> : <Copy aria-hidden />}
              {state === 'copied' ? t('client.copied') : t('client.copy')}
            </Button>
          ) : null}
        </div>
        <pre
          tabIndex={0}
          aria-label={title}
          className="overflow-x-auto px-4 py-3.5 font-mono text-sm leading-relaxed whitespace-pre text-fg focus-visible:shadow-focus focus-visible:outline-none"
        >
          <code>{code}</code>
        </pre>
      </div>
      <p aria-live="polite" className="text-xs text-danger-text empty:hidden">
        {state === 'failed' ? t('client.copyFailed') : ''}
      </p>
    </div>
  )
}
