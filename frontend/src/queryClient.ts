/**
 * Cliente de consultas compartilhado.
 *
 * Duas escolhas aqui não são "padrões sensatos" genéricos — elas existem por
 * causa deste projeto:
 *
 * **Não refazer a consulta ao voltar o foco.** É o padrão da biblioteca, e
 * aqui seria caro: abrir a comparação de uma carta dispara requisições a fontes
 * ao vivo, e refazê-las a cada alt-tab gastaria o orçamento de ritmo que o
 * backend inteiro foi construído para respeitar.
 *
 * **Não insistir num erro do cliente.** 404 e 422 não melhoram com repetição —
 * a impressão não existe, o período não é válido. Repetir só atrasa a mensagem
 * que o usuário precisa ler. 5xx e falha de rede, sim, merecem outra chance.
 */

import { QueryClient } from '@tanstack/react-query'

import { ErroDaApi } from './api/client'

export const TENTATIVAS = 2
const MEIO_MINUTO = 30_000

/** Se vale a pena tentar de novo depois desta falha. */
export function deveTentarDeNovo(tentativa: number, erro: unknown): boolean {
  if (tentativa >= TENTATIVAS) {
    return false
  }
  if (erro instanceof ErroDaApi && erro.status !== undefined) {
    return erro.status >= 500
  }
  // Sem código HTTP é falha de rede — o coletor pode estar subindo ainda.
  return true
}

export function criarQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: deveTentarDeNovo,
        staleTime: MEIO_MINUTO,
        refetchOnWindowFocus: false,
      },
    },
  })
}
