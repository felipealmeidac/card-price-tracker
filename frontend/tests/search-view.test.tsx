/**
 * Testes da tela de busca.
 *
 * A regra que mais importa aqui é a da R1.5: **abaixo de três caracteres não
 * sai requisição**. Cada tecla digitada disparando uma busca gastaria o
 * orçamento de ritmo das fontes e ainda devolveria ruído.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { useState } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { SearchView } from '../src/views/SearchView'

vi.mock('../src/api/client', () => ({
  buscarCartas: vi.fn(),
  listarJogos: vi.fn(),
}))

const { buscarCartas, listarJogos } = await import('../src/api/client')

function impressao(sobrescrever: Record<string, unknown> = {}) {
  return {
    id: 7,
    game: 'MTG',
    name_en: 'Lightning Bolt',
    name_pt: 'Raio',
    set_code: 'M10',
    set_name: 'Magic 2010',
    collector_number: '146',
    language: 'en',
    finish: 'normal',
    released_at: '2009-07-17',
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
  // Sem atraso: o que se verifica é o limiar de três caracteres, não o relógio.
  render(
    <Envolvido>
      <SearchView atrasoMs={0} aoSelecionar={() => {}} />
    </Envolvido>,
  )
}

function digitar(termo: string): void {
  fireEvent.change(screen.getByLabelText(/nome da carta/i), {
    target: { value: termo },
  })
}

beforeEach(() => {
  vi.mocked(listarJogos).mockResolvedValue([
    { code: 'MTG', name: 'Magic: The Gathering' },
    { code: 'PKM', name: 'Pokémon TCG' },
    { code: 'RFT', name: 'Riftbound' },
  ])
  vi.mocked(buscarCartas).mockResolvedValue({
    items: [impressao()],
    total: 1,
    truncated: false,
  })
})

describe('SearchView', () => {
  it('não busca com menos de três caracteres', async () => {
    montar()
    await screen.findByLabelText(/nome da carta/i)

    digitar('ra')

    expect(buscarCartas).not.toHaveBeenCalled()
    expect(screen.getByText(/pelo menos 3 caracteres/i)).toBeInTheDocument()
  })

  it('busca a partir do terceiro caractere', async () => {
    montar()
    await screen.findByLabelText(/nome da carta/i)

    digitar('rai')

    expect(await screen.findByText('Lightning Bolt')).toBeInTheDocument()
    expect(buscarCartas).toHaveBeenCalledWith('rai', 'MTG')
  })

  it('mostra todos os campos que a R1.6 exige', async () => {
    montar()
    await screen.findByLabelText(/nome da carta/i)
    digitar('raio')

    const linha = await screen.findByRole('listitem')

    // Nome em inglês e em português, edição com código, número, idioma e
    // acabamento — sem isso duas impressões da mesma carta ficam
    // indistinguíveis na tela.
    expect(linha).toHaveTextContent('Lightning Bolt')
    expect(linha).toHaveTextContent('Raio')
    expect(linha).toHaveTextContent('Magic 2010')
    expect(linha).toHaveTextContent('M10')
    expect(linha).toHaveTextContent('146')
    expect(linha).toHaveTextContent('en')
    expect(linha).toHaveTextContent('normal')
  })

  it('avisa quando nada foi encontrado', async () => {
    vi.mocked(buscarCartas).mockResolvedValue({
      items: [],
      total: 0,
      truncated: false,
    })
    montar()
    await screen.findByLabelText(/nome da carta/i)
    digitar('carta que nao existe')

    expect(
      await screen.findByText(/nenhuma carta encontrada/i),
    ).toBeInTheDocument()
  })

  it('avisa quando a lista foi truncada', async () => {
    vi.mocked(buscarCartas).mockResolvedValue({
      items: [impressao()],
      total: 50,
      truncated: true,
    })
    montar()
    await screen.findByLabelText(/nome da carta/i)
    digitar('raio')

    // R1.4: esconder que há mais resultados faria o usuário concluir que a
    // carta procurada não existe.
    expect(await screen.findByText(/refine a busca/i)).toBeInTheDocument()
  })

  it('avisa que Riftbound só aceita busca em inglês', async () => {
    montar()
    // Espera as opções chegarem: mudar o valor de um select que ainda não tem
    // a opção correspondente é silenciosamente ignorado pelo DOM.
    await screen.findByRole('option', { name: /riftbound/i })

    fireEvent.change(screen.getByLabelText(/jogo/i), {
      target: { value: 'RFT' },
    })

    // R9.4: o catálogo do Riftbound não expõe idioma, então buscar "Raio" ali
    // nunca acha nada — e sem o aviso isso parece defeito.
    expect(await screen.findByText(/somente em inglês/i)).toBeInTheDocument()
  })

  it('não mostra o aviso de inglês nos outros jogos', async () => {
    montar()
    await screen.findByLabelText(/nome da carta/i)

    expect(screen.queryByText(/somente em inglês/i)).not.toBeInTheDocument()
  })

  it('leva a impressão escolhida para quem montou a tela', async () => {
    const aoSelecionar = vi.fn()
    render(
      <Envolvido>
        <SearchView atrasoMs={0} aoSelecionar={aoSelecionar} />
      </Envolvido>,
    )
    await screen.findByLabelText(/nome da carta/i)
    digitar('raio')

    fireEvent.click(await screen.findByRole('button', { name: /comparar/i }))

    expect(aoSelecionar).toHaveBeenCalledWith(7)
  })
})
