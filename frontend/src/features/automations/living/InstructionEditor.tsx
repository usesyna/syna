import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { Textarea } from '@/components/ui/Input'
import { useRule, useRunNow, useUpdateRule } from '../api'

/** Changes what a living block answers, then asks it to write again. */
export function InstructionEditor({
  ruleId,
  instruction,
  onDone,
}: {
  ruleId: string
  instruction: string
  onDone: (changed: boolean) => void
}) {
  const { t } = useTranslation('automations')
  const rule = useRule(ruleId)
  const update = useUpdateRule()
  const run = useRunNow()
  const [text, setText] = useState(instruction)
  const clean = text.trim()
  const save = () => {
    const action = rule.data?.action
    if (!action || action.type !== 'living_block') return
    if (clean === instruction) return onDone(false)
    update.mutate(
      { ruleId, action: { ...action, instruction: clean } },
      {
        onSuccess: () => {
          run.mutate(ruleId)
          onDone(true)
        },
      },
    )
  }
  return (
    <form
      className="grid gap-3"
      onSubmit={(event) => {
        event.preventDefault()
        save()
      }}
    >
      <Textarea
        aria-label={t('living.instruction')}
        autoFocus
        rows={2}
        maxLength={500}
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Escape') onDone(false)
          if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) save()
        }}
      />
      {update.isError ? <FormAlert>{errorMessage(update.error)}</FormAlert> : null}
      <div className="flex justify-end gap-2">
        <Button size="sm" variant="ghost" onClick={() => onDone(false)}>
          {t('editor.cancel')}
        </Button>
        <Button
          size="sm"
          variant="primary"
          type="submit"
          disabled={clean.length < 3 || !rule.data}
          loading={update.isPending}
        >
          {t('block.saveInstruction')}
        </Button>
      </div>
    </form>
  )
}
