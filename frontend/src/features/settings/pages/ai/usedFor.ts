export type UsedFor = 'answers' | 'jobs' | 'search' | 'fields' | 'other'

const FIELDS = ['database.fill', 'automation.fill_property']
const JOBS = ['automation', 'memory', 'home', 'messaging']

/** What a feature of the usage ledger is for, in the few families a person tells apart. */
export function usedFor(feature: string): UsedFor {
  if (FIELDS.includes(feature)) return 'fields'
  const [area = ''] = feature.split('.')
  if (area === 'ask' || area === 'chat') return 'answers'
  if (area === 'search') return 'search'
  return JOBS.includes(area) ? 'jobs' : 'other'
}
