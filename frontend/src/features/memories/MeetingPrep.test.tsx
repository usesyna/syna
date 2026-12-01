import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@/i18n'
import { MeetingPrep } from './MeetingPrep'
import { isCalendarEvent, meetingTime } from './prep'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const meeting = {
  item_id: 'kickoff',
  kind: 'source',
  title: 'Kickoff with Client',
  page_id: null,
  source_type: 'transcripts',
  item_type: 'transcript',
  occurred_at: '2026-11-20T10:00:00Z',
  snippet: null,
}

const PREP = {
  start: '2026-12-02T09:00:00Z',
  end: '2026-12-02T09:30:00Z',
  all_day: false,
  location: 'Room 1',
  conference: 'https://meet.google.com/abc-defg-hij',
  links: [],
  attendees: [
    {
      name: 'Grace Hopper',
      email: 'grace@client.example',
      user_id: null,
      response: 'tentative',
      organizer: false,
      facts: [
        {
          ...meeting,
          item_id: 'fact-1',
          kind: 'fact',
          title: null,
          item_type: 'fact',
          source_type: 'manual',
          snippet: 'Grace Hopper leads procurement at Client.',
        },
      ],
    },
    {
      name: null,
      email: 'vera@acme.example',
      user_id: 'vera',
      response: 'needsAction',
      organizer: true,
      facts: [],
    },
  ],
  facts: [],
  related: [{ ...meeting, item_id: 'note', title: 'Renewal pricing', item_type: 'note' }],
  previous_meetings: [meeting],
  open_actions: [{ text: 'Send the pricing sheet', owner_name: 'Grace Hopper', meeting }],
}

function show(prep: object) {
  const asked: string[] = []
  vi.stubGlobal('fetch', async (request: Request) => {
    asked.push(new URL(request.url).pathname)
    return Response.json(prep)
  })
  const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queries}>
      <MemoryRouter>
        <MeetingPrep itemId="event" hrefFor={(id) => `/m/${id}`} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return asked
}

describe('MeetingPrep', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en')
  })

  it('shows who comes and what is known, each entry linking to its source', async () => {
    const asked = show(PREP)
    expect(await screen.findByText('Who is coming')).toBeVisible()
    expect(asked).toEqual(['/api/v1/memory/items/event/prep'])
    expect(screen.getByRole('link', { name: 'Join the call' })).toHaveAttribute(
      'href',
      'https://meet.google.com/abc-defg-hij',
    )
    expect(screen.getByText('maybe')).toBeVisible()
    expect(screen.getByText('organizer · no answer yet')).toBeVisible()
    expect(screen.getByText('Nothing in your memory about them yet.')).toBeVisible()
    const fact = screen.getByRole('link', { name: /Grace Hopper leads procurement/ })
    expect(fact).toHaveAttribute('href', '/m/fact-1')
    expect(screen.getByText('Send the pricing sheet')).toBeVisible()
    expect(screen.getByRole('link', { name: 'from Kickoff with Client' })).toHaveAttribute(
      'href',
      '/m/kickoff',
    )
    const previous = screen.getByText('Previous meetings with them').parentElement!
    expect(within(previous).getByRole('link', { name: /Kickoff with Client/ })).toBeVisible()
    expect(screen.getByRole('link', { name: /Renewal pricing/ })).toHaveAttribute('href', '/m/note')
    expect(screen.getByText(/Gathered from what you can open/)).toBeVisible()
  })

  it('says when nothing is known yet', async () => {
    show({
      ...PREP,
      attendees: [],
      related: [],
      previous_meetings: [],
      open_actions: [],
      conference: null,
    })
    expect(await screen.findByText(/Nothing in your memory about this meeting yet/)).toBeVisible()
    expect(screen.queryByText('Who is coming')).toBeNull()
    expect(screen.queryByRole('link', { name: 'Join the call' })).toBeNull()
  })
})

describe('meeting helpers', () => {
  it('knows the events of a calendar', () => {
    const event = { kind: 'source', item_type: 'event', source_type: 'google_calendar' }
    expect(isCalendarEvent(event)).toBe(true)
    expect(isCalendarEvent({ ...event, source_type: 'webhook' })).toBe(false)
    expect(isCalendarEvent({ ...event, item_type: 'transcript' })).toBe(false)
  })

  it('names the day of an all-day meeting without a time', () => {
    expect(meetingTime({ start: '2026-12-03', end: '2026-12-04', all_day: true }, 'en')).toBe(
      'Thursday, December 3, 2026',
    )
    expect(meetingTime({ start: null, end: null, all_day: false }, 'en')).toBeNull()
  })
})
