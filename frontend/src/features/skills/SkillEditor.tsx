import { CircleAlert, FilePlus, FileUp, Send, Trash2, TriangleAlert } from 'lucide-react'
import { useIsMutating, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { isApiError } from '@/api/client'
import { onSessionCleared } from '@/api/session'
import { FormAlert } from '@/components/FormAlert'
import { Button, IconButton } from '@/components/ui/Button'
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
import { Skeleton } from '@/components/ui/Skeleton'
import { Input, Select, Textarea } from '@/components/ui/Input'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import { canEditIn } from '@/features/pages/roles'
import { cn } from '@/lib/cn'
import type { Skill, SkillIssue } from './api'
import { skillKeys, usePropose, useSaveDraft } from './api'
import type { DraftState } from './draft'
import {
  changesBetween,
  DESCRIPTION_LIMIT,
  draftOf,
  looksLikeScript,
  SKILL_FILE,
  validPath,
} from './draft'
import { FileGlyph, runs, useSkillError } from './parts'
import { skillPaths } from './paths'
import { useSkillScope } from './SkillLayout'

const SAVE_DELAY = 800

type SaveState = 'saved' | 'pending' | 'saving' | 'failed' | 'conflict'

/** An editor left with a save that did not go through: the next editor of the skill resumes it. */
interface LeftDraft {
  draft: DraftState
  saved: DraftState
  revision: number
  issues: SkillIssue[]
  error: unknown
}

// By query client and skill: kept until a save succeeds or the person discards them. A
// session that ends takes them along, and the next one starts from new maps.
let leftBehind = new WeakMap<QueryClient, Map<string, LeftDraft>>()
// Counts the sessions of the tab: a save that fails once its session ended keeps nothing.
let session = 0
onSessionCleared(() => {
  leftBehind = new WeakMap()
  session += 1
})

function draftsLeftIn(client: QueryClient): Map<string, LeftDraft> {
  let drafts = leftBehind.get(client)
  if (!drafts) {
    drafts = new Map<string, LeftDraft>()
    leftBehind.set(client, drafts)
  }
  return drafts
}

function failureOf(error: unknown): SaveState {
  return isApiError(error, 409) && error.code === 'skill.draft_conflict' ? 'conflict' : 'failed'
}

/** The draft of a skill: its instructions and files, saved as they are typed. */
export function SkillEditor() {
  const { skill, project } = useSkillScope()
  const queryClient = useQueryClient()
  const editable = canEditIn(project) && !skill.trashed_at
  // A fresh editor for another skill, or once the latest draft is read again after a conflict.
  const [generation, setGeneration] = useState(0)
  // A save sent on leaving may still be on its way: start from what it makes.
  const saving = useIsMutating({ mutationKey: skillKeys.save(skill.id) })
  const [settledFor, setSettledFor] = useState(saving === 0 ? skill.id : null)
  if (settledFor !== skill.id && saving === 0) setSettledFor(skill.id)
  const reload = () =>
    void queryClient
      .refetchQueries({ queryKey: skillKeys.skill(skill.id), exact: true })
      .then(() => setGeneration((value) => value + 1))
  if (settledFor !== skill.id) {
    return (
      <div aria-busy className="grid max-w-260 gap-3 px-4 pt-5 sm:px-8">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-64 w-full" />
      </div>
    )
  }
  // Another editor once the person can edit, or no longer can: a viewer reads the server copy.
  return (
    <DraftEditor
      key={`${skill.id}:${generation}:${editable}`}
      skill={skill}
      editable={editable}
      onReload={reload}
    />
  )
}

function DraftEditor({
  skill,
  editable,
  onReload,
}: {
  skill: Skill
  editable: boolean
  onReload: () => void
}) {
  const { t } = useTranslation('skills')
  const { workspace, project } = useSkillScope()
  const navigate = useNavigate()
  const skillError = useSkillError()
  // Edits a previous visit could not save come back with the failure, never the server copy:
  // to whoever can still edit, a viewer reads what is saved.
  const drafts = draftsLeftIn(useQueryClient())
  const [openedIn] = useState(() => session)
  const [left] = useState(() => (editable ? (drafts.get(skill.id) ?? null) : null))
  const [draft, setDraft] = useState<DraftState>(() => left?.draft ?? draftOf(skill))
  // The last saved draft and its revision: refs for the saves, state for what is shown.
  const saved = useRef<DraftState>(left?.saved ?? draftOf(skill))
  const revision = useRef(left?.revision ?? skill.draft_revision)
  const [savedDraft, setSavedDraft] = useState<DraftState>(() => left?.saved ?? draftOf(skill))
  const [saveState, setState] = useState<SaveState>(() => (left ? failureOf(left.error) : 'saved'))
  const [saveError, setSaveError] = useState<unknown>(left?.error ?? null)
  const [selected, setSelected] = useState(SKILL_FILE)
  const [adding, setAdding] = useState(false)
  const [proposing, setProposing] = useState(false)
  const [issues, setIssues] = useState<SkillIssue[] | null>(null)
  const [checking, setChecking] = useState(false)
  // The draft revision the proposal dialog shows, and a newer one saved while it was open.
  const shown = useRef(0)
  const [newer, setNewer] = useState<number | null>(null)
  const save = useSaveDraft(skill.id)
  const latest = useRef(draft)
  useEffect(() => {
    latest.current = draft
  }, [draft])
  // The draft a save failed with: it is tried again on the next change or on request.
  const failed = useRef<DraftState | null>(left?.draft ?? null)
  // The issues of the last saved revision: what a proposal of it is checked against.
  const savedIssues = useRef<SkillIssue[]>(left?.issues ?? skill.issues)
  // Set when the person chose the latest draft over their edits: leaving keeps nothing.
  const discarded = useRef(false)
  useEffect(() => {
    if (editable) drafts.delete(skill.id)
  }, [drafts, editable, skill.id])
  // The save on its way: the next one waits for it, so each starts from the revision it made.
  const inFlight = useRef<Promise<unknown> | null>(null)

  const flush = useCallback(async (): Promise<Skill | null> => {
    if (!editable) return null
    while (inFlight.current) await inFlight.current.catch(() => undefined)
    const sending = latest.current
    const update = changesBetween(saved.current, sending)
    if (!update) return null
    setState('saving')
    const request = save.mutateAsync({ ...update, expected_revision: revision.current })
    inFlight.current = request
    try {
      const result = await request
      saved.current = sending
      revision.current = result.draft_revision
      savedIssues.current = result.issues
      setSavedDraft(sending)
      setSaveError(null)
      failed.current = null
      setState(changesBetween(sending, latest.current) ? 'pending' : 'saved')
      return result
    } catch (error) {
      setSaveError(error)
      failed.current = sending
      setState(failureOf(error))
      throw error
    } finally {
      inFlight.current = null
    }
    // `save.mutateAsync` is stable for this skill, `editable` for this editor.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Autosave: a short pause after the last change, never while a save is on its way.
  useEffect(() => {
    if (!editable || saveState === 'conflict' || saveState === 'saving') return
    if (!changesBetween(saved.current, draft) || failed.current === draft) return
    const timer = setTimeout(() => void flush().catch(() => undefined), SAVE_DELAY)
    return () => clearTimeout(timer)
  }, [draft, editable, flush, saveState])

  // A newer draft from someone else, such as a cached skill read again in the background:
  // a clean form takes it, edits in progress are kept and meet a conflict instead.
  useEffect(() => {
    if (skill.draft_revision <= revision.current || inFlight.current) return
    if (changesBetween(saved.current, latest.current)) {
      setState('conflict')
      return
    }
    const next = draftOf(skill)
    saved.current = next
    revision.current = skill.draft_revision
    savedIssues.current = skill.issues
    latest.current = next
    failed.current = null
    setDraft(next)
    setSavedDraft(next)
    setSaveError(null)
    setState('saved')
  }, [skill])

  // Unsaved changes stay in the tab: warn before it closes.
  useEffect(() => {
    const onLeave = (event: BeforeUnloadEvent) => {
      if (changesBetween(saved.current, latest.current)) event.preventDefault()
    }
    window.addEventListener('beforeunload', onLeave)
    return () => window.removeEventListener('beforeunload', onLeave)
  }, [])

  // Leaving for another tab of the skill saves what is still waiting: after any save on its
  // way, so a change typed back is not lost to it. A save that fails keeps the edits for
  // the next visit, with what went wrong.
  useEffect(
    () => () => {
      if (!editable || discarded.current) return
      void flush().catch((error: unknown) => {
        // Signed out meanwhile: the edits go with the session, never to the next account.
        if (discarded.current || openedIn !== session) return
        drafts.set(skill.id, {
          draft: latest.current,
          saved: saved.current,
          revision: revision.current,
          issues: savedIssues.current,
          error,
        })
      })
    },
    // `skill.id` and `openedIn` are fixed for an editor: another skill gets another one.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [editable, flush],
  )

  const loadLatest = () => {
    discarded.current = true
    drafts.delete(skill.id)
    onReload()
  }

  const nameIssue: SkillIssue | null = draft.name.trim()
    ? null
    : { code: 'name.missing', severity: 'error', path: null }

  const startProposal = async () => {
    if (nameIssue) {
      setIssues([nameIssue])
      return
    }
    setChecking(true)
    try {
      await flush()
    } catch {
      return
    } finally {
      setChecking(false)
    }
    // Cleared while the check was saving: the name is checked here, not by the server.
    if (!latest.current.name.trim()) {
      setIssues([{ code: 'name.missing', severity: 'error', path: null }])
      return
    }
    const found = savedIssues.current
    setIssues(found)
    if (found.some((issue) => issue.severity === 'error')) return
    shown.current = revision.current
    setNewer(null)
    setProposing(true)
  }

  // ⌘↵ proposes the draft, from anywhere in the editor.
  useEffect(() => {
    if (!editable) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Enter' && (event.metaKey || event.ctrlKey) && !proposing) {
        const target = event.target as HTMLElement | null
        if (target?.closest('[role=dialog]')) return
        event.preventDefault()
        void startProposal()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  // Marked as waiting here, with the keystroke: an update from the autosave effect on every
  // keystroke piles up nested renders until React drops one.
  const change = (patch: Partial<DraftState>) => {
    setIssues(null)
    setDraft((current) => ({ ...current, ...patch }))
    setState((current) => (current === 'saved' ? 'pending' : current))
  }
  const paths = Object.keys(draft.files).sort()
  const statusOf = (path: string) => {
    const known = skill.file_changes.find((item) => item.path === path)
    if (!known) return 'added'
    if (path !== SKILL_FILE && savedDraft.files[path] !== draft.files[path]) return 'modified'
    return known.status
  }
  const removedPaths = skill.file_changes
    .filter((item) => item.status === 'removed' && !(item.path in draft.files))
    .map((item) => item.path)
  const isScript = (path: string) =>
    skill.files.find((file) => file.path === path && file.content === draft.files[path])?.script ??
    looksLikeScript(path, draft.files[path] ?? '')
  const hasErrors = issues?.some((issue) => issue.severity === 'error')
  // Typed back to what is saved before the pause ended: nothing is waiting.
  const state = saveState === 'pending' && !changesBetween(savedDraft, draft) ? 'saved' : saveState
  // Nothing new to propose: the draft is what is in review or published already.
  const blocked =
    state === 'saved' &&
    !skill.has_unproposed_changes &&
    skill.open_proposal?.state !== 'changes_requested'

  return (
    <div className="px-4 pt-5 pb-16 sm:px-8">
      <div className="max-w-260">
        <div className="flex flex-wrap items-center gap-3">
          <SaveIndicator state={editable ? state : 'readonly'} error={saveError} />
          {state === 'conflict' ? (
            <Button size="sm" onClick={loadLatest}>
              {t('editor.loadLatest')}
            </Button>
          ) : null}
          {editable && state === 'failed' ? (
            <Button size="sm" onClick={() => void flush().catch(() => undefined)}>
              {t('editor.retry')}
            </Button>
          ) : null}
          {editable ? (
            <span className="ml-auto flex items-center gap-2">
              <Kbd aria-hidden className="max-sm:hidden">
                {modKeyLabel()}↵
              </Kbd>
              <Button
                variant="primary"
                disabled={blocked || state === 'conflict'}
                loading={checking}
                onClick={() => void startProposal()}
              >
                <Send aria-hidden />
                {skill.open_proposal ? t('editor.revise') : t('editor.propose')}
              </Button>
            </span>
          ) : null}
        </div>
        {skill.open_proposal?.state === 'in_review' ? (
          <p className="mt-2 text-sm text-fg-subtle">
            {t('editor.openProposal', { number: skill.open_proposal.number })}
          </p>
        ) : editable && blocked && skill.published_number ? (
          <p className="mt-2 text-sm text-fg-subtle">{t('editor.nothingNew')}</p>
        ) : null}
        {issues && issues.length > 0 ? (
          <IssueSummary
            issues={issues}
            blocking={Boolean(hasErrors)}
            onGo={(issue) => {
              setSelected(issue.path ?? SKILL_FILE)
              requestAnimationFrame(() =>
                document.getElementById(issueTarget(issue))?.focus({ preventScroll: false }),
              )
            }}
          />
        ) : null}

        <div className="mt-5 grid gap-6 md:grid-cols-[15rem_minmax(0,1fr)]">
          <aside aria-label={t('editor.files')} className="min-w-0">
            <div className="md:hidden">
              <Select
                aria-label={t('editor.files')}
                value={selected}
                onChange={(event) => setSelected(event.target.value)}
              >
                {[SKILL_FILE, ...paths].map((path) => (
                  <option key={path} value={path}>
                    {path}
                  </option>
                ))}
              </Select>
            </div>
            <div className="max-md:hidden">
              <h2 className="mb-2 text-xs font-semibold text-fg-subtle">{t('editor.files')}</h2>
              <ul className="grid gap-0.5">
                {[SKILL_FILE, ...paths].map((path) => (
                  <li key={path}>
                    <button
                      type="button"
                      aria-current={selected === path ? 'true' : undefined}
                      onClick={() => setSelected(path)}
                      className={cn(
                        'flex w-full min-w-0 items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm hover:bg-glass-hover focus-visible:shadow-focus focus-visible:outline-none',
                        selected === path && 'bg-glass-active font-semibold',
                      )}
                    >
                      <FileGlyph script={path !== SKILL_FILE && isScript(path)} />
                      <span className="min-w-0 flex-1 truncate font-mono text-[0.8125rem]">
                        {path}
                      </span>
                      <FileStatus status={statusOf(path)} />
                    </button>
                  </li>
                ))}
                {removedPaths.map((path) => (
                  <li
                    key={path}
                    className="flex items-center gap-2 px-2 py-1.5 text-sm text-fg-subtle"
                  >
                    <FileGlyph script={false} />
                    <span className="min-w-0 flex-1 truncate font-mono text-[0.8125rem] line-through">
                      {path}
                    </span>
                    <FileStatus status="removed" />
                  </li>
                ))}
              </ul>
              {editable ? (
                <Button variant="ghost" size="sm" className="mt-2" onClick={() => setAdding(true)}>
                  <FilePlus aria-hidden />
                  {t('editor.addFile')}
                </Button>
              ) : null}
            </div>
            {editable ? (
              <Button
                variant="ghost"
                size="sm"
                className="mt-2 md:hidden"
                onClick={() => setAdding(true)}
              >
                <FilePlus aria-hidden />
                {t('editor.addFile')}
              </Button>
            ) : null}
          </aside>

          <div className="min-w-0">
            {selected === SKILL_FILE || !(selected in draft.files) ? (
              <InstructionsForm
                draft={draft}
                editable={editable}
                issues={
                  nameIssue
                    ? [
                        nameIssue,
                        ...(issues ?? []).filter((issue) => issue.code !== 'name.missing'),
                      ]
                    : issues
                }
                onChange={change}
              />
            ) : (
              <FileForm
                path={selected}
                content={draft.files[selected] ?? ''}
                image={draft.images.includes(selected)}
                script={isScript(selected)}
                hints={skill.file_changes.find((item) => item.path === selected)?.hints ?? []}
                mentioned={draft.body.includes(selected)}
                editable={editable}
                onChange={(content) => change({ files: { ...draft.files, [selected]: content } })}
                onRemove={() => {
                  const files = { ...draft.files }
                  delete files[selected]
                  change({ files, images: draft.images.filter((path) => path !== selected) })
                  setSelected(SKILL_FILE)
                }}
              />
            )}
          </div>
        </div>
      </div>
      {adding ? (
        <AddFileDialog
          taken={paths}
          onClose={() => setAdding(false)}
          onAdd={(path, content, image) => {
            change({
              files: { ...draft.files, [path]: content },
              images: image
                ? [...draft.images, path]
                : draft.images.filter((item) => item !== path),
            })
            setSelected(path)
            setAdding(false)
          }}
        />
      ) : null}
      {proposing ? (
        <ProposeDialog
          skill={skill}
          prepare={async () => {
            // What was typed since the check goes into the proposal too, checked again
            // against the issues of the last saved revision, whoever saved it: an error
            // closes the dialog, a warning it does not show yet is shown before sending.
            await flush()
            if (!latest.current.name.trim()) {
              setProposing(false)
              setIssues([{ code: 'name.missing', severity: 'error', path: null }])
              return null
            }
            const current = savedIssues.current
            setIssues(current)
            if (current.some((issue) => issue.severity === 'error')) {
              setProposing(false)
              return null
            }
            // Saved again since the dialog showed it: that revision is confirmed afresh.
            const changed = revision.current !== shown.current
            shown.current = revision.current
            if (changed) setNewer(revision.current)
            if (changed || warningKey(current) !== warningKey(issues ?? [])) return null
            return revision.current
          }}
          warnings={(issues ?? []).filter((issue) => issue.severity === 'warning')}
          newer={newer}
          onClose={() => setProposing(false)}
          onDone={() => {
            setProposing(false)
            navigate(skillPaths.review(workspace.slug, project.slug, skill.id))
          }}
          errorText={skillError}
        />
      ) : null}
    </div>
  )
}

function warningKey(issues: SkillIssue[]): string {
  return issues
    .filter((issue) => issue.severity === 'warning')
    .map((issue) => `${issue.code}:${issue.path ?? ''}`)
    .sort()
    .join('|')
}

function issueTarget(issue: SkillIssue): string {
  if (issue.code.startsWith('name') || issue.code.startsWith('slug')) return 'skill-name'
  if (issue.code.startsWith('description')) return 'skill-description'
  if (issue.code.startsWith('body')) return 'skill-body'
  return 'skill-file'
}

function SaveIndicator({ state, error }: { state: SaveState | 'readonly'; error: unknown }) {
  const { t } = useTranslation('skills')
  const skillError = useSkillError()
  return (
    <p
      role="status"
      className={cn(
        'flex items-center gap-1.5 text-sm',
        state === 'failed' || state === 'conflict' ? 'text-danger-text' : 'text-fg-subtle',
      )}
    >
      {state === 'failed' || state === 'conflict' ? (
        <CircleAlert aria-hidden className={iconSm} />
      ) : null}
      {state === 'readonly'
        ? t('editor.readonly')
        : state === 'conflict'
          ? t('editor.conflict')
          : state === 'failed'
            ? t('editor.failed', { reason: skillError(error) })
            : t(`editor.${state}`)}
    </p>
  )
}

function FileStatus({ status }: { status: string }) {
  const { t } = useTranslation('skills')
  if (status === 'unchanged') return null
  const label = t(`file.status.${status}` as 'file.status.added')
  return (
    <span title={label} className="flex shrink-0 items-center">
      <span
        aria-hidden
        className={cn(
          'size-1.5 rounded-full',
          status === 'added' && 'bg-success',
          status === 'modified' && 'bg-warning',
          status === 'removed' && 'bg-danger',
        )}
      />
      <span className="sr-only">{label}</span>
    </span>
  )
}

function IssueSummary({
  issues,
  blocking,
  onGo,
}: {
  issues: SkillIssue[]
  blocking: boolean
  onGo: (issue: SkillIssue) => void
}) {
  const { t } = useTranslation('skills')
  return (
    <div
      role="alert"
      className={cn(
        'mt-4 rounded-md border px-4 py-3 text-sm',
        blocking
          ? 'border-[color-mix(in_srgb,var(--color-danger-text)_20%,transparent)] bg-danger-soft'
          : 'border-[color-mix(in_srgb,var(--color-warning-text)_20%,transparent)] bg-warning-soft',
      )}
    >
      <p className="font-semibold">{blocking ? t('issues.blocking') : t('issues.warnings')}</p>
      <ul className="mt-1.5 grid gap-1">
        {issues.map((issue) => (
          <li key={`${issue.code}:${issue.path ?? ''}`} className="flex items-start gap-2">
            <TriangleAlert
              aria-hidden
              className={cn(
                iconSm,
                'mt-0.5 shrink-0',
                issue.severity === 'error' ? 'text-danger-text' : 'text-warning-text',
              )}
            />
            <button
              type="button"
              className="text-left underline-offset-2 hover:underline"
              onClick={() => onGo(issue)}
            >
              {t(`issues.${issue.code.replace('.', '_')}` as 'issues.name_missing', {
                path: issue.path ?? '',
              })}
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}

function InstructionsForm({
  draft,
  editable,
  issues,
  onChange,
}: {
  draft: DraftState
  editable: boolean
  issues: SkillIssue[] | null
  onChange: (patch: Partial<DraftState>) => void
}) {
  const { t } = useTranslation('skills')
  const error = (prefix: string) => {
    const issue = issues?.find((item) => item.code.startsWith(prefix) && item.severity === 'error')
    return issue ? t(`issues.${issue.code.replace('.', '_')}` as 'issues.name_missing') : undefined
  }
  const length = draft.description.length
  return (
    <div className="grid gap-5">
      <FormField id="skill-name" label={t('editor.name')} error={error('name')}>
        <Input
          value={draft.name}
          readOnly={!editable}
          maxLength={120}
          onChange={(event) => onChange({ name: event.target.value })}
        />
      </FormField>
      <FormField
        id="skill-description"
        label={t('editor.description')}
        error={error('description')}
        help={t('editor.descriptionHelp')}
      >
        <Textarea
          rows={3}
          value={draft.description}
          readOnly={!editable}
          placeholder={t('editor.descriptionPlaceholder')}
          onChange={(event) => onChange({ description: event.target.value })}
        />
      </FormField>
      <p
        className={cn(
          '-mt-3 text-right text-xs tabular-nums',
          length > DESCRIPTION_LIMIT ? 'text-danger-text' : 'text-fg-subtle',
        )}
      >
        {t('editor.limit', { count: length, limit: DESCRIPTION_LIMIT })}
      </p>
      <div className="grid gap-1.5">
        <label htmlFor="skill-body" className="flex items-baseline gap-2 text-sm font-semibold">
          {t('editor.body')}
          <code className="font-mono text-xs font-normal text-fg-subtle">{SKILL_FILE}</code>
        </label>
        <Textarea
          id="skill-body"
          rows={18}
          spellCheck={false}
          value={draft.body}
          readOnly={!editable}
          placeholder={t('editor.bodyPlaceholder')}
          className="font-mono text-[0.8125rem] leading-relaxed"
          onChange={(event) => onChange({ body: event.target.value })}
        />
        <p className="text-xs text-fg-subtle">{t('editor.bodyHelp')}</p>
      </div>
    </div>
  )
}

function FileForm({
  path,
  content,
  image,
  script,
  hints,
  mentioned,
  editable,
  onChange,
  onRemove,
}: {
  path: string
  content: string
  image: boolean
  script: boolean
  hints: Skill['file_changes'][number]['hints']
  mentioned: boolean
  editable: boolean
  onChange: (content: string) => void
  onRemove: () => void
}) {
  const { t } = useTranslation('skills')
  const [confirming, setConfirming] = useState(false)
  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <FileGlyph script={script} />
        <h2 className="min-w-0 flex-1 truncate font-mono text-sm font-semibold">{path}</h2>
        {editable ? (
          confirming ? (
            <span className="flex items-center gap-2 text-sm">
              {t('editor.removeConfirm')}
              <Button size="sm" variant="destructive" onClick={onRemove}>
                {t('editor.remove')}
              </Button>
              <Button size="sm" onClick={() => setConfirming(false)}>
                {t('actions.cancel')}
              </Button>
            </span>
          ) : (
            <IconButton
              variant="ghost"
              size="sm"
              label={t('editor.removeFile', { path })}
              icon={<Trash2 aria-hidden />}
              onClick={() => setConfirming(true)}
            />
          )
        ) : null}
      </div>
      {script ? (
        <div className="rounded-md border border-[color-mix(in_srgb,var(--color-accent)_40%,transparent)] bg-accent-soft px-4 py-3 text-sm">
          <p className="font-semibold text-accent-text">{t('editor.scriptTitle')}</p>
          <p className="mt-1 text-fg-muted">{t('editor.scriptBody')}</p>
          {hints.length ? (
            <ul className="mt-2 grid gap-0.5 text-xs text-fg-muted">
              {hints.map((hint) => (
                <li key={`${hint.kind}:${hint.line}`}>
                  {t(`hints.${hint.kind}.yes`)}{' '}
                  <span className="text-fg-subtle">
                    {t('hints.at', { line: hint.line, match: hint.match })}
                  </span>
                </li>
              ))}
              <li className="text-fg-subtle">{t('hints.notGuarantee')}</li>
            </ul>
          ) : null}
          {!mentioned ? (
            <p className="mt-2 text-warning-text">{t('issues.script_not_mentioned', { path })}</p>
          ) : null}
        </div>
      ) : null}
      {image ? (
        <div className="flex items-center gap-3">
          <img
            src={content}
            alt={path}
            className="max-h-40 max-w-40 rounded-xs border border-border bg-subtle object-contain"
          />
          <span className="text-sm text-fg-muted">
            {t('file.image', { kb: Math.max(1, Math.round(imageBytes(content) / 1024)) })}
          </span>
        </div>
      ) : (
        <Textarea
          id="skill-file"
          aria-label={t('editor.fileContent', { path })}
          rows={22}
          spellCheck={false}
          value={content}
          readOnly={!editable}
          className="font-mono text-[0.8125rem] leading-relaxed"
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </div>
  )
}

const IMAGE_MIME: Record<string, string> = {
  png: 'image/png',
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
  gif: 'image/gif',
  webp: 'image/webp',
}

/** The mime type of an image by its extension, which the server checks the data URI against. */
function imageMime(name: string): string | null {
  return IMAGE_MIME[name.split('.').pop()?.toLowerCase() ?? ''] ?? null
}

/** The decoded size of a base64 data URI. */
function imageBytes(uri: string): number {
  const data = uri.slice(uri.indexOf(',') + 1)
  return Math.floor((data.length * 3) / 4) - (data.endsWith('==') ? 2 : data.endsWith('=') ? 1 : 0)
}

function AddFileDialog({
  taken,
  onClose,
  onAdd,
}: {
  taken: string[]
  onClose: () => void
  onAdd: (path: string, content: string, image: boolean) => void
}) {
  const { t } = useTranslation('skills')
  const [path, setPath] = useState('')
  const [content, setContent] = useState('')
  const [image, setImage] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [picked, setPicked] = useState<string | null>(null)
  const picker = useRef<HTMLInputElement>(null)
  const clean = path.trim()
  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent>
        <form
          onSubmit={(event) => {
            event.preventDefault()
            if (!validPath(clean)) setProblem(t('addFile.invalid'))
            else if (taken.some((item) => item.toLowerCase() === clean.toLowerCase())) {
              setProblem(t('addFile.taken'))
            } else onAdd(clean, content, image && imageMime(clean) !== null)
          }}
        >
          <DialogHeader title={t('addFile.title')} />
          <DialogBody className="grid gap-4">
            <DialogDescription>{t('addFile.lead')}</DialogDescription>
            <FormField label={t('addFile.path')} help={t('addFile.pathHelp')} error={problem}>
              <Input
                autoFocus
                value={path}
                className="font-mono"
                placeholder="scripts/check.py"
                onChange={(event) => {
                  setPath(event.target.value)
                  setProblem(null)
                }}
              />
            </FormField>
            <FormField label={t('addFile.upload')} optional>
              <span className="flex min-w-0 items-center gap-3">
                <input
                  ref={picker}
                  type="file"
                  // Reached through the button: no hidden stop for the keyboard.
                  tabIndex={-1}
                  className="sr-only"
                  aria-label={t('addFile.choose')}
                  onChange={(event) => {
                    const file = event.target.files?.[0]
                    if (!file) return
                    const mime = imageMime(file.name)
                    const read = mime
                      ? new Promise<string>((resolve, reject) => {
                          const reader = new FileReader()
                          reader.onload = () =>
                            resolve(
                              `data:${mime};base64,${String(reader.result).slice(String(reader.result).indexOf(',') + 1)}`,
                            )
                          reader.onerror = () => reject(reader.error)
                          reader.readAsDataURL(file)
                        })
                      : file.text()
                    void read.then((text) => {
                      setContent(text)
                      setImage(mime !== null)
                      setPicked(file.name)
                      if (!path.trim()) setPath(file.name)
                    })
                  }}
                />
                <Button type="button" size="sm" onClick={() => picker.current?.click()}>
                  <FileUp aria-hidden />
                  {picked ? t('addFile.chooseAnother') : t('addFile.choose')}
                </Button>
                {picked ? (
                  <span className="min-w-0 truncate font-mono text-sm text-fg-subtle">
                    {picked}
                  </span>
                ) : null}
              </span>
            </FormField>
            {looksLikeScript(clean, content) && clean ? (
              <p className="text-sm text-accent-text">{t('addFile.script')}</p>
            ) : null}
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button">{t('actions.cancel')}</Button>
            </DialogClose>
            <Button type="submit" variant="primary">
              {t('addFile.submit')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function ProposeDialog({
  skill,
  prepare,
  warnings,
  newer,
  onClose,
  onDone,
  errorText,
}: {
  skill: Skill
  prepare: () => Promise<number | null>
  warnings: SkillIssue[]
  newer: number | null
  onClose: () => void
  onDone: () => void
  errorText: (error: unknown) => string
}) {
  const { t } = useTranslation('skills')
  const [note, setNote] = useState('')
  const propose = usePropose(skill.id)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<unknown>(null)
  // Gone before the answer came, by a link elsewhere: the answer does not take the person back.
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])
  // Scripts the proposed version will run: a deleted one is an ordinary change.
  const scripts = skill.file_changes.filter(
    (item) => item.status !== 'unchanged' && runs(item),
  ).length
  return (
    <Dialog open onOpenChange={(open) => (open || busy ? undefined : onClose())}>
      <DialogContent className="w-130">
        <form
          onSubmit={(event) => {
            event.preventDefault()
            setBusy(true)
            setFailure(null)
            prepare()
              .then(async (expected) => {
                if (expected === null) return
                await propose.mutateAsync({ expected_revision: expected, note })
                if (alive.current) onDone()
              })
              .catch(setFailure)
              .finally(() => setBusy(false))
          }}
        >
          <DialogHeader
            title={
              skill.open_proposal
                ? t('propose.reviseTitle', { number: skill.open_proposal.number })
                : t('propose.title')
            }
          />
          <DialogBody className="grid gap-4">
            <DialogDescription>{t('propose.lead')}</DialogDescription>
            {scripts > 0 ? (
              <p className="rounded-md bg-accent-soft px-3 py-2 text-sm text-accent-text">
                {t('propose.scripts', { count: scripts })}
              </p>
            ) : null}
            {newer !== null ? (
              <p
                role="alert"
                className="rounded-md bg-warning-soft px-3 py-2 text-sm text-warning-text"
              >
                {t('propose.newer', { revision: newer })}
              </p>
            ) : null}
            {warnings.length ? (
              <ul className="grid gap-1 text-sm text-warning-text">
                {warnings.map((issue) => (
                  <li key={`${issue.code}:${issue.path ?? ''}`}>
                    {t(`issues.${issue.code.replace('.', '_')}` as 'issues.name_missing', {
                      path: issue.path ?? '',
                    })}
                  </li>
                ))}
              </ul>
            ) : null}
            <FormField label={t('propose.note')} help={t('propose.noteHelp')} optional>
              <Textarea
                rows={3}
                value={note}
                maxLength={4000}
                onChange={(event) => setNote(event.target.value)}
              />
            </FormField>
            {failure ? <FormAlert>{errorText(failure)}</FormAlert> : null}
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" disabled={busy}>
                {t('actions.cancel')}
              </Button>
            </DialogClose>
            <Button type="submit" variant="primary" loading={busy}>
              {t('propose.submit')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
