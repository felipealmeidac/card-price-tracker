/**
 * Fronteira de consulta: carregando, falhou, ou os filhos.
 *
 * Existe para que R10.3 e R10.4 sejam cumpridas **uma vez**. Quatro telas com
 * quatro implementações de "carregando" e "falhou" divergem, e a que esquecer o
 * botão de tentar de novo deixa o usuário sem saída diante de um coletor que já
 * voltou ao ar.
 *
 * A mensagem mostrada é o motivo real, nunca um "erro ao carregar" genérico: um
 * endereço mal configurado e um coletor fora do ar exigem ações opostas, e a
 * tela é onde essa diferença precisa aparecer (R11.3).
 */

import type { UseQueryResult } from '@tanstack/react-query'
import type { ReactNode } from 'react'

interface Props<T> {
  consulta: UseQueryResult<T>
  children: (dado: T) => ReactNode
}

/** Nem tudo que é lançado é um Error — uma string crua também tem de aparecer. */
function descrever(erro: unknown): string {
  if (erro instanceof Error) {
    return erro.message
  }
  return String(erro)
}

export function QueryBoundary<T>({ consulta, children }: Props<T>): ReactNode {
  if (consulta.isPending) {
    // role="status" anuncia sem roubar o foco — o conteúdo ainda vai chegar.
    return <p role="status">Carregando…</p>
  }

  if (consulta.isError) {
    return (
      // role="alert" interrompe o leitor de tela: aqui a espera acabou mal, e a
      // pessoa precisa saber agora para poder agir.
      <div role="alert">
        <p>{descrever(consulta.error)}</p>
        <button type="button" onClick={() => void consulta.refetch()}>
          Tentar de novo
        </button>
      </div>
    )
  }

  return <>{children(consulta.data)}</>
}
