/**
 * Testes da fronteira de consulta.
 *
 * Ela existe para que R10.3 e R10.4 sejam cumpridas **uma vez**, e não
 * reimplementadas em cada tela — quatro implementações de "carregando" e
 * "falhou" divergem, e a que esquecer o botão de tentar de novo deixa o usuário
 * sem saída diante de um coletor que voltou ao ar.
 *
 * O que mais importa aqui: a falha mostra o **motivo**, não um "erro" genérico.
 * Um coletor no endereço errado e um coletor fora do ar exigem ações opostas.
 */

import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { ErroDaApi } from '../src/api/client'
import { QueryBoundary } from '../src/components/QueryBoundary'
import { TENTATIVAS, criarQueryClient, deveTentarDeNovo } from '../src/queryClient'

function criarCliente(): QueryClient {
  return new QueryClient({
    // Sem retentativa nos testes: cada uma adiaria a asserção de erro sem
    // provar nada que o teste de retentativa manual já não prove.
    defaultOptions: { queries: { retry: false } },
  })
}

function Envolvido({ children }: { children: ReactNode }): ReactNode {
  // Um cliente por montagem, criado uma vez só: recriá-lo a cada render
  // descartaria o cache no meio do teste de retentativa.
  const [cliente] = useState(criarCliente)
  return <QueryClientProvider client={cliente}>{children}</QueryClientProvider>
}

function Tela({ consulta }: { consulta: () => Promise<string> }): ReactNode {
  const resultado = useQuery({ queryKey: ['teste'], queryFn: consulta })
  return (
    <QueryBoundary consulta={resultado}>
      {(dado) => <p>{dado}</p>}
    </QueryBoundary>
  )
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('QueryBoundary', () => {
  it('mostra o indicador enquanto a requisição está em voo', () => {
    // R10.3.
    render(
      <Envolvido>
        <Tela consulta={() => new Promise<string>(() => {})} />
      </Envolvido>,
    )

    expect(screen.getByRole('status')).toHaveTextContent(/carregando/i)
  })

  it('renderiza os filhos quando a consulta conclui', async () => {
    render(
      <Envolvido>
        <Tela consulta={async () => 'quatro linhas'} />
      </Envolvido>,
    )

    expect(await screen.findByText('quatro linhas')).toBeInTheDocument()
  })

  it('mostra o motivo da falha, não uma mensagem genérica', async () => {
    // R10.4: "erro ao carregar" não distingue endereço errado de coletor fora
    // do ar, e as duas situações pedem ações diferentes.
    render(
      <Envolvido>
        <Tela
          consulta={async () => {
            throw new Error('não foi possível alcançar o coletor em http://x:8000')
          }}
        />
      </Envolvido>,
    )

    expect(
      await screen.findByText(/não foi possível alcançar o coletor em http:\/\/x:8000/),
    ).toBeInTheDocument()
  })

  it('oferece a ação de tentar de novo e ela refaz a consulta', async () => {
    const consulta = vi
      .fn<() => Promise<string>>()
      .mockRejectedValueOnce(new Error('coletor fora do ar'))
      .mockResolvedValueOnce('deu certo agora')

    render(
      <Envolvido>
        <Tela consulta={consulta} />
      </Envolvido>,
    )

    await screen.findByText(/coletor fora do ar/)
    fireEvent.click(screen.getByRole('button', { name: /tentar de novo/i }))

    expect(await screen.findByText('deu certo agora')).toBeInTheDocument()
    expect(consulta).toHaveBeenCalledTimes(2)
  })

  it('nomeia o erro mesmo quando o lançado não é um Error', async () => {
    render(
      <Envolvido>
        <Tela
          consulta={async () => {
            throw 'falha crua'
          }}
        />
      </Envolvido>,
    )

    expect(await screen.findByText(/falha crua/)).toBeInTheDocument()
  })

  it('não insiste num 404, que não melhora com repetição', () => {
    const naoEncontrado = new ErroDaApi('404 em /prints/9999', { status: 404 })

    expect(deveTentarDeNovo(0, naoEncontrado)).toBe(false)
  })

  it('tenta de novo num 503, que pode ser passageiro', () => {
    const indisponivel = new ErroDaApi('503', { status: 503 })

    expect(deveTentarDeNovo(0, indisponivel)).toBe(true)
    expect(deveTentarDeNovo(TENTATIVAS, indisponivel)).toBe(false)
  })

  it('tenta de novo numa falha de rede, que não tem código', () => {
    const semRede = new ErroDaApi('coletor inalcançável', {
      cause: new TypeError('fetch failed'),
    })

    expect(deveTentarDeNovo(0, semRede)).toBe(true)
  })

  it('não refaz a consulta ao voltar o foco da janela', () => {
    // O padrão da biblioteca é refazer, e aqui isso gastaria orçamento de
    // ritmo contra fontes ao vivo a cada alt-tab.
    const opcoes = criarQueryClient().getDefaultOptions().queries

    expect(opcoes?.refetchOnWindowFocus).toBe(false)
  })

  it('anuncia a falha como alerta para leitores de tela', async () => {
    render(
      <Envolvido>
        <Tela
          consulta={async () => {
            throw new Error('caiu')
          }}
        />
      </Envolvido>,
    )

    expect(await screen.findByRole('alert')).toHaveTextContent(/caiu/)
  })
})
