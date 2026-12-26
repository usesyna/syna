import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Check, Minus } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { mayDo, useLevels, useMe, useProjects, useWorkspaces } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { FormAlert } from '@/components/FormAlert'
import { LevelTag, levelName } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import { Checkbox, Switch } from '@/components/ui/Checkbox'
import {
  DialogBody,
  DialogClose,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { iconSm } from '@/components/ui/icon'
import { Input, Select } from '@/components/ui/Input'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Skeleton } from '@/components/ui/Skeleton'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { isCancelled, useConfirmed } from './confirmation'
import { tokenReview } from './tokenSentence'
import type { TokenShape } from './tokenSentence'
import { EXPIRY_CHOICES, expiryFrom, tokenKeys } from './tokens'
import type { ExpiryChoice } from './tokens'

export type CreatedToken = Schemas['TokenCreated']

type Access = 'read' | 'write'
type ProjectMode = 'all' | 'some'
type Step = 'configure' | 'review'
const ALL = 'all'

export interface TokenFormProps {
  /** A dialog fills its own header, body and footer; a page flows with the screen around it. */
  layout: 'dialog' | 'page'
  /** The workspace to start from; the token reaches every workspace of the person when absent. */
  workspaceId?: string
  defaultName?: string
  onCreated: (token: CreatedToken) => void
  /** Page layout only: a dialog is closed by its own button. */
  onCancel?: () => void
}

/**
 * The careful way to make a token: say what it may reach, then read in plain words what it can
 * and cannot do before the secret exists. Used in a dialog on the tokens page and inline while
 * connecting an agent.
 */
export function TokenForm({
  layout,
  workspaceId,
  defaultName = '',
  onCreated,
  onCancel,
}: TokenFormProps) {
  const { t } = useTranslation('account')
  const { t: tCommon, i18n } = useTranslation()
  const queryClient = useQueryClient()
  const workspaces = useWorkspaces()
  const label = useWorkspaceLabel()
  const twoStep = useMe().data?.user.two_step_enabled ?? false
  const confirmed = useConfirmed()

  const [step, setStep] = useState<Step>('configure')
  const [name, setName] = useState(defaultName)
  const [chosenWorkspace, setChosenWorkspace] = useState<string>(workspaceId ?? ALL)
  const [access, setAccess] = useState<Access>('read')
  const [projectMode, setProjectMode] = useState<ProjectMode>('all')
  const [projectIds, setProjectIds] = useState<string[]>([])
  const [maxLevel, setMaxLevel] = useState<string>(ALL)
  const [expiry, setExpiry] = useState<ExpiryChoice>('90')
  const [conversations, setConversations] = useState(false)
  const [showErrors, setShowErrors] = useState(false)

  const workspace = workspaces.find((item) => item.id === chosenWorkspace)
  const projects = useProjects(workspace?.id)
  const levels = useLevels(workspace?.kind === 'company' ? workspace.id : undefined)

  const create = useMutation({
    // With two-step verification on, the API may ask for a fresh code first: the same request
    // is sent again once the person has confirmed.
    mutationFn: (body: Schemas['TokenCreate']) =>
      confirmed(() => unwrap(api.POST('/api/v1/auth/tokens', { body }))),
    onSuccess: async (token) => {
      await queryClient.invalidateQueries({ queryKey: tokenKeys.all })
      onCreated(token)
    },
  })

  const allowedLevels = (levels.data ?? []).filter(
    (level) => workspace && level.rank <= workspace.clearance_rank,
  )
  const pickedLevel = allowedLevels.find((level) => String(level.rank) === maxLevel)
  const limitedProjects = workspace && projectMode === 'some'

  const nameError = showErrors && !name.trim() ? t('create.nameRequired') : undefined
  const projectsError =
    showErrors && limitedProjects && projectIds.length === 0
      ? t('create.projectsRequired')
      : undefined

  const shape: TokenShape = {
    readOnly: access === 'read',
    workspace: workspace ? label(workspace) : null,
    projects: limitedProjects
      ? (projects.data ?? [])
          .filter((project) => projectIds.includes(project.id))
          .map((project) => project.name)
      : null,
    projectCount: limitedProjects ? projectIds.length : undefined,
    level: pickedLevel ? levelName(pickedLevel, tCommon) : null,
    conversations,
  }

  function chooseWorkspace(id: string) {
    setChosenWorkspace(id)
    setProjectMode('all')
    setProjectIds([])
    setMaxLevel(ALL)
  }

  function review(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (!name.trim() || (limitedProjects && projectIds.length === 0)) return
    setStep('review')
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    create.mutate({
      name: name.trim(),
      workspace_id: workspace?.id ?? null,
      read_only: access === 'read',
      include_conversations: conversations,
      project_ids: limitedProjects ? projectIds : null,
      max_level_rank: workspace && maxLevel !== ALL ? Number(maxLevel) : null,
      expires_at: expiryFrom(expiry),
    })
  }

  const cancel =
    layout === 'dialog' ? (
      <DialogClose asChild>
        <Button>{t('create.cancel')}</Button>
      </DialogClose>
    ) : onCancel ? (
      <Button onClick={onCancel}>{t('create.cancel')}</Button>
    ) : null

  if (step === 'review') {
    const lines = tokenReview(
      shape,
      new Intl.ListFormat(i18n.language).format(shape.projects ?? []),
    )
    const expires = expiryFrom(expiry)
    return (
      <Frame
        layout={layout}
        title={t('create.reviewTitle')}
        onSubmit={submit}
        footer={
          <>
            <Button onClick={() => setStep('configure')} disabled={create.isPending}>
              {t('create.back')}
            </Button>
            <Button type="submit" variant="primary" loading={create.isPending}>
              {t('create.submit')}
            </Button>
          </>
        }
      >
        <Description layout={layout} className="text-fg-muted">
          {t('create.reviewLead', { name: name.trim() })}
        </Description>
        {create.isError && !isCancelled(create.error) ? (
          <FormAlert>{errorMessage(create.error)}</FormAlert>
        ) : null}
        <div className="grid gap-3">
          <ReviewList
            title={t('review.can.title')}
            tone="can"
            items={lines.can.map((line) => t(`review.${line.key}`, line.params ?? {}))}
          />
          <ReviewList
            title={t('review.cannot.title')}
            tone="cannot"
            items={lines.cannot.map((line) => t(`review.${line.key}`, line.params ?? {}))}
          />
        </div>
        <p className="text-sm text-fg-muted">
          {expires
            ? t('create.expiresOn', {
                date: new Intl.DateTimeFormat(i18n.language, { dateStyle: 'long' }).format(
                  new Date(expires),
                ),
              })
            : t('create.expiresNever')}
          {twoStep ? ` ${t('create.twoStepNote')}` : ''}
        </p>
      </Frame>
    )
  }

  return (
    <Frame
      layout={layout}
      title={t('create.title')}
      onSubmit={review}
      footer={
        <>
          {cancel}
          <Button type="submit" variant="primary">
            {t('create.next')}
          </Button>
        </>
      }
    >
      <Description layout={layout} className="sr-only">
        {t('tokens.lead')}
      </Description>
      <FormField label={t('create.name')} help={t('create.nameHelp')} error={nameError}>
        <Input
          autoFocus={layout === 'dialog'}
          placeholder={t('create.namePlaceholder')}
          value={name}
          onChange={(event) => setName(event.target.value)}
          maxLength={120}
        />
      </FormField>

      <FormField label={t('create.workspace')} help={t('create.workspaceHelp')}>
        <Select value={chosenWorkspace} onChange={(event) => chooseWorkspace(event.target.value)}>
          <option value={ALL}>{t('create.allWorkspaces')}</option>
          {workspaces.map((item) => (
            <option key={item.id} value={item.id} disabled={!mayDo(item, 'connect_apps')}>
              {label(item)}
              {mayDo(item, 'connect_apps') ? null : ` (${t('create.notAllowed')})`}
            </option>
          ))}
        </Select>
      </FormField>

      <ChoiceList<Access>
        legend={t('create.access')}
        value={access}
        onValueChange={setAccess}
        choices={[
          { value: 'read', label: t('create.readOnly'), description: t('create.readOnlyHelp') },
          { value: 'write', label: t('create.readWrite'), description: t('create.readWriteHelp') },
        ]}
      />

      {workspace ? (
        <div className="grid gap-2">
          <ChoiceList<ProjectMode>
            legend={t('create.projects')}
            value={projectMode}
            onValueChange={setProjectMode}
            choices={[
              { value: 'all', label: t('create.projectsAll') },
              { value: 'some', label: t('create.projectsSome') },
            ]}
          />
          {projectMode === 'some' ? (
            <fieldset className="grid gap-2 pl-1" aria-describedby="token-projects-help">
              <legend className="sr-only">{t('create.projects')}</legend>
              <p id="token-projects-help" className="text-xs leading-snug text-fg-subtle">
                {t('create.projectsChoose')}
              </p>
              {projects.isPending ? (
                <Skeleton className="w-1/2" />
              ) : (projects.data ?? []).length === 0 ? (
                <p className="text-sm text-fg-muted">{t('create.projectsNone')}</p>
              ) : (
                (projects.data ?? []).map((project) => (
                  <Checkbox
                    key={project.id}
                    label={project.name}
                    checked={projectIds.includes(project.id)}
                    onCheckedChange={(checked) =>
                      setProjectIds((current) =>
                        checked === true
                          ? [...current, project.id]
                          : current.filter((id) => id !== project.id),
                      )
                    }
                  />
                ))
              )}
              {projectsError ? (
                <p role="alert" className="text-xs text-danger-text">
                  {projectsError}
                </p>
              ) : null}
            </fieldset>
          ) : null}
        </div>
      ) : null}

      {workspace?.kind === 'company' ? (
        levels.isPending ? (
          <Skeleton className="h-(--control-md)" />
        ) : (
          <ChoiceList<string>
            legend={t('create.level')}
            help={t('create.levelHelp')}
            value={maxLevel}
            onValueChange={setMaxLevel}
            choices={[
              { value: ALL, label: t('create.levelAll') },
              ...allowedLevels.map((level) => ({
                value: String(level.rank),
                label: <LevelTag level={level} />,
              })),
            ]}
          />
        )
      ) : null}

      <fieldset className="grid gap-1.5">
        <legend className="mb-1.5 text-sm font-semibold">{t('create.conversations')}</legend>
        <Switch
          label={t('create.conversationsLabel')}
          checked={conversations}
          onCheckedChange={setConversations}
        />
        <p className="text-xs leading-snug text-fg-subtle">
          {conversations ? t('create.conversationsOn') : t('create.conversationsOff')}
        </p>
      </fieldset>

      <fieldset className="grid gap-1.5">
        <legend className="mb-1.5 text-sm font-semibold">{t('create.expiry')}</legend>
        <SegmentedControl<ExpiryChoice>
          label={t('create.expiry')}
          value={expiry}
          onValueChange={setExpiry}
          className="justify-self-start"
          options={EXPIRY_CHOICES.map((choice) => ({
            value: choice,
            label:
              choice === 'never'
                ? t('create.noExpiry')
                : choice === '365'
                  ? t('create.year')
                  : t('create.days', { count: Number(choice) }),
          }))}
        />
        <p className="text-xs leading-snug text-fg-subtle">{t('create.expiryHelp')}</p>
      </fieldset>
    </Frame>
  )
}

/** A dialog names what it is about for assistive technology; on a page it is just a paragraph. */
function Description({
  layout,
  className,
  children,
}: {
  layout: 'dialog' | 'page'
  className?: string
  children: ReactNode
}) {
  return layout === 'dialog' ? (
    <DialogDescription className={className}>{children}</DialogDescription>
  ) : (
    <p className={className}>{children}</p>
  )
}

function Frame({
  layout,
  title,
  onSubmit,
  footer,
  children,
}: {
  layout: 'dialog' | 'page'
  title: string
  onSubmit: (event: FormEvent) => void
  footer: ReactNode
  children: ReactNode
}) {
  if (layout === 'dialog') {
    return (
      <form onSubmit={onSubmit} noValidate className="flex min-h-0 flex-col">
        <DialogHeader title={title} />
        <DialogBody className="min-h-0 space-y-5 overflow-y-auto">{children}</DialogBody>
        <DialogFooter>{footer}</DialogFooter>
      </form>
    )
  }
  return (
    <form onSubmit={onSubmit} noValidate className="grid gap-5">
      {children}
      <div className="flex flex-wrap justify-end gap-2">{footer}</div>
    </form>
  )
}

/** What a token will or will never be able to do, as a list to read before it exists. */
export function ReviewList({
  title,
  tone,
  items,
}: {
  title: string
  tone: 'can' | 'cannot'
  items: string[]
}) {
  const Icon = tone === 'can' ? Check : Minus
  return (
    <section className="paper rounded-lg px-4 py-3">
      <h3 className="text-sm font-semibold">{title}</h3>
      <ul
        className={cn(
          'mt-2 grid gap-1.5 text-sm leading-snug',
          tone === 'cannot' ? 'text-fg-muted' : 'text-fg',
        )}
      >
        {items.map((item) => (
          <li key={item} className="relative pl-6">
            <Icon
              aria-hidden
              className={cn(
                iconSm,
                'absolute top-px left-0',
                tone === 'can' ? 'text-success-text' : 'text-fg-subtle',
              )}
            />
            {item}
          </li>
        ))}
      </ul>
    </section>
  )
}
