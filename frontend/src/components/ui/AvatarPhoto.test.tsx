import { act, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Avatar } from './Avatar'
import { rememberPhotos } from './photos'

function photoOf(container: HTMLElement) {
  return container.querySelector('img')
}

describe('Avatar with a photo', () => {
  it('draws the photo known for the person over the initials, once it has loaded', () => {
    rememberPhotos([{ user_id: 'ada', avatar_url: '/api/v1/users/ada/avatar?v=1' }])
    const { container } = render(<Avatar name="Ada Lovelace" userId="ada" />)
    const image = photoOf(container)!
    expect(image).toHaveAttribute('src', '/api/v1/users/ada/avatar?v=1')
    expect(image).toHaveAttribute('alt', '')
    expect(image).toHaveAttribute('loading', 'lazy')
    expect(image).toHaveAttribute('width', '24')
    // The name stays on the avatar for assistive technology; the initials until it loads.
    expect(screen.getByRole('img', { name: 'Ada Lovelace' })).toHaveTextContent('AL')
    fireEvent.load(image)
    expect(screen.getByRole('img', { name: 'Ada Lovelace' })).not.toHaveTextContent('AL')
  })

  it('keeps the initials when the photo cannot be loaded', () => {
    rememberPhotos([{ user_id: 'grace', avatar_url: '/api/v1/users/grace/avatar?v=2' }])
    const { container } = render(<Avatar name="Grace Hopper" userId="grace" decorative />)
    fireEvent.error(photoOf(container)!)
    expect(photoOf(container)).toBeNull()
    expect(container).toHaveTextContent('GH')
  })

  it('follows a new photo, and its removal, without being drawn again by its parent', () => {
    rememberPhotos([{ user_id: 'alan', avatar_url: null }])
    const { container } = render(<Avatar name="Alan Turing" userId="alan" />)
    expect(photoOf(container)).toBeNull()
    act(() => rememberPhotos([{ user_id: 'alan', avatar_url: '/api/v1/users/alan/avatar?v=3' }]))
    expect(photoOf(container)).toHaveAttribute('src', '/api/v1/users/alan/avatar?v=3')
    act(() => rememberPhotos([{ user_id: 'alan', avatar_url: null }]))
    expect(photoOf(container)).toBeNull()
  })

  it('never draws a photo on a square: projects and workspaces are not people', () => {
    rememberPhotos([{ user_id: 'p1', avatar_url: '/api/v1/users/p1/avatar?v=1' }])
    const { container } = render(<Avatar name="Roadmap" userId="p1" shape="square" />)
    expect(photoOf(container)).toBeNull()
  })
})
