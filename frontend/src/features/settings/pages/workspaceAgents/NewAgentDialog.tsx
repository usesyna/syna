import { useId, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useLevels } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LevelSelect } from '@/components/LevelSelect'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Textarea } from '@/components/ui/Input'
import { browserZone } from '@/features/conversations/scheduled/time'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useAgentActions, useTextLanguage } from '@/features/workspaceAgents/api'
import type { AgentTemplate } from '@/features/workspaceAgents/api'
import { draftOf } from '@/features/workspaceAgents/setup'
import { settingsPaths } from '@/lib/paths'
import { Help } from '../../lines/controls'
import { touch } from '../pieces'
import { ProjectChecks } from './ProjectChecks'
import { useAgentProjects } from './projects'

/** A new agent: its name, what it does and what it reads. The rest is decided on its page. */
export function NewAgentDialog({
  template,
  onClose,
}: {
  template?: AgentTemplate
  onClose: () => void
}) {
  const { t } = useTranslation('workspaceAgents')
  const { t: tSettings } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const navigate = useNavigate()
  const projects = useAgentProjects()
  const levels = useLevels(workspace.id).data
  const { create } = useAgentActions(workspace.id)
  const language = useTextLanguage()
  const formId = useId()
  const [name, setName] = useState(
    template ? t(`examples.${template.key as 'late_tasks'}.name`) : '',
  )
  const [instructions, setInstructions] = useState(template?.instructions ?? '')
  const [picked, setPicked] = useState<string[] | null>(null)
  const [rank, setRank] = useState<number | null>(null)
  const [tried, setTried] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<unknown>(null)
  // The only project there is needs no choice.
  const chosen = picked ?? (projects.length === 1 ? [projects[0]!.id] : [])

  // What is written in the projects chosen has this level when nobody says otherwise: below it
  // an agent finds and writes little. Shown before anything is saved.
  const usual = Math.min(
    workspace.clearance_rank,
    ...projects
      .filter((project) => chosen.includes(project.id))
      .map((project) => project.default_level_rank),
  )
  const level = rank ?? (chosen.length ? usual : (levels?.[0]?.rank ?? 0))

  async function submit(event: FormEvent) {
    event.preventDefault()
    setTried(true)
    if (!name.trim() || !instructions.trim() || !chosen.length || !levels?.length) return
    setSaving(true)
    setError(null)
    try {
      const draft = draftOf(
        { name: name.trim(), instructions: instructions.trim(), read_project_ids: chosen },
        template,
        { level, timeZone: browserZone(), language },
      )
      if (template) draft.description = t(`examples.${template.key as 'late_tasks'}.description`)
      const made = await create(draft)
      onClose()
      void navigate(settingsPaths.agent(workspace.slug, made.id))
    } catch (problem) {
      setError(problem)
      setSaving(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent
        className="flex max-h-[calc(var(--screen)-2rem)] w-140 flex-col"
        aria-describedby={undefined}
      >
        <DialogHeader title={t('new.title')} />
        <DialogBody className="min-h-0 flex-1 space-y-0 overflow-y-auto text-fg">
          <form
            id={formId}
            noValidate
            onSubmit={(event) => void submit(event)}
            className="grid gap-4"
          >
            {error ? <FormAlert>{errorMessage(error)}</FormAlert> : null}
            <FormField
              label={t('new.name')}
              error={tried && !name.trim() ? t('new.nameMissing') : undefined}
            >
              <Input
                autoFocus={!template}
                autoComplete="off"
                maxLength={64}
                value={name}
                placeholder={t('new.nameExample')}
                onChange={(event) => setName(event.target.value)}
              />
            </FormField>
            <FormField
              label={t('new.instructions')}
              help={t('new.instructionsHelp')}
              error={tried && !instructions.trim() ? t('new.instructionsMissing') : undefined}
            >
              <Textarea
                rows={template ? 9 : 5}
                maxLength={8000}
                value={instructions}
                onChange={(event) => setInstructions(event.target.value)}
              />
            </FormField>
            <div className="grid gap-1.5">
              <span aria-hidden className="text-sm font-semibold">
                {t('new.projects')}
              </span>
              <ProjectChecks
                label={t('new.projects')}
                projects={projects}
                chosen={chosen}
                onChange={setPicked}
              />
              {tried && !chosen.length ? (
                <p role="alert" className="text-sm text-danger-text">
                  {t('new.projectsMissing')}
                </p>
              ) : null}
            </div>
            {levels ? (
              <LevelSelect
                levels={levels}
                value={level}
                onChange={setRank}
                clearance={workspace.clearance_rank}
                help={t('level.help')}
              />
            ) : null}
            <Help>{t('new.after')}</Help>
          </form>
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="ghost" className={touch}>
              {tSettings('page.cancel')}
            </Button>
          </DialogClose>
          <Button type="submit" form={formId} variant="primary" className={touch} loading={saving}>
            {t('new.submit')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
