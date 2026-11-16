import { createBrowserRouter } from 'react-router'
import { LoginPage } from '@/features/auth/LoginPage'
import { HomePage } from '@/features/home/HomePage'

// Add new routes here: one entry per page, pages live in src/features/<feature>/.
export const routes = [
  { path: '/login', element: <LoginPage /> },
  { path: '/', element: <HomePage /> },
]

export const router = createBrowserRouter(routes)
