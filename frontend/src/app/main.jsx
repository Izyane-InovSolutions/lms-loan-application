import React from 'react'
import ReactDOM from 'react-dom/client'
import { QueryClientProvider } from '@tanstack/react-query'
import App from './App.jsx'
import { BrandingProvider } from '../shared/brand/BrandingProvider'
import './index.css'
import { installErrorReporting } from '../shared/lib/reportErrors'
import { createQueryClient } from '../shared/api/queryClient'

const queryClient = createQueryClient()

installErrorReporting()

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrandingProvider>
        <App />
      </BrandingProvider>
    </QueryClientProvider>
  </React.StrictMode>,
)
