import { Archive, ArchiveRestore, Lock, ShieldCheck, Trash2, UserPlus, Users } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useLevels } from '@/api/hooks'
import type { Level, Project } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { FormAlert } from '@/components/FormAlert'
import { LevelTag } from '@/components/LevelTag'
import { Avatar } from '@/components/ui/Avatar'
import { Button, IconButton } from '@/components/ui/Button'
import { Checkbox, Switch } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input, Textarea } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { mayInviteGuests } from '@/features/guests/access'
import { ConvertDialog } from '@/features/guests/ConvertDialog'
import { GuestTag } from '@/features/guests/GuestTag'
import { InviteGuests } from '@/features/guests/InviteGuests'
import { isAdminRole } from '@/api/hooks'
import { ChannelIntegrations } from '@/features/bots/ChannelIntegrations'
import { RetentionSection } from '@/features/retention/ConversationRetention'
import { ConversationFiles } from './ConversationFiles'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/Tabs'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { cn } from '@/lib/cn'
import {
  useAudiencePreview,
  useConversationAction,
  useMembers,
  useOpenDirect,
  useRemoveMember,
  useSetMember,
  useSetPreferences,
  useUpdateConversation,
} from '../api'
import type { Conversation, ConversationUpdate, NotifyLevel } from '../api'
import { othersOf } from '../names'
import type { PeopleDirectory } from '../people'
import { PresenceDot } from '../presence/PresenceDot'
import { PersonName } from '@/features/account/status/PersonStatus'
import { PeoplePicker } from './PeoplePicker'

export type DetailsTab = 'about' | 'members' | 'files' | 'notifications' | 'access' | 'integrations'

interface DetailsProps {
  conversation: Conversation
  title: string
  audience: string
  project: Project | undefined
  level: Level | undefined
  people: PeopleDirectory
  tab: DetailsTab
  onTabChange: (tab: DetailsTab) => void
  onClose: () => void
}

/** Everything about a conversation: what it is, who is in it, who can read it, how it notifies. */
export function ConversationDetails({
  conversation,
  anchor,
  sourceIds,
  title,
  audience,
  project,
  level,
  people,
  tab,
  onTabChange,
  onClose,
}: DetailsProps & { anchor: string; sourceIds: string[] }) {
  const { t } = useTranslation('conversations')
  const tBots = useTranslation('bots').t
  const channel = conversation.kind === 'channel'
  const manage = Boolean(conversation.can_manage)
  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="flex max-h-[min(44rem,calc(var(--screen)-2rem))] w-140 flex-col">
        <DialogHeader title={channel ? `#${title}` : title} />
        <Tabs
          value={tab}
          onValueChange={(value) => onTabChange(value as DetailsTab)}
          className="flex min-h-0 flex-1 flex-col"
        >
          <TabsList className="px-5">
            <TabsTrigger value="about">{t('details.about')}</TabsTrigger>
            <TabsTrigger value="members">{t('details.members')}</TabsTrigger>
            <TabsTrigger value="files">{t('files.title')}</TabsTrigger>
            {channel && manage ? (
              <TabsTrigger value="access">{t('details.access')}</TabsTrigger>
            ) : null}
            {channel ? (
              <TabsTrigger value="integrations">{tBots('channel.tab')}</TabsTrigger>
            ) : null}
            {conversation.membership ? (
              <TabsTrigger value="notifications">{t('details.notifications')}</TabsTrigger>
            ) : null}
          </TabsList>
          <DialogBody className="min-h-0 flex-1 overflow-y-auto">
            <TabsContent value="about">
              <About
                conversation={conversation}
                audience={audience}
                project={project}
                level={level}
                people={people}
                onClose={onClose}
              />
            </TabsContent>
            <TabsContent value="members">
              <Members conversation={conversation} people={people} />
            </TabsContent>
            <TabsContent value="files">
              <ConversationFiles
                anchor={anchor}
                sourceIds={sourceIds}
                people={people}
                onClose={onClose}
              />
            </TabsContent>
            {channel && manage ? (
              <TabsContent value="access">
                <Access conversation={conversation} project={project} />
              </TabsContent>
            ) : null}
            {channel ? (
              <TabsContent value="integrations">
                <ChannelIntegrations conversation={conversation} />
              </TabsContent>
            ) : null}
            {conversation.membership ? (
              <TabsContent value="notifications">
                <Notifications conversation={conversation} />
              </TabsContent>
            ) : null}
          </DialogBody>
        </Tabs>
      </DialogContent>
    </Dialog>
  )
}

function About({
  conversation,
  audience,
  project,
  level,
  people,
  onClose,
}: {
  conversation: Conversation
  audience: string
  project: Project | undefined
  level: Level | undefined
  people: PeopleDirectory
  onClose: () => void
}) {
  const { t, i18n } = useTranslation('conversations')
  const notify = useToast()
  const workspace = useCurrentWorkspace()
  const update = useUpdateConversation(conversation.id)
  const archive = useConversationAction(conversation.id, 'archive')
  const unarchive = useConversationAction(conversation.id, 'unarchive')
  const channel = conversation.kind === 'channel'
  const manage = Boolean(conversation.can_manage) && channel
  const [name, setName] = useState(conversation.name ?? '')
  const [topic, setTopic] = useState(conversation.topic)
  const [description, setDescription] = useState(conversation.description)
  const [welcome, setWelcome] = useState(conversation.welcome ?? '')
  const changed =
    name.trim() !== (conversation.name ?? '') ||
    topic.trim() !== conversation.topic ||
    description.trim() !== conversation.description ||
    welcome.trim() !== (conversation.welcome ?? '')
  const created = new Intl.DateTimeFormat(i18n.language, { dateStyle: 'long' }).format(
    new Date(conversation.created_at),
  )

  function save() {
    const body: ConversationUpdate = {}
    if (name.trim() !== conversation.name) body.name = name.trim()
    if (topic.trim() !== conversation.topic) body.topic = topic.trim()
    if (description.trim() !== conversation.description) body.description = description.trim()
    if (welcome.trim() !== (conversation.welcome ?? '')) body.welcome = welcome.trim()
    update.mutate(body, { onSuccess: () => notify({ title: t('details.saved') }) })
  }

  return (
    <div className="grid gap-5">
      <section className="grid gap-2 rounded-md border border-glass-divider bg-glass-hover px-3 py-2.5 text-sm">
        <h3 className="flex items-center gap-2 font-semibold">
          <ShieldCheck aria-hidden className="size-4 text-secondary-text" />
          {t('details.whoReads')}
        </h3>
        <p className="text-fg-muted">{audience}.</p>
        {channel ? (
          <p className="flex flex-wrap items-center gap-1.5 text-xs text-fg-subtle">
            {project ? <span>{project.name}</span> : null}
            {level ? <LevelTag level={level} /> : null}
            {conversation.is_private ? (
              <span className="inline-flex items-center gap-1">
                <Lock aria-hidden className="size-3" />
                {t('header.private')}
              </span>
            ) : null}
          </p>
        ) : null}
        <p className="text-xs text-fg-subtle">
          {conversation.exclude_from_memory
            ? t('intro.memoryOff')
            : channel
              ? t('intro.memoryChannel')
              : t('intro.memoryDirect')}
        </p>
      </section>

      {manage ? (
        <div className="grid gap-4">
          {update.isError ? <FormAlert>{errorMessage(update.error)}</FormAlert> : null}
          <FormField label={t('create.name')} help={t('create.nameHelp')}>
            <Input value={name} maxLength={80} onChange={(event) => setName(event.target.value)} />
          </FormField>
          <FormField label={t('details.topic')} help={t('details.topicHelp')} optional>
            <Input
              value={topic}
              maxLength={250}
              onChange={(event) => setTopic(event.target.value)}
            />
          </FormField>
          <FormField label={t('details.description')} optional>
            <Textarea
              value={description}
              maxLength={4000}
              rows={3}
              onChange={(event) => setDescription(event.target.value)}
            />
          </FormField>
          <FormField label={t('welcome.option')} help={t('welcome.optionHelp')} optional>
            <Textarea
              value={welcome}
              rows={3}
              maxLength={2000}
              onChange={(event) => setWelcome(event.target.value)}
            />
          </FormField>
          <div className="flex justify-end">
            <Button
              variant="primary"
              disabled={!changed || !name.trim()}
              loading={update.isPending}
              onClick={save}
            >
              {t('details.save')}
            </Button>
          </div>
        </div>
      ) : (
        <dl className="grid gap-3 text-sm">
          {conversation.topic ? (
            <div>
              <dt className="text-xs font-semibold text-fg-subtle">{t('details.topic')}</dt>
              <dd className="mt-0.5">{conversation.topic}</dd>
            </div>
          ) : null}
          {conversation.description ? (
            <div>
              <dt className="text-xs font-semibold text-fg-subtle">{t('details.description')}</dt>
              <dd className="mt-0.5 whitespace-pre-line">{conversation.description}</dd>
            </div>
          ) : null}
        </dl>
      )}

      <p className="text-xs text-fg-subtle">
        {people.name(conversation.created_by_id)
          ? t('details.createdBy', { name: people.name(conversation.created_by_id), date: created })
          : t('details.created', { date: created })}
      </p>

      <RetentionSection
        conversationId={conversation.id}
        workspaceId={conversation.workspace_id}
        admin={
          conversation.kind === 'channel' &&
          conversation.workspace_id === workspace.id &&
          isAdminRole(workspace.role)
        }
      />

      {manage ? (
        <section className="grid gap-2 border-t border-glass-divider pt-4">
          <h3 className="text-sm font-semibold">
            {conversation.archived_at ? t('details.unarchiveTitle') : t('details.archiveTitle')}
          </h3>
          <p className="text-sm text-fg-muted">
            {conversation.archived_at ? t('details.unarchiveBody') : t('details.archiveBody')}
          </p>
          <div>
            <Button
              loading={archive.isPending || unarchive.isPending}
              onClick={() =>
                (conversation.archived_at ? unarchive : archive).mutate(undefined, {
                  onSuccess: () => {
                    notify({
                      title: conversation.archived_at
                        ? t('details.unarchived')
                        : t('details.archived'),
                    })
                    onClose()
                  },
                  onError: (error) =>
                    notify({
                      tone: 'error',
                      title: t('details.archiveFailed'),
                      description: errorMessage(error),
                    }),
                })
              }
            >
              {conversation.archived_at ? (
                <ArchiveRestore aria-hidden className="size-4" />
              ) : (
                <Archive aria-hidden className="size-4" />
              )}
              {conversation.archived_at ? t('view.unarchive') : t('details.archive')}
            </Button>
          </div>
        </section>
      ) : null}
    </div>
  )
}

function Members({
  conversation,
  people,
}: {
  conversation: Conversation
  people: PeopleDirectory
}) {
  const { t } = useTranslation('conversations')
  const notify = useToast()
  const navigate = useNavigate()
  const workspace = useCurrentWorkspace()
  const members = useMembers(conversation.id)
  const setMember = useSetMember(conversation.id)
  const removeMember = useRemoveMember(conversation.id)
  const openDirect = useOpenDirect(workspace.id)
  const [adding, setAdding] = useState(false)
  const [inviting, setInviting] = useState(false)
  const [converting, setConverting] = useState<{ id: string; name: string } | null>(null)
  const [picked, setPicked] = useState<string[]>([])
  const tGuests = useTranslation('guests').t
  const channel = conversation.kind === 'channel'
  const manage = Boolean(conversation.can_manage) && channel
  const ids = members.data?.map((member) => member.user_id) ?? []
  const level = conversation.level_rank ?? 0

  const fail = (title: string) => (error: unknown) =>
    notify({ tone: 'error', title, description: errorMessage(error) })

  async function add() {
    if (channel) {
      for (const userId of picked) {
        await setMember
          .mutateAsync({ userId, isManager: false })
          .catch(fail(t('members.addFailed')))
      }
      notify({ title: t('members.added', { count: picked.length }) })
    } else {
      // The people of a direct conversation never change: a new group starts with them.
      const everyone = [...othersOf(conversation, people.me), ...picked]
      const opened = await openDirect.mutateAsync(everyone).catch(fail(t('members.groupFailed')))
      if (opened) void navigate(paths.conversation(workspace.slug, opened.id))
    }
    setPicked([])
    setAdding(false)
  }

  if (members.isPending) {
    return (
      <div className="grid gap-3">
        <Skeleton className="w-3/4" />
        <Skeleton className="w-1/2" />
      </div>
    )
  }
  if (members.isError) return <FormAlert>{errorMessage(members.error)}</FormAlert>

  if (inviting) {
    return <InviteGuests conversation={conversation} onClose={() => setInviting(false)} />
  }

  if (adding) {
    return (
      <div className="grid gap-4">
        <p className="text-sm text-fg-muted">
          {channel
            ? conversation.is_private
              ? t('members.addPrivateHelp')
              : t('members.addPublicHelp')
            : t('members.addDirectHelp')}
        </p>
        <PeoplePicker
          people={people}
          selected={picked}
          exclude={ids}
          label={t('members.addLabel')}
          onToggle={(userId) =>
            setPicked((current) =>
              current.includes(userId)
                ? current.filter((id) => id !== userId)
                : [...current, userId],
            )
          }
          disabled={(person) =>
            channel && person.clearance_rank < level ? t('members.belowLevel') : null
          }
        />
        <DialogFooter className="-mx-5 -mb-5">
          <Button onClick={() => setAdding(false)}>{t('composer.cancel')}</Button>
          <Button
            variant="primary"
            disabled={!picked.length}
            loading={setMember.isPending || openDirect.isPending}
            onClick={() => void add()}
          >
            {channel ? t('members.add', { count: picked.length }) : t('members.startGroup')}
          </Button>
        </DialogFooter>
      </div>
    )
  }

  const canAdd = channel
    ? manage || !conversation.is_private
    : (conversation.participant_ids?.length ?? 0) < 9
  return (
    <div className="grid gap-3">
      <div className="flex items-center gap-2">
        <h3 className="flex-1 text-sm font-semibold">
          <Users aria-hidden className="mr-1.5 inline size-4 align-[-3px] text-fg-subtle" />
          {t('members.count', { count: members.data.length })}
        </h3>
        {!conversation.archived_at &&
        (channel
          ? mayInviteGuests(workspace, manage)
          : // A group has no managers: who may bring guests in without managing anything.
            conversation.kind === 'group' && canAdd && mayInviteGuests(workspace, false)) ? (
          <Button size="sm" variant="ghost" onClick={() => setInviting(true)}>
            {tGuests('invite.title')}
          </Button>
        ) : null}
        {canAdd && !conversation.archived_at ? (
          <Button size="sm" onClick={() => setAdding(true)}>
            <UserPlus aria-hidden className="size-3.5" />
            {channel ? t('members.addButton') : t('members.addPeople')}
          </Button>
        ) : null}
      </div>
      <ul className="divide-y divide-glass-divider rounded-md border border-glass-divider">
        {members.data.map((member) => {
          const name = people.name(member.user_id) ?? t('people.formerMember')
          const self = member.user_id === people.me
          return (
            <li key={member.user_id} className="flex min-h-12 items-center gap-3 px-3 py-1.5">
              <span className="relative">
                <Avatar name={name} userId={member.user_id} decorative />
                <PresenceDot
                  presence={people.presence(member.user_id)}
                  paused={Boolean(people.paused(member.user_id))}
                  className="absolute -right-0.5 -bottom-0.5 [--dot-ring:var(--color-raised)]"
                />
              </span>
              <span className="min-w-0 flex-1 leading-snug">
                <span className="flex items-center gap-1.5 text-sm font-medium">
                  <PersonName
                    name={self ? t('composer.you', { name }) : name}
                    status={people.status(member.user_id)}
                  />
                  {people.person(member.user_id)?.role === 'guest' ? <GuestTag /> : null}
                </span>
                <span className="block truncate text-xs text-fg-subtle">
                  {[
                    member.is_manager ? t('members.manager') : t('members.member'),
                    people.status(member.user_id)?.text,
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </span>
              </span>
              {manage && !self ? (
                <span className="flex items-center gap-1">
                  {people.person(member.user_id)?.role === 'guest' &&
                  isAdminRole(workspace.role) ? (
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={() => setConverting({ id: member.user_id, name })}
                    >
                      {tGuests('people.makeMember')}
                    </Button>
                  ) : null}
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() =>
                      setMember.mutate(
                        { userId: member.user_id, isManager: !member.is_manager },
                        { onError: fail(t('members.roleFailed')) },
                      )
                    }
                  >
                    {member.is_manager ? t('members.makeMember') : t('members.makeManager')}
                  </Button>
                  <IconButton
                    size="xs"
                    label={t('members.remove', { name })}
                    icon={<Trash2 aria-hidden className="size-3.5" />}
                    onClick={() =>
                      removeMember.mutate(member.user_id, {
                        onSuccess: () => notify({ title: t('members.removed', { name }) }),
                        onError: fail(t('members.removeFailed')),
                      })
                    }
                  />
                </span>
              ) : null}
            </li>
          )
        })}
      </ul>
      {converting ? (
        <ConvertDialog
          workspaceId={workspace.id}
          userId={converting.id}
          name={converting.name}
          onClose={() => setConverting(null)}
        />
      ) : null}
      {channel && !conversation.is_private ? (
        <p className="text-xs text-fg-subtle">{t('members.publicNote')}</p>
      ) : null}
    </div>
  )
}

function Access({
  conversation,
  project,
}: {
  conversation: Conversation
  project: Project | undefined
}) {
  const { t } = useTranslation('conversations')
  const { t: tCommon } = useTranslation()
  const notify = useToast()
  const workspace = useCurrentWorkspace()
  const levels = useLevels(workspace.id).data ?? []
  const update = useUpdateConversation(conversation.id)
  const current = conversation.level_rank ?? 0
  const [rank, setRank] = useState(current)
  const [isPrivate, setIsPrivate] = useState(conversation.is_private)
  const [understood, setUnderstood] = useState(false)
  const [memoryOff, setMemoryOff] = useState(conversation.exclude_from_memory)
  const [managersPost, setManagersPost] = useState(Boolean(conversation.managers_post))
  const [everywhere, setEverywhere] = useState(Boolean(conversation.show_in_all_workspaces))
  const change =
    rank !== current || isPrivate !== conversation.is_private
      ? {
          ...(rank !== current ? { level_rank: rank } : {}),
          ...(isPrivate !== conversation.is_private ? { is_private: isPrivate } : {}),
        }
      : null
  const preview = useAudiencePreview(conversation.id, change)
  const widening = preview.data?.widening ?? false
  const choices = levels.filter(
    (level) => level.rank <= workspace.clearance_rank || level.rank === current,
  )

  function apply() {
    update.mutate(
      { ...change, confirm_widening: widening },
      {
        onSuccess: () => {
          notify({ title: t('access.changed') })
          setUnderstood(false)
        },
      },
    )
  }

  return (
    <div className="grid gap-5">
      {update.isError ? <FormAlert>{errorMessage(update.error)}</FormAlert> : null}
      <ChoiceList<string>
        legend={tCommon('levels.label')}
        help={project ? t('access.levelHelp', { project: project.name }) : undefined}
        value={String(rank)}
        onValueChange={(value) => {
          setRank(Number(value))
          setUnderstood(false)
        }}
        choices={choices.map((level) => ({
          value: String(level.rank),
          label: (
            <span className="inline-flex items-center gap-2">
              <LevelTag level={level} />
              {level.rank === current ? (
                <span className="text-xs font-normal text-fg-subtle">{t('access.current')}</span>
              ) : null}
              {level.rank === project?.default_level_rank ? (
                <span className="text-xs font-normal text-fg-subtle">
                  {t('access.projectDefault')}
                </span>
              ) : null}
            </span>
          ),
        }))}
      />
      <ChoiceList<'public' | 'private'>
        legend={t('access.visibility')}
        value={isPrivate ? 'private' : 'public'}
        onValueChange={(value) => {
          setIsPrivate(value === 'private')
          setUnderstood(false)
        }}
        choices={[
          { value: 'public', label: t('create.public'), description: t('create.publicHelp') },
          { value: 'private', label: t('create.private'), description: t('create.privateHelp') },
        ]}
      />
      {change ? (
        <section
          aria-live="polite"
          className={cn(
            'grid gap-1.5 rounded-md border px-3 py-2.5 text-sm',
            widening ? 'border-warning bg-warning-soft' : 'border-glass-divider bg-glass-hover',
          )}
        >
          {preview.isPending ? (
            <>
              <Skeleton className="w-3/4" />
              <Skeleton className="w-1/2" />
            </>
          ) : preview.isError ? (
            <p className="text-danger-text">{errorMessage(preview.error)}</p>
          ) : (
            <>
              <p className="font-semibold text-fg">
                {preview.data.gained_readers
                  ? t('access.gain', {
                      count: preview.data.gained_readers,
                      messages: preview.data.messages,
                    })
                  : preview.data.lost_readers
                    ? t('access.lose', {
                        count: preview.data.lost_readers,
                        messages: preview.data.messages,
                      })
                    : t('access.same')}
              </p>
              <p className="text-fg-muted">
                {t('access.readers', {
                  before: preview.data.current_readers,
                  after: preview.data.new_readers,
                })}
              </p>
              {widening ? (
                <Checkbox
                  checked={understood}
                  onCheckedChange={(value) => setUnderstood(value === true)}
                  className="mt-1 items-start text-fg [&>button]:mt-0.5"
                  label={t('access.confirm', { count: preview.data.gained_readers })}
                />
              ) : null}
            </>
          )}
        </section>
      ) : null}
      <div className="flex justify-end">
        <Button
          variant="primary"
          disabled={!change || !preview.data || (widening && !understood)}
          loading={update.isPending}
          onClick={apply}
        >
          {t('access.apply')}
        </Button>
      </div>
      <section className="grid gap-2 border-t border-glass-divider pt-4">
        <Switch
          checked={!memoryOff}
          onCheckedChange={(value) => {
            setMemoryOff(!value)
            update.mutate(
              { exclude_from_memory: !value },
              {
                onSuccess: () =>
                  notify({ title: value ? t('access.memoryOn') : t('access.memoryOffDone') }),
                onError: () => setMemoryOff(value),
              },
            )
          }}
          label={t('access.memory')}
        />
        <p className="text-xs leading-snug text-fg-subtle">
          {memoryOff ? t('access.memoryOffHelp') : t('access.memoryOnHelp')}
        </p>
      </section>
      <section className="grid gap-2 border-t border-glass-divider pt-4">
        <Switch
          checked={managersPost}
          onCheckedChange={(value) => {
            setManagersPost(value)
            update.mutate(
              { managers_post: value },
              {
                onSuccess: () =>
                  notify({ title: value ? t('announcements.on') : t('announcements.off') }),
                onError: () => setManagersPost(!value),
              },
            )
          }}
          label={t('announcements.option')}
        />
        <p className="text-xs leading-snug text-fg-subtle">{t('announcements.optionHelp')}</p>
      </section>
      <section className="grid gap-2 border-t border-glass-divider pt-4">
        <Switch
          checked={everywhere}
          onCheckedChange={(value) => {
            setEverywhere(value)
            update.mutate(
              { show_in_all_workspaces: value },
              {
                onSuccess: () =>
                  notify({ title: value ? t('elsewhere.shown') : t('elsewhere.hidden') }),
                onError: () => setEverywhere(!value),
              },
            )
          }}
          label={t('elsewhere.option')}
        />
        <p className="text-xs leading-snug text-fg-subtle">{t('elsewhere.optionHelp')}</p>
      </section>
    </div>
  )
}

function Notifications({ conversation }: { conversation: Conversation }) {
  const { t } = useTranslation('conversations')
  const notify = useToast()
  const preferences = useSetPreferences(conversation.id)
  const membership = conversation.membership!
  const set = (body: { notify?: NotifyLevel; muted?: boolean }) =>
    preferences.mutate(body, {
      onError: (error) =>
        notify({
          tone: 'error',
          title: t('header.preferencesFailed'),
          description: errorMessage(error),
        }),
    })
  return (
    <div className="grid gap-5">
      <ChoiceList<NotifyLevel>
        legend={t('header.notify')}
        value={membership.notify}
        onValueChange={(value) => set({ notify: value })}
        choices={(['all', 'mentions', 'nothing'] as const).map((value) => ({
          value,
          label: t(`notify.${value}`),
          description: t(`notify.${value}Help`),
        }))}
      />
      <Switch
        checked={membership.muted}
        onCheckedChange={(value) => set({ muted: value })}
        label={t('notify.muted')}
      />
      <p className="-mt-3 text-xs text-fg-subtle">{t('notify.mutedHelp')}</p>
    </div>
  )
}
