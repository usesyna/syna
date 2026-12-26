import { expect, it } from 'vitest'
import { hostsIn, wrongHost } from './hosts'

it('takes names or whole addresses, once each', () => {
  expect(hostsIn('Syna.example.org\n https://team.example.com/w/lab \n\nsyna.example.org')).toEqual(
    ['syna.example.org', 'team.example.com'],
  )
})

it('finds what is not the name of a server', () => {
  expect(wrongHost(['syna.example.org', '10.0.0.4'])).toBeUndefined()
  for (const wrong of ['*.example.org', 'syna.example.org/w', 'a b'.replace(' ', '_'), '-x'])
    expect(wrongHost(['syna.example.org', wrong])).toBe(wrong)
})
