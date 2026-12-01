import { useTranslation } from 'react-i18next'
import { ContradictionsPage } from '@/features/review/ContradictionsPage'
import { HealthNav } from './HealthFrame'

/** Facts that disagree, open and decided, as a part of knowledge health. */
export function ContradictionsHealthPage() {
  const { t } = useTranslation('health')
  return <ContradictionsPage nav={<HealthNav />} section={t('title')} />
}
