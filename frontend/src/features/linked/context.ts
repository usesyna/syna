import { useOutletContext } from 'react-router'
import type { LinkedServer } from './api'

/** The server on screen, for the pages inside `LinkedLayout`. */
export const useServer = () => useOutletContext<LinkedServer>()
