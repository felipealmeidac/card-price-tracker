/**
 * Testes da tela de histórico.
 *
 * O gráfico é SVG e o jsdom não mede layout, então o que se verifica aqui é o
 * que existe como texto: a legenda com uma entrada por mercado, as estatísticas
 * do período, o seletor, e a recusa de desenhar com menos de dois pontos. A
 * aparência do traçado é verificada na task 17, com navegador de verdade.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { HistoryView } from '../src/views/HistoryView'

vi.mock('../src/api/client', () => ({ obterHistorico: vi.fn() }))

const { obterHistorico } = await import('../src/api/client')

const COM_DUAS_SERIES = {
  days: 90,
  series: [
    {
      market: 'cardmarket',
      points: [
        { collected_at: '2026-08-10T12:00:00Z', amount_brl: '18.00' },
        { collected_at: '2026-08-15T12:00:00Z', amount_brl: '17.00' },
      ],
    },
    {
      market: 'tcgplayer',
      points: [
        { collected_at: '2026-08-10T12:00:00Z', amount_brl: '10.00' },
        { collected_at: '2026-08-15T12:00:00Z', amount_brl: '12.00' },
      ],
    },
  ],
  stats: { min: '10.00', max: '18.00', latest: '12.00' },
  insufficient: false,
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
      <HistoryView printId={7} />
    </Envolvido>,
  )
}

beforeEach(() => {
  vi.mocked(obterHistorico).mockResolvedValue(COM_DUAS_SERIES as never)
})

describe('HistoryView', () => {
  it('usa 90 dias como período padrão', async () => {
    montar()

    // R8.2.
    await screen.findByText(/cardmarket/i)
    expect(obterHistorico).toHaveBeenCalledWith(7, 90)
    expect(screen.getByLabelText(/período/i)).toHaveValue('90')
  })

  it('mostra uma entrada de legenda por mercado', async () => {
    montar()

    // R8.1: uma série por fonte — e a legenda é o que torna isso legível.
    const legenda = await screen.findByRole('list', { name: /séries/i })
    expect(legenda).toHaveTextContent('cardmarket')
    expect(legenda).toHaveTextContent('tcgplayer')
  })

  it('mostra mínimo, máximo e o mais recente do período', async () => {
    montar()

    // R8.4.
    expect(await screen.findByText(/R\$ 10,00/)).toBeInTheDocument()
    expect(screen.getByText(/R\$ 18,00/)).toBeInTheDocument()
    expect(screen.getByText(/R\$ 12,00/)).toBeInTheDocument()
  })

  it('troca o período e busca de novo', async () => {
    montar()
    await screen.findByText(/cardmarket/i)

    fireEvent.change(screen.getByLabelText(/período/i), {
      target: { value: '365' },
    })

    await vi.waitFor(() => {
      expect(obterHistorico).toHaveBeenCalledWith(7, 365)
    })
  })

  it('com histórico curto, explica em vez de desenhar um gráfico vazio', async () => {
    vi.mocked(obterHistorico).mockResolvedValue({
      days: 90,
      series: [],
      stats: null,
      insufficient: true,
    } as never)
    montar()

    // R8.3: um gráfico vazio pareceria "o preço não mudou", que é outra coisa.
    expect(
      await screen.findByText(/ainda não há histórico suficiente/i),
    ).toBeInTheDocument()
    expect(screen.queryByRole('list', { name: /séries/i })).not.toBeInTheDocument()
  })

  it('oferece os três períodos e nenhum outro', async () => {
    montar()
    await screen.findByText(/cardmarket/i)

    const opcoes = screen
      .getAllByRole('option')
      .map((cada) => (cada as HTMLOptionElement).value)
    expect(opcoes).toEqual(['30', '90', '365'])
  })
})
