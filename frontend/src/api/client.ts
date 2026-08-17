/**
 * Cliente tipado do coletor.
 *
 * Todo caminho de erro termina em `ErroDaApi` com `cause` preenchida. A causa é
 * o que leva o detalhe — qual campo do zod falhou, qual exceção de rede
 * ocorreu — até a fronteira de erro da interface; sem ela, tudo vira "falha ao
 * carregar" e o diagnóstico morre no console.
 */

import type { z } from 'zod'

import { enderecoDaApi } from '../config'
import {
  buscaSchema,
  coletaSchema,
  comparacaoSchema,
  execucoesSchema,
  fonteSchema,
  historicoSchema,
  impressaoSchema,
  inclusaoSchema,
  jogoSchema,
  listaSchema,
  saudeSchema,
  taxasSchema,
} from './schemas'
import type {
  Busca,
  Coleta,
  Comparacao,
  Execucoes,
  Fonte,
  Historico,
  Impressao,
  Inclusao,
  Jogo,
  Lista,
  Saude,
  Taxas,
} from './schemas'
import { z as zod } from 'zod'

export class ErroDaApi extends Error {
  /** Código HTTP, quando houve resposta. Ausente numa falha de rede. */
  readonly status?: number

  constructor(mensagem: string, opcoes?: { cause?: unknown; status?: number }) {
    super(mensagem, { cause: opcoes?.cause })
    this.name = 'ErroDaApi'
    this.status = opcoes?.status
  }
}

const CABECALHOS = { accept: 'application/json' }

function urlDe(caminho: string): string {
  return `${enderecoDaApi()}/api${caminho}`
}

/** Mensagem do zod que nomeia cada campo problemático e o caminho até ele. */
function descrever(erro: zod.ZodError): string {
  return erro.issues
    .map((problema) => {
      const caminho = problema.path.join('.')
      return caminho === ''
        ? problema.message
        : `${caminho}: ${problema.message}`
    })
    .join('; ')
}

/** Detalhe que o backend manda em `detail`; ausente, devolve texto cru. */
async function detalheDe(resposta: Response): Promise<string> {
  try {
    const corpo: unknown = await resposta.json()
    if (
      typeof corpo === 'object' &&
      corpo !== null &&
      'detail' in corpo &&
      typeof (corpo as { detail: unknown }).detail === 'string'
    ) {
      return (corpo as { detail: string }).detail
    }
    return JSON.stringify(corpo)
  } catch {
    return resposta.statusText
  }
}

async function pedir<T>(
  caminho: string,
  esquema: z.ZodType<T>,
  init?: RequestInit,
): Promise<T> {
  const url = urlDe(caminho)

  let resposta: Response
  try {
    resposta = await fetch(url, { headers: CABECALHOS, ...init })
  } catch (causa) {
    // R11.3: o endereço configurado aparece na mensagem, porque "não conectou"
    // sem dizer aonde não ajuda ninguém a corrigir.
    throw new ErroDaApi(`não foi possível alcançar o coletor em ${url}`, {
      cause: causa,
    })
  }

  if (!resposta.ok) {
    const detalhe = await detalheDe(resposta)
    throw new ErroDaApi(`${resposta.status} em ${caminho}: ${detalhe}`, {
      status: resposta.status,
    })
  }

  let corpo: unknown
  try {
    corpo = await resposta.json()
  } catch (causa) {
    throw new ErroDaApi(`resposta de ${caminho} não é JSON`, { cause: causa })
  }

  const resultado = esquema.safeParse(corpo)
  if (!resultado.success) {
    throw new ErroDaApi(
      `resposta de ${caminho} não bate com o contrato — ${descrever(resultado.error)}`,
      { cause: resultado.error },
    )
  }
  return resultado.data
}

async function enviar<T>(
  caminho: string,
  esquema: z.ZodType<T>,
  corpo: unknown,
  metodo: 'POST' | 'DELETE' = 'POST',
): Promise<T> {
  return pedir(caminho, esquema, {
    method: metodo,
    headers: { ...CABECALHOS, 'content-type': 'application/json' },
    body: JSON.stringify(corpo),
  })
}

export async function verificarSaude(): Promise<Saude> {
  return pedir('/health', saudeSchema)
}

export async function listarJogos(): Promise<Jogo[]> {
  return pedir('/games', zod.array(jogoSchema))
}

export async function buscarCartas(termo: string, jogo: string): Promise<Busca> {
  const parametros = new URLSearchParams({ q: termo, game: jogo })
  return pedir(`/search?${parametros.toString()}`, buscaSchema)
}

export async function obterImpressao(printId: number): Promise<Impressao> {
  return pedir(`/prints/${printId}`, impressaoSchema)
}

export async function obterComparacao(printId: number): Promise<Comparacao> {
  return pedir(`/prints/${printId}/quotes`, comparacaoSchema)
}

export async function obterHistorico(
  printId: number,
  dias: 30 | 90 | 365 = 90,
): Promise<Historico> {
  return pedir(`/prints/${printId}/history?days=${dias}`, historicoSchema)
}

export async function listarListaDeDesejos(): Promise<Lista> {
  return pedir('/wishlist', listaSchema)
}

export async function adicionarNaLista(printId: number): Promise<Inclusao> {
  return enviar('/wishlist', inclusaoSchema, { print_id: printId })
}

/** Devolve 204 sem corpo — não há o que validar, só o que confirmar. */
export async function removerDaLista(printId: number): Promise<void> {
  const url = urlDe(`/wishlist/${printId}`)

  let resposta: Response
  try {
    resposta = await fetch(url, { headers: CABECALHOS, method: 'DELETE' })
  } catch (causa) {
    throw new ErroDaApi(`não foi possível alcançar o coletor em ${url}`, {
      cause: causa,
    })
  }

  if (!resposta.ok) {
    throw new ErroDaApi(
      `${resposta.status} ao remover ${printId}: ${await detalheDe(resposta)}`,
      { status: resposta.status },
    )
  }
}

export async function dispararColeta(printId?: number): Promise<Coleta> {
  return enviar('/collect', coletaSchema,
    printId === undefined ? {} : { print_id: printId },
  )
}

export async function listarExecucoes(limite = 20): Promise<Execucoes> {
  return pedir(`/collect/runs?limit=${limite}`, execucoesSchema)
}

export async function listarFontes(): Promise<Fonte[]> {
  return pedir('/sources', zod.array(fonteSchema))
}

export async function obterCambio(): Promise<Taxas> {
  return pedir('/fx', taxasSchema)
}
