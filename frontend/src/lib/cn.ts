import { clsx } from 'clsx'
import type { ClassValue } from 'clsx'
import { extendTailwindMerge } from 'tailwind-merge'

// Teach tailwind-merge the custom token scales so it resolves conflicts between them.
const merge = extendTailwindMerge({
  extend: {
    classGroups: {
      'font-size': [{ text: ['2xs', 'xs', 'sm', 'md', 'lg', 'xl', '2xl', '3xl', '4xl'] }],
      'font-weight': [{ font: ['regular', 'medium', 'semibold', 'bold'] }],
      shadow: [
        {
          shadow: [
            'control',
            'pop',
            'dialog',
            'sheet',
            'glass-1',
            'glass-2',
            'glass-3',
            'focus',
            'bar',
            'lifted',
            'button',
            'tooltip',
          ],
        },
      ],
    },
  },
})

export function cn(...inputs: ClassValue[]): string {
  return merge(clsx(inputs))
}
