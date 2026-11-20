import { describe, expect, it } from 'vitest'
import { CLUSTER_LIMIT, OVERVIEW_CEILING, overviewLimit } from './api'

describe('overviewLimit', () => {
  it('asks the cluster view for a few nodes, only to count the bridges', () => {
    expect(overviewLimit('')).toBe(CLUSTER_LIMIT)
    expect(CLUSTER_LIMIT).toBeLessThan(OVERVIEW_CEILING)
  })

  it('asks the graph of a project for the whole of it up to the ceiling', () => {
    expect(overviewLimit('project-1')).toBe(OVERVIEW_CEILING)
  })
})
