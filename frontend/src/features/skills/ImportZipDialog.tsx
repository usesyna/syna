import { FileArchive } from 'lucide-react'
import { useRef, useState } from 'react'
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
import { FormField } from '@/components/ui/FormField'
import { useToast } from '@/lib/toast'
import type { Skill } from './api'
import { useImportDraft, useImportSkill } from './api'
import { useSkillError } from './parts'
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
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  workspace: Workspace
  project: Project
  skill?: Skill
}) {
  const { t } = useTranslation('skills')
  const navigate = useNavigate()
  const toast = useToast()
  const skillError = useSkillError()
  const problemText = useProblemText()
  const picker = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [missing, setMissing] = useState(false)
  const create = useImportSkill(project.id)
  const replace = useImportDraft(skill?.id ?? '')
  const sending = skill ? replace : create
  const problems = zipProblems(sending.error)

  const close = (next: boolean) => {
    onOpenChange(next)
    if (!next) {
      setFile(null)
      setMissing(false)
      create.reset()
      replace.reset()
    }
  }

  const submit = () => {
    if (!file) {
      setMissing(true)
      return
    }
    if (skill) {
      replace.mutate(
        { file, expectedRevision: skill.draft_revision },
        {
          onSuccess: () => {
            toast({ title: t('import.doneVersion') })
            close(false)
          },
        },
      )
    } else {
      create.mutate(file, {
        onSuccess: (created) => {
          toast({ title: t('import.done', { name: created.name }) })
          close(false)
          navigate(skillPaths.skill(workspace.slug, project.slug, created.id))
        },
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
          <DialogBody className="grid gap-4">
            <DialogDescription>
              {skill ? t('import.leadVersion') : t('import.lead')}
            </DialogDescription>
            <FormField
              label={t('import.file')}
              help={t('import.limits')}
              error={missing ? t('import.none') : undefined}
            >
              <span className="flex min-w-0 items-center gap-3">
                <input
                  ref={picker}
                  type="file"
                  accept=".zip,application/zip"
                  // Reached through the button: no hidden stop for the keyboard.
                  tabIndex={-1}
                  className="sr-only"
                  aria-label={t('import.file')}
                  onChange={(event) => {
                    const chosen = event.target.files?.[0]
                    event.target.value = ''
                    if (!chosen) return
                    setFile(chosen)
                    setMissing(false)
                    sending.reset()
                  }}
                />
                <Button type="button" size="sm" onClick={() => picker.current?.click()}>
                  <FileArchive aria-hidden />
                  {file ? t('import.chooseAnother') : t('import.choose')}
                </Button>
                {file ? (
                  <span className="min-w-0 truncate font-mono text-sm text-fg-subtle">
                    {file.name}
                  </span>
                ) : null}
              </span>
            </FormField>
            {problems ? (
              <FormAlert>
                <p className="font-semibold">{t('import.invalid')}</p>
                <ul aria-label={t('import.problemsLabel')} className="mt-1.5 grid gap-1">
                  {problems.map((problem, index) => (
                    <li key={`${problem.code}-${problem.path ?? ''}-${index}`}>
                      {problem.path ? (
                        <code className="mr-1.5 font-mono text-xs">{problem.path}</code>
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
