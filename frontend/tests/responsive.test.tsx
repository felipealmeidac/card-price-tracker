/**
 * Testes de layout responsivo — e do que eles NÃO provam.
 *
 * O jsdom não calcula layout: toda medida é zero e nenhum `@media` é aplicado.
 * Então este arquivo verifica o que existe de fato no DOM — o contêiner que
 * rola, a navegação alcançável, a ausência de largura fixa maior que a tela —
 * e **não** afirma que a página cabe em 360 px. Essa verificação exige navegador
 * de verdade e é a task 17.
 *
 * Vale mais um teste que diz o que garante do que um que finge medir pixels.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { App } from '../src/App'
import { ComparisonView } from '../src/views/ComparisonView'

vi.mock('../src/api/client', () => ({
  obterComparacao: vi.fn(),
  adicionarNaLista: vi.fn(),
  listarListaDeDesejos: vi.fn(),
  removerDaLista: vi.fn(),
  buscarCartas: vi.fn(),
  listarJogos: vi.fn(),
  obterHistorico: vi.fn(),
}))

const clientes = await import('../src/api/client')

function Envolvido({ children }: { children: ReactNode }): ReactNode {
  const [cliente] = useState(
    () => new QueryClient({ defaultOptions: { queries: { retry: false } } }),
  )
  return <QueryClientProvider client={cliente}>{children}</QueryClientProvider>
}

beforeEach(() => {
  vi.mocked(clientes.listarJogos).mockResolvedValue([
    { code: 'MTG', name: 'Magic: The Gathering' },
  ])
  vi.mocked(clientes.listarListaDeDesejos).mockResolvedValue({ items: [] } as never)
  vi.mocked(clientes.obterComparacao).mockResolvedValue({
    rows: [
      {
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
      },
    ],
    fx: { rates: [] },
    failures: [],
  } as never)
})

describe('layout', () => {
  it('a tabela de comparação rola dentro do próprio contêiner', async () => {
    render(
      <Envolvido>
        <ComparisonView printId={7} />
      </Envolvido>,
    )

    // Se a página inteira rolasse na horizontal, a navegação sairia de alcance
    // numa tela de 360 px — o contêiner absorve a largura da tabela.
    const tabela = await screen.findByRole('table')
    const rolagem = tabela.parentElement
    expect(rolagem).not.toBeNull()
    expect(getComputedStyle(rolagem as HTMLElement).overflowX).toBe('auto')
  })

  it('a navegação continua no DOM e alcançável', () => {
    render(
      <Envolvido>
        <App />
      </Envolvido>,
    )

    const navegacao = screen.getByRole('navigation')
    expect(navegacao).toBeInTheDocument()
    expect(getComputedStyle(navegacao).display).not.toBe('none')

    // Botões, e não links sem destino: são alcançáveis por teclado e por leitor
    // de tela sem depender de rota.
    expect(
      screen.getByRole('button', { name: /buscar/i }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: /lista de desejos/i }),
    ).toBeInTheDocument()
  })

  it('nenhum elemento fixa largura maior que a menor tela suportada', () => {
    const { container } = render(
      <Envolvido>
        <App />
      </Envolvido>,
    )

    const largos = [...container.querySelectorAll<HTMLElement>('[style]')].filter(
      (elemento) => {
        const largura = elemento.style.width
        return largura.endsWith('px') && Number.parseInt(largura, 10) > 360
      },
    )

    expect(largos).toEqual([])
  })

  it('a aplicação abre na busca e troca de tela pela navegação', async () => {
    render(
      <Envolvido>
        <App />
      </Envolvido>,
    )

    expect(await screen.findByLabelText(/nome da carta/i)).toBeInTheDocument()

    screen.getByRole('button', { name: /lista de desejos/i }).click()

    expect(
      await screen.findByText(/coleta diária/i),
    ).toBeInTheDocument()
  })
})
