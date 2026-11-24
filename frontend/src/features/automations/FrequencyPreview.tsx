import { Callout } from '@/components/ui/Callout'
import type { FrequencyDraft } from './frequency'
import { frequencyOf, frequencyText, frequencyWarning } from './frequency'
import type { SentenceContext } from './sentence'

export function FrequencyPreview({
  id,
  draft,
  ctx,
}: {
  id: string
  draft: FrequencyDraft
  ctx: SentenceContext
}) {
  const frequency = frequencyOf(draft)
  const text = frequencyText(frequency, ctx)
  const warning = frequencyWarning(frequency, ctx)
  if (!warning) {
    return (
      <p id={id} className="text-sm text-fg-muted">
        {text}
      </p>
    )
  }
  return (
    <div id={id} role="alert">
      <Callout tone="warning" className="text-sm wrap-anywhere">
        <span className="block font-semibold">{text}</span>
        <span className="block">{warning}</span>
      </Callout>
    </div>
  )
}
