import { QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import { App } from './App'
import { criarQueryClient } from './queryClient'
import './styles.css'

const container = document.getElementById('root')

// Falhar alto e cedo: sem o elemento raiz não há o que renderizar, e um erro
// silencioso aqui aparece como página em branco sem causa aparente.
if (!container) {
  throw new Error('Elemento #root não encontrado em index.html')
}

createRoot(container).render(
  <StrictMode>
    <QueryClientProvider client={criarQueryClient()}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
)
