import { expect, it } from 'vitest'
import { clock, peaksOf } from './waveform'

it('draws the loudest part full and silence flat', () => {
  const samples = new Float32Array(400).map((_, at) => (at < 100 ? 0 : at < 200 ? 0.8 : 0.2))
  const [silent, loud, quiet] = peaksOf(samples, 4)
  expect(silent).toBe(0)
  expect(loud).toBeCloseTo(1)
  expect(quiet).toBeCloseTo(0.5)
  expect(peaksOf(new Float32Array(400), 4)).toEqual([0, 0, 0, 0])
  expect(peaksOf(new Float32Array(2), 4)).toEqual([])
})

it('writes the time as minutes and seconds', () => {
  expect(clock(7.9)).toBe('0:07')
  expect(clock(750)).toBe('12:30')
})
