/** The points nearer than `distance` pixels to the first of a group, together. */
export function groupPoints<P extends { x: number; y: number }>(
  points: P[],
  distance: number,
): P[][] {
  const cells = new Map<string, P[][]>()
  const groups: P[][] = []
  for (const point of points) {
    const [column, line] = [Math.floor(point.x / distance), Math.floor(point.y / distance)]
    let home: P[] | undefined
    for (let dx = -1; dx <= 1 && !home; dx++)
      for (let dy = -1; dy <= 1 && !home; dy++)
        home = cells
          .get(`${column + dx}:${line + dy}`)
          ?.find(([first]) => Math.hypot(first!.x - point.x, first!.y - point.y) < distance)
    if (home) {
      home.push(point)
      continue
    }
    const group = [point]
    groups.push(group)
    const cell = `${column}:${line}`
    cells.set(cell, [...(cells.get(cell) ?? []), group])
  }
  return groups
}
