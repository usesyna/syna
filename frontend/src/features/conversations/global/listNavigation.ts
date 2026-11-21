export function moveMessageSelection(ids: string[], selected: string | null, direction: 1 | -1) {
  if (!ids.length) return null
  const current = selected ? ids.indexOf(selected) : -1
  if (current < 0) return direction === 1 ? ids[0]! : ids.at(-1)!
  return ids[Math.max(0, Math.min(current + direction, ids.length - 1))]!
}
