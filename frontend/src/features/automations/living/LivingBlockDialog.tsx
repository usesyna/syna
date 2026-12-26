import { ShieldCheck } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import type { Workspace } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { iconSm } from '@/components/ui/icon'
import { Textarea } from '@/components/ui/Input'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import type { BlockShape, Trigger } from '../api'
import { useCreateLivingBlock } from '../api'
import { ProjectScope, ShapeField } from '../PartEditors'

type Refresh = 'daily' | 'changes' | 'manual'

const TRIGGERS: Record<Refresh, Trigger> = {
  daily: { type: 'schedule', every: 'daily', time: '07:00', weekday: null, interval_minutes: null },
  changes: { type: 'memory_item', events: ['created', 'updated'], debounce_seconds: 300 },
  manual: { type: 'manual' },
}

const EXAMPLES = ['risks', 'decisions', 'customers'] as const

/** Asks what the block should answer, where it may look and how often it writes again. */
export function LivingBlockDialog({
  open,
  onOpenChange,
  pageId,
  workspace,
  afterBlockId,
  onCreated,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  pageId: string
  workspace: Workspace
  /** The block of the page the new one goes after: where the cursor was. Without it, at the end. */
  afterBlockId?: string | null
  onCreated: (ruleId: string) => void
}) {
  const { t } = useTranslation('automations')
  const notify = useToast()
  const create = useCreateLivingBlock(pageId)
  const [instruction, setInstruction] = useState('')
  const [shape, setShape] = useState<BlockShape>('auto')
  const [refresh, setRefresh] = useState<Refresh>('daily')
  const [projects, setProjects] = useState<string[]>([])
  const clean = instruction.trim()

  const reset = () => {
    setInstruction('')
    setShape('auto')
    setRefresh('daily')
    setProjects([])
    create.reset()
  }
  const submit = () => {
    if (clean.length < 3) return
    create.mutate(
      {
        instruction: clean,
        shape,
        project_ids: projects,
        trigger: TRIGGERS[refresh],
        ...(afterBlockId ? { after_block_id: afterBlockId } : {}),
      },
      {
        onSuccess: (rule) => {
          onCreated(rule.id)
          reset()
          if (rule.state === 'waiting_for_model') {
            notify({ title: t('living.addedWaiting'), description: t('living.addedWaitingHelp') })
          }
        },
      },
    )
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) reset()
        onOpenChange(next)
      }}
    >
      <DialogContent className="w-140">
        <DialogHeader title={t('living.dialogTitle')} />
        <form
          onSubmit={(event) => {
            event.preventDefault()
            submit()
          }}
        >
          <DialogBody className="space-y-5">
            <DialogDescription>{t('living.dialogLead')}</DialogDescription>
            <div className="grid gap-2">
              <FormField label={t('living.question')}>
                <Textarea
                  autoFocus
                  rows={2}
                  maxLength={500}
                  placeholder={t('living.examples.risks')}
                  value={instruction}
                  onChange={(event) => setInstruction(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) submit()
                  }}
                />
              </FormField>
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-xs text-fg-subtle">{t('living.tryOne')}</span>
                {EXAMPLES.map((example) => (
                  <button
                    key={example}
                    type="button"
                    onClick={() => setInstruction(t(`living.examples.${example}`))}
                    className={cn(
                      'inline-flex h-6 cursor-pointer items-center rounded-sm border border-border-strong bg-surface px-2 text-xs font-medium text-fg',
                      'transition-colors duration-(--duration-fast) ease-out hover:bg-subtle',
                    )}
                  >
                    {t(`living.examples.${example}`)}
                  </button>
                ))}
              </div>
            </div>
            <ShapeField value={shape} onChange={setShape} />
            <div className="grid gap-1.5">
              <p className="text-sm font-semibold text-fg">{t('living.refresh')}</p>
              <SegmentedControl<Refresh>
                label={t('living.refresh')}
                value={refresh}
                onValueChange={setRefresh}
                options={(['daily', 'changes', 'manual'] as const).map((value) => ({
                  value,
                  label: t(`living.refreshOptions.${value}`),
                }))}
                className="w-fit max-w-full flex-wrap"
              />
              <p className="text-xs text-fg-subtle">{t(`living.refreshHelp.${refresh}`)}</p>
            </div>
            <ProjectScope workspace={workspace} value={projects} onChange={setProjects} />
            <p className="flex items-start gap-2 rounded-md bg-secondary-soft px-3 py-2.5 text-sm leading-snug text-secondary-text">
              <ShieldCheck aria-hidden className={cn(iconSm, 'mt-0.5 shrink-0')} />
              {t('living.honest')}
            </p>
            {create.isError ? (
              <FormAlert>
                {create.error instanceof ApiError &&
                create.error.code === 'automation_rule.block_not_found'
                  ? t('living.placeGone')
                  : errorMessage(create.error)}
              </FormAlert>
            ) : null}
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button>{t('editor.cancel')}</Button>
            </DialogClose>
            <Button
              type="submit"
              variant="primary"
              disabled={clean.length < 3}
              loading={create.isPending}
            >
              {t('living.add')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
