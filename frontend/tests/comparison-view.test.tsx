/**
 * Testes da tela de comparação.
 *
 * É a tela onde o princípio do projeto aparece: **nenhuma linha some.** Toda
 * ausência de preço tem nome próprio e ocupa espaço na tabela. Filtrar uma loja
 * sem preço devolveria exatamente o silêncio que o projeto existe para evitar —
 * o usuário concluiria que a carta não é vendida ali.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ComparisonView } from '../src/views/ComparisonView'

vi.mock('../src/api/client', () => ({
  obterComparacao: vi.fn(),
  adicionarNaLista: vi.fn(),
}))

const { obterComparacao, adicionarNaLista } = await import('../src/api/client')

function linha(sobrescrever: Record<string, unknown> = {}) {
  return {
    market: 'tcgplayer',
    provider: 'scryfall',
    kind: 'live',
    status: 'priced',
    amount: '2.00',
    currency: 'USD',
    amount_brl: '10.00',
    fx_rate: '5.0',
    fx_stale: false,
    collected_at: '2026-08-17T16:41:03Z',
    stale: false,
    listing_url: null,
    failure_reason: null,
    ...sobrescrever,
  }
}

function resposta(linhas: unknown[], extras: Record<string, unknown> = {}) {
  return {
    rows: linhas,
    fx: {
      rates: [
        {
          base: 'USD',
          quote: 'BRL',
          rate: '5.0',
          fetched_at: '2026-08-17T16:41:03Z',
          stale: false,
        },
      ],
    },
    failures: [],
    ...extras,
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
      <ComparisonView printId={7} />
    </Envolvido>,
  )
}

async function linhas(): Promise<HTMLElement[]> {
  const tabela = await screen.findByRole('table')
  return within(tabela).getAllByRole('row').slice(1)
}

beforeEach(() => {
  vi.mocked(obterComparacao).mockResolvedValue(resposta([linha()]) as never)
  vi.mocked(adicionarNaLista).mockResolvedValue({
    already_tracked: false,
    entry: null,
    enqueued: ['scryfall'],
  } as never)
})

describe('ComparisonView', () => {
  it('rende uma linha por mercado, na ordem que veio', async () => {
    vi.mocked(obterComparacao).mockResolvedValue(
      resposta([
        linha({ market: 'cardmarket', amount_brl: '9.91' }),
        linha({ market: 'tcgplayer', amount_brl: '10.00' }),
        linha({ market: 'ligamagic', provider: 'ligamagic', status: 'unavailable' }),
        linha({ market: 'mypcards', provider: 'mypcards', status: 'unavailable' }),
      ]) as never,
    )
    montar()

    const encontradas = await linhas()
    expect(encontradas).toHaveLength(4)
    // O backend já ordena por valor em real; a tela preserva essa ordem em vez
    // de reordenar por conta própria e discordar da API.
    expect(encontradas[0]).toHaveTextContent('cardmarket')
    expect(encontradas[1]).toHaveTextContent('tcgplayer')
  })

  it('nomeia o provedor quando ele difere do mercado', async () => {
    montar()

    // R5.17: um preço do TCGplayer que chegou pelo Scryfall precisa dizer isso,
    // senão parece que consultamos o TCGplayer diretamente.
    const [primeira] = await linhas()
    expect(primeira).toHaveTextContent('tcgplayer')
    expect(primeira).toHaveTextContent(/via scryfall/i)
  })

  it('não repete o nome quando provedor e mercado são o mesmo', async () => {
    vi.mocked(obterComparacao).mockResolvedValue(
      resposta([linha({ market: 'ligamagic', provider: 'ligamagic' })]) as never,
    )
    montar()

    const [primeira] = await linhas()
    expect(primeira).not.toHaveTextContent(/via ligamagic/i)
  })

  it('rende os seis status, cada um com linha visível', async () => {
    const seis = [
      linha({ market: 'tcgplayer', status: 'priced' }),
      linha({ market: 'cardmarket', status: 'not_found', amount_brl: null }),
      linha({ market: 'ligamagic', status: 'not_collected_yet', amount_brl: null }),
      linha({
        market: 'ligapokemon',
        status: 'collection_in_progress',
        amount_brl: null,
      }),
      linha({
        market: 'mypcards',
        status: 'failed',
        amount_brl: null,
        failure_reason: 'loja fora do ar',
      }),
      linha({ market: 'ligariftbound', status: 'unavailable', amount_brl: null }),
    ]
    vi.mocked(obterComparacao).mockResolvedValue(resposta(seis) as never)
    montar()

    expect(await linhas()).toHaveLength(6)
    expect(screen.getByText(/não encontrada nesta loja/i)).toBeInTheDocument()
    expect(screen.getByText(/ainda não coletado/i)).toBeInTheDocument()
    expect(screen.getByText(/coletando agora/i)).toBeInTheDocument()
    expect(screen.getByText(/loja fora do ar/i)).toBeInTheDocument()
    expect(screen.getByText(/loja não integrada/i)).toBeInTheDocument()
  })

  it('mostra o valor original ao lado do valor em real', async () => {
    montar()

    // R4.1: converter e esconder o original impediria conferir a conversão.
    const [primeira] = await linhas()
    expect(primeira).toHaveTextContent('R$ 10,00')
    expect(primeira).toHaveTextContent('2.00 USD')
  })

  it('marca a linha coletada há mais de 24 horas', async () => {
    vi.mocked(obterComparacao).mockResolvedValue(
      resposta([linha({ stale: true })]) as never,
    )
    montar()

    // R2.8: preço velho continua aparecendo — mas não sem aviso.
    const [primeira] = await linhas()
    expect(primeira).toHaveTextContent(/desatualizado/i)
  })

  it('sem conversão, mostra o original e avisa que falta a taxa', async () => {
    vi.mocked(obterComparacao).mockResolvedValue(
      resposta([linha({ amount_brl: null, fx_rate: null })], {
        fx: { rates: [] },
      }) as never,
    )
    montar()

    // R4.4.
    const [primeira] = await linhas()
    expect(primeira).toHaveTextContent('2.00 USD')
    expect(screen.getByText(/sem taxa de câmbio/i)).toBeInTheDocument()
  })

  it('mostra a taxa aplicada e quando ela foi obtida', async () => {
    montar()

    // R4.6: sem a taxa e a idade dela, um valor convertido é irreproduzível.
    expect(await screen.findByText(/USD.*5,0|5\.0/)).toBeInTheDocument()
    expect(screen.getByText(/taxa de câmbio/i)).toBeInTheDocument()
  })

  it('separa as taxas quando há mais de uma moeda', async () => {
    vi.mocked(obterComparacao).mockResolvedValue(
      resposta([linha()], {
        fx: {
          rates: [
            { base: 'EUR', quote: 'BRL', rate: '6.0', fetched_at: '2026-08-17T16:41:03Z', stale: false },
            { base: 'USD', quote: 'BRL', rate: '5.0', fetched_at: '2026-08-17T16:41:03Z', stale: false },
          ],
        },
      }) as never,
    )
    montar()
    await linhas()

    // Regressão: as duas taxas saíam coladas — "…)USD 5.0".
    const texto = screen.getByText(/taxa de câmbio/i).textContent ?? ''
    expect(texto).toMatch(/EUR 6\.0 \(.+\) · USD 5\.0/)
  })

  it('lista as fontes que falharam com o motivo', async () => {
    vi.mocked(obterComparacao).mockResolvedValue(
      resposta([linha({ status: 'failed', amount_brl: null })], {
        failures: [
          {
            provider: 'scryfall',
            markets: ['tcgplayer', 'cardmarket'],
            reason: 'scryfall fora do ar',
          },
        ],
      }) as never,
    )
    montar()

    // R2.10.
    expect(await screen.findByText(/scryfall fora do ar/i)).toBeInTheDocument()
  })

  it('permite adicionar a carta à lista de desejos', async () => {
    montar()
    await linhas()

    fireEvent.click(screen.getByRole('button', { name: /acompanhar/i }))

    // Espera o efeito antes de conferir a chamada: `mutate` agenda o trabalho,
    // então a asserção síncrona correria antes de ele acontecer.
    expect(await screen.findByText(/passou a ser acompanhada/i)).toBeInTheDocument()
    expect(adicionarNaLista).toHaveBeenCalledWith(7)
  })

  it('avisa quando a carta já estava sendo acompanhada', async () => {
    vi.mocked(adicionarNaLista).mockResolvedValue({
      already_tracked: true,
      entry: null,
      enqueued: [],
    } as never)
    montar()
    await linhas()

    fireEvent.click(screen.getByRole('button', { name: /acompanhar/i }))

    expect(await screen.findByText(/já era acompanhada/i)).toBeInTheDocument()
  })
})
