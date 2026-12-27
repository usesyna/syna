import { ShieldCheck } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useLevels, useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { FormAlert } from '@/components/FormAlert'
import { LevelSelect } from '@/components/LevelSelect'
import { levelName } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { useCreateChannel } from '../api'

/** A new channel: where it lives, who can read it, and whether it feeds the memory. */
export function CreateChannelDialog({
  workspace,
  projectId,
  onClose,
  onCreated,
}: {
  workspace: Workspace
  projectId?: string
  onClose: () => void
  onCreated?: (projectId: string) => void
}) {
  const { t } = useTranslation('conversations')
  const { t: tCommon } = useTranslation()
  const navigate = useNavigate()
  const notify = useToast()
  const projects = (useProjects(workspace.id).data ?? []).filter((project) =>
    ['owner', 'admin', 'editor'].includes(project.role),
  )
  const levels = useLevels(workspace.id).data ?? []
  const create = useCreateChannel(workspace.id)
  const [project, setProject] = useState(projectId ?? projects[0]?.id ?? '')
  const chosen = projects.find((item) => item.id === project) ?? projects[0]
  const [name, setName] = useState('')
  const [topic, setTopic] = useState('')
  const [isPrivate, setIsPrivate] = useState(false)
  const [rank, setRank] = useState<number | undefined>(undefined)
  const [memory, setMemory] = useState(true)
  const [everywhere, setEverywhere] = useState(false)
  const levelRank = rank ?? chosen?.default_level_rank
  const level = levels.find((item) => item.rank === levelRank)

  const audience = isPrivate
    ? t('create.audiencePrivate')
    : chosen && level
      ? chosen.visibility === 'private'
        ? t('audience.privateProject', { project: chosen.name, level: levelName(level, tCommon) })
        : t('audience.public', { project: chosen.name, level: levelName(level, tCommon) })
      : ''

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!chosen || !name.trim()) return
    create.mutate(
      {
        projectId: chosen.id,
        name: name.trim(),
        is_private: isPrivate,
        level_rank: levelRank,
        topic: topic.trim(),
        exclude_from_memory: !memory,
        show_in_all_workspaces: everywhere,
      },
      {
        onSuccess: (channel) => {
          notify({ title: t('create.created', { name: channel.name }) })
          onCreated?.(chosen.id)
          onClose()
          void navigate(paths.conversation(workspace.slug, channel.id))
        },
      },
    )
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="w-130">
        <form onSubmit={submit} className="flex max-h-[calc(var(--screen)-2rem)] flex-col">
          <DialogHeader title={t('create.title')} />
          <DialogBody className="grid min-h-0 gap-4 overflow-y-auto">
            {create.isError ? <FormAlert>{errorMessage(create.error)}</FormAlert> : null}
            {projects.length === 0 ? (
              <FormAlert>{t('create.noProject')}</FormAlert>
            ) : (
              <FormField label={t('create.project')}>
                <Select
                  value={chosen?.id ?? ''}
                  onChange={(event) => {
                    setProject(event.target.value)
                    setRank(undefined)
                  }}
                >
                  {projects.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                    </option>
                  ))}
                </Select>
              </FormField>
            )}
            <FormField label={t('create.name')} help={t('create.nameHelp')}>
              <Input
                autoFocus
                required
                maxLength={80}
                value={name}
                placeholder={t('create.namePlaceholder')}
                onChange={(event) => setName(event.target.value)}
              />
            </FormField>
            <FormField label={t('details.topic')} optional>
              <Input
                maxLength={250}
                value={topic}
                placeholder={t('create.topicPlaceholder')}
                onChange={(event) => setTopic(event.target.value)}
              />
            </FormField>
            <ChoiceList<'public' | 'private'>
              legend={t('access.visibility')}
              value={isPrivate ? 'private' : 'public'}
              onValueChange={(value) => setIsPrivate(value === 'private')}
              choices={[
                { value: 'public', label: t('create.public'), description: t('create.publicHelp') },
                {
                  value: 'private',
                  label: t('create.private'),
                  description: t('create.privateHelp'),
                },
              ]}
            />
            {levels.length ? (
              <LevelSelect
                levels={levels}
                value={levelRank}
                onChange={setRank}
                clearance={workspace.clearance_rank}
                projectDefault={chosen?.default_level_rank}
                defaultHint={t('access.projectDefaultHint')}
                help={t('create.levelHelp')}
              />
            ) : null}
            {audience ? (
              <p
                aria-live="polite"
                className="flex items-start gap-2 rounded-md border border-glass-divider bg-glass-hover px-3 py-2.5 text-sm text-fg-muted"
              >
                <ShieldCheck aria-hidden className="mt-0.5 size-4 shrink-0 text-secondary-text" />
                {audience}.
              </p>
            ) : null}
            <div className="grid gap-1.5">
              <Switch checked={memory} onCheckedChange={setMemory} label={t('access.memory')} />
              <p className="text-xs leading-snug text-fg-subtle">
                {memory ? t('access.memoryOnHelp') : t('access.memoryOffHelp')}
              </p>
            </div>
            <div className="grid gap-1.5">
              <Switch
                checked={everywhere}
                onCheckedChange={setEverywhere}
                label={t('elsewhere.option')}
              />
              <p className="text-xs leading-snug text-fg-subtle">{t('elsewhere.optionHelp')}</p>
            </div>
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button>{t('composer.cancel')}</Button>
            </DialogClose>
            <Button
              type="submit"
              variant="primary"
              loading={create.isPending}
              disabled={!chosen || !name.trim()}
            >
              {t('create.submit')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
