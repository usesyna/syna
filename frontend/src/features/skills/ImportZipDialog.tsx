import { FileArchive } from 'lucide-react'
import { useContext, useRef, useState } from 'react'
import type { RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { ApiError } from '@/api/client'
import type { Project, Workspace } from '@/api/hooks'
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
import { FormField, useFieldControl } from '@/components/ui/FormField'
import { ProjectRefusal } from '@/features/projects/scope'
import { useToast } from '@/lib/toast'
import type { Skill } from './api'
import { useImportDraft, useImportSkill } from './api'
import { refused, useSkillError } from './parts'
import { skillPaths } from './paths'

/** A problem of a refused zip, as the server lists it in `params.errors`. */
export interface ZipProblem {
  code: string
  detail: string
  path: string | null
}

/** Every problem of a zip the server refused, or null for any other error. */
export function zipProblems(error: unknown): ZipProblem[] | null {
  if (!(error instanceof ApiError) || error.code !== 'skill.import_invalid') return null
  const listed = error.params.errors
  return Array.isArray(listed) ? (listed as ZipProblem[]) : []
}

/** A sentence for a problem: its own if it is about the archive, the editor's if it is a
 * limit of a skill, the server's English one for a code not known here. */
function useProblemText() {
  const { t, i18n } = useTranslation('skills')
  return (problem: ZipProblem) => {
    const key = problem.code.replace('.', '_')
    for (const scope of ['import.problems', 'errors']) {
      if (i18n.exists(`${scope}.${key}`, { ns: 'skills' })) {
        return t(`${scope}.${key}` as 'import.problems.skill_archive_invalid')
      }
    }
    return problem.detail
  }
}

/**
 * Imports a zip in the Agent Skills format: as a new skill of the project, or, given the
 * skill, as the new draft of it. Either way a draft for another admin to approve; a refused
 * zip lists every problem, each with the path it is about.
 */
export function ImportZipDialog({
  open,
  onOpenChange,
  workspace,
  project,
  skill,
  onGone,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  workspace: Workspace
  project: Project
  skill?: Skill
  /** The skill can no longer be read: it gives way to not found as a whole. */
  onGone?: () => void
}) {
  const { t } = useTranslation('skills')
  const navigate = useNavigate()
  const toast = useToast()
  const notifySkipped = (skipped: string[]) => {
    if (skipped.length) toast({ title: t('import.skipped', { paths: skipped.join(', ') }) })
  }
  const skillError = useSkillError()
  const problemText = useProblemText()
  const picker = useRef<HTMLInputElement>(null)
  const chooser = useRef<HTMLButtonElement>(null)
  // Set as the import is sent, before any render: a second submit in between sends nothing.
  const inFlight = useRef(false)
  const refuseProject = useContext(ProjectRefusal)
  const [file, setFile] = useState<File | null>(null)
  const [missing, setMissing] = useState(false)
  const create = useImportSkill(project.id)
  const replace = useImportDraft(skill?.id ?? '')
  const sending = skill ? replace : create
  const problems = zipProblems(sending.error)

  const close = (next: boolean) => {
    // An import on its way finishes in the dialog: once sent, it is not sent twice.
    if (!next && (inFlight.current || sending.isPending)) return
    onOpenChange(next)
    if (!next) {
      setFile(null)
      setMissing(false)
      create.reset()
      replace.reset()
    }
  }

  // Refused or not found: access went away since the page was opened, and the skill or the
  // project gives way to not found as a whole.
  const onError = (error: unknown) => {
    if (!refused(error)) return
    onOpenChange(false)
    if (skill) onGone?.()
    else refuseProject?.()
  }

  const submit = () => {
    if (inFlight.current || sending.isPending) return
    if (!file) {
      setMissing(true)
      chooser.current?.focus()
      return
    }
    inFlight.current = true
    const onSettled = () => {
      inFlight.current = false
    }
    if (skill) {
      replace.mutate(
        { file, expectedRevision: skill.draft_revision },
        {
          onSuccess: (imported) => {
            onOpenChange(false)
            setFile(null)
            replace.reset()
            toast({ title: t('import.doneVersion') })
            notifySkipped(imported.skipped)
          },
          onError,
          onSettled,
        },
      )
    } else {
      create.mutate(file, {
        onSuccess: (created) => {
          onOpenChange(false)
          setFile(null)
          create.reset()
          toast({ title: t('import.done', { name: created.name }) })
          notifySkipped(created.skipped)
          navigate(skillPaths.skill(workspace.slug, project.slug, created.id))
        },
        onError,
        onSettled,
      })
    }
  }

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="w-130">
        <form
          onSubmit={(event) => {
            event.preventDefault()
            submit()
          }}
        >
          <DialogHeader title={skill ? t('import.titleVersion') : t('import.title')} />
          <DialogBody className="grid max-h-[65vh] gap-4 overflow-y-auto">
            <DialogDescription>
              {skill ? t('import.leadVersion') : t('import.lead')}
            </DialogDescription>
            <FormField
              label={t('import.file')}
              help={t('import.limits')}
              error={missing ? t('import.none') : undefined}
            >
              <ZipPicker
                input={picker}
                button={chooser}
                file={file}
                disabled={sending.isPending}
                onChoose={(chosen) => {
                  setFile(chosen)
                  setMissing(false)
                  sending.reset()
                }}
              />
            </FormField>
            {problems ? (
              <FormAlert>
                <p className="font-semibold">{t('import.invalid')}</p>
                <ul aria-label={t('import.problemsLabel')} className="mt-1.5 grid gap-1">
                  {problems.map((problem, index) => (
                    <li key={`${problem.code}-${problem.path ?? ''}-${index}`}>
                      {problem.path ? (
                        <code className="mr-1.5 font-mono text-xs break-all">{problem.path}</code>
                      ) : null}
                      {problemText(problem)}
                    </li>
                  ))}
                </ul>
              </FormAlert>
            ) : sending.error ? (
              <FormAlert>{skillError(sending.error)}</FormAlert>
            ) : null}
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button">{t('actions.cancel')}</Button>
            </DialogClose>
            <Button type="submit" variant="primary" loading={sending.isPending}>
              {t('import.submit')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** The file input, labelled by its field, and the button that opens it. */
function ZipPicker({
  input,
  button,
  file,
  disabled,
  onChoose,
}: {
  input: RefObject<HTMLInputElement | null>
  button: RefObject<HTMLButtonElement | null>
  file: File | null
  disabled: boolean
  onChoose: (file: File) => void
}) {
  const { t } = useTranslation('skills')
  const control = useFieldControl()
  const described = {
    'aria-describedby': control?.['aria-describedby'],
    'aria-invalid': control?.['aria-invalid'],
  }
  return (
    <span className="flex min-w-0 items-center gap-3">
      <input
        ref={input}
        id={control?.id}
        {...described}
        type="file"
        accept=".zip,application/zip"
        // Reached through the button: no hidden stop for the keyboard.
        tabIndex={-1}
        className="sr-only"
        disabled={disabled}
        onChange={(event) => {
          const chosen = event.target.files?.[0]
          event.target.value = ''
          if (chosen) onChoose(chosen)
        }}
      />
      <Button
        ref={button}
        type="button"
        size="sm"
        disabled={disabled}
        {...described}
        onClick={() => input.current?.click()}
      >
        <FileArchive aria-hidden />
        {file ? t('import.chooseAnother') : t('import.choose')}
      </Button>
      {file ? (
        <span className="min-w-0 truncate font-mono text-sm text-fg-subtle">{file.name}</span>
      ) : null}
    </span>
  )
}
