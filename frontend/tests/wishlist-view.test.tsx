/**
 * Testes da tela de lista de desejos.
 *
 * A lista define o escopo da coleta diária — o que está nela é visitado, o resto
 * não. O estado vazio precisa dizer isso, senão a tela parece só uma lista de
 * favoritos sem consequência (R6.7).
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { WishlistView } from '../src/views/WishlistView'

vi.mock('../src/api/client', () => ({
  listarListaDeDesejos: vi.fn(),
  removerDaLista: vi.fn(),
}))

const { listarListaDeDesejos, removerDaLista } = await import(
  '../src/api/client'
)

function item(sobrescrever: Record<string, unknown> = {}) {
  return {
    print_id: 7,
    game: 'MTG',
    name_en: 'Lightning Bolt',
    name_pt: 'Raio',
    set_code: 'M10',
    set_name: 'Magic 2010',
    collector_number: '146',
    language: 'en',
    finish: 'normal',
    added_at: '2026-08-17T16:41:03Z',
    amount_brl: '10.00',
    market: 'tcgplayer',
    collected_at: '2026-08-17T16:41:03Z',
    collection_pending: false,
    ...sobrescrever,
  }
}

function Envolvido({ children }: { children: ReactNode }): ReactNode {
  const [cliente] = useState(
    () => new QueryClient({ defaultOptions: { queries: { retry: false } } }),
  )
  return <QueryClientProvider client={cliente}>{children}</QueryClientProvider>
}

function montar(): void {
  render(
    <Envolvido>
      <WishlistView aoSelecionar={() => {}} />
    </Envolvido>,
  )
}

beforeEach(() => {
  vi.mocked(listarListaDeDesejos).mockResolvedValue({ items: [item()] } as never)
  vi.mocked(removerDaLista).mockResolvedValue(undefined as never)
})

describe('WishlistView', () => {
  it('mostra cada carta com o preço mais recente e a loja', async () => {
    montar()

    // R6.6.
    const entrada = await screen.findByRole('listitem')
    expect(entrada).toHaveTextContent('Lightning Bolt')
    expect(entrada).toHaveTextContent('R$ 10,00')
    expect(entrada).toHaveTextContent('tcgplayer')
  })

  it('mostra "coletando" quando a primeira coleta está pendente', async () => {
    vi.mocked(listarListaDeDesejos).mockResolvedValue({
      items: [item({ amount_brl: null, market: null, collection_pending: true })],
    } as never)
    montar()

    // R6.3. Vem do backend, e não deduzido de "sem preço": esta última
    // continuaria verdadeira depois que a coleta falhasse.
    expect(await screen.findByText(/coletando/i)).toBeInTheDocument()
  })

  it('distingue "sem preço" de "coletando"', async () => {
    vi.mocked(listarListaDeDesejos).mockResolvedValue({
      items: [item({ amount_brl: null, market: null, collection_pending: false })],
    } as never)
    montar()

    await screen.findByRole('listitem')
    expect(screen.queryByText(/coletando/i)).not.toBeInTheDocument()
    expect(screen.getByText(/sem preço ainda/i)).toBeInTheDocument()
  })

  it('remove a carta pelo endpoint', async () => {
    montar()
    await screen.findByRole('listitem')

    fireEvent.click(screen.getByRole('button', { name: /parar de acompanhar/i }))

    expect(await screen.findByText(/deixou de ser acompanhada/i)).toBeInTheDocument()
    expect(removerDaLista).toHaveBeenCalledWith(7)
  })

  it('explica o vazio em vez de mostrar uma lista em branco', async () => {
    vi.mocked(listarListaDeDesejos).mockResolvedValue({ items: [] } as never)
    montar()

    // R6.7.
    expect(
      await screen.findByText(/são as cartas visitadas pela coleta diária/i),
    ).toBeInTheDocument()
  })

  it('leva a carta escolhida para quem montou a tela', async () => {
    const aoSelecionar = vi.fn()
    render(
      <Envolvido>
        <WishlistView aoSelecionar={aoSelecionar} />
      </Envolvido>,
    )
    await screen.findByRole('listitem')

    fireEvent.click(screen.getByRole('button', { name: /histórico/i }))

    expect(aoSelecionar).toHaveBeenCalledWith(7)
  })
})
