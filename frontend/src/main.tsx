import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { App } from './app'
import './style.css'

// Only the analysis limit (429) clears by itself. Other errors are shown at once.
const queries = new QueryClient({ defaultOptions: { queries: { staleTime: 15_000, refetchOnWindowFocus: false,
  retry: (attempts, error) => attempts < 10 && error.message.startsWith('429'), retryDelay: 1000 } } })
createRoot(document.getElementById('root')!).render(<StrictMode><QueryClientProvider client={queries}><App/></QueryClientProvider></StrictMode>)
