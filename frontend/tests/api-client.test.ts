/**
 * Testes do endereço configurável e do cliente tipado.
 *
 * Dois riscos moldam este arquivo. O primeiro é o endereço compilado: um
 * literal embutido no bundle impede o APK de apontar para o coletor de casa,
 * porque no aparelho não existe `localhost` (R10.2, R11.2). O segundo é a
 * resposta que muda de forma sem avisar — daí toda carga passar por um esquema
 * antes de virar dado de tela.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  CHAVE_DO_ENDERECO,
  ENDERECO_PADRAO,
  definirEnderecoDaApi,
  enderecoDaApi,
  enderecoFoiConfigurado,
  esquecerEnderecoDaApi,
} from '../src/config'
import { ErroDaApi, obterComparacao, listarJogos } from '../src/api/client'

const COMPARACAO_VALIDA = {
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
      listing_url: 'https://exemplo/tcg',
      failure_reason: null,
    },
  ],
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
}

function responder(corpo: unknown, status = 200): void {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      new Response(JSON.stringify(corpo), {
        status,
        headers: { 'content-type': 'application/json' },
      }),
    ),
  )
}

beforeEach(() => {
  localStorage.clear()
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('endereço do coletor', () => {
  it('cai no padrão local quando nada foi configurado', () => {
    expect(enderecoDaApi()).toBe(ENDERECO_PADRAO)
    expect(enderecoFoiConfigurado()).toBe(false)
  })

  it('usa a variável de ambiente quando não há endereço guardado', () => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://192.168.0.10:8000')

    expect(enderecoDaApi()).toBe('http://192.168.0.10:8000')
  })

  it('o endereço guardado vence a variável de ambiente', () => {
    // A ordem importa: a variável é fixada no build, o armazenamento é
    // decidido pelo usuário no aparelho. Quem decide depois tem de vencer.
    vi.stubEnv('VITE_API_BASE_URL', 'http://192.168.0.10:8000')
    definirEnderecoDaApi('http://192.168.0.99:8000')

    expect(enderecoDaApi()).toBe('http://192.168.0.99:8000')
    expect(enderecoFoiConfigurado()).toBe(true)
  })

  it('permite trocar o endereço depois de configurado', () => {
    // R11.4.
    definirEnderecoDaApi('http://um:8000')
    definirEnderecoDaApi('http://outro:8000')

    expect(enderecoDaApi()).toBe('http://outro:8000')
  })

  it('esquecer o endereço volta ao padrão', () => {
    definirEnderecoDaApi('http://um:8000')
    esquecerEnderecoDaApi()

    expect(enderecoFoiConfigurado()).toBe(false)
    expect(enderecoDaApi()).toBe(ENDERECO_PADRAO)
  })

  it('remove a barra final para não montar caminho com barra dupla', () => {
    definirEnderecoDaApi('http://um:8000/')

    expect(enderecoDaApi()).toBe('http://um:8000')
  })

  it('trata um valor guardado em branco como ausente', () => {
    localStorage.setItem(CHAVE_DO_ENDERECO, '   ')

    expect(enderecoDaApi()).toBe(ENDERECO_PADRAO)
    expect(enderecoFoiConfigurado()).toBe(false)
  })

  it('sobrevive a um armazenamento indisponível', () => {
    // WebView com armazenamento desligado, navegação privada: ler não pode
    // derrubar a aplicação inteira.
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('armazenamento bloqueado')
    })

    expect(enderecoDaApi()).toBe(ENDERECO_PADRAO)
  })
})

describe('cliente da API', () => {
  it('monta a URL a partir do endereço configurado', async () => {
    definirEnderecoDaApi('http://192.168.0.99:8000')
    responder([{ code: 'MTG', name: 'Magic: The Gathering' }])

    await listarJogos()

    expect(fetch).toHaveBeenCalledWith(
      'http://192.168.0.99:8000/api/games',
      expect.anything(),
    )
  })

  it('valida e devolve uma carga correta', async () => {
    responder(COMPARACAO_VALIDA)

    const comparacao = await obterComparacao(7)

    expect(comparacao.rows[0]?.market).toBe('tcgplayer')
    expect(comparacao.rows[0]?.status).toBe('priced')
    expect(comparacao.fx.rates[0]?.base).toBe('USD')
  })

  it('recusa uma carga sem um campo do QuoteRow, nomeando o campo', async () => {
    const { provider: _removido, ...semProvider } = COMPARACAO_VALIDA.rows[0]!
    responder({ ...COMPARACAO_VALIDA, rows: [semProvider] })

    await expect(obterComparacao(7)).rejects.toThrow(/provider/)
  })

  it('recusa um status fora dos seis do contrato', async () => {
    responder({
      ...COMPARACAO_VALIDA,
      rows: [{ ...COMPARACAO_VALIDA.rows[0], status: 'inventado' }],
    })

    await expect(obterComparacao(7)).rejects.toThrow(/status/)
  })

  it('preserva o erro original como causa', async () => {
    responder({ ...COMPARACAO_VALIDA, rows: [{ market: 'tcgplayer' }] })

    // A causa é o que leva o detalhe do zod até a fronteira de erro, em vez de
    // parar numa mensagem genérica de "resposta inválida".
    await expect(obterComparacao(7)).rejects.toMatchObject({
      cause: expect.anything(),
    })
  })

  it('falha nomeando o código quando a resposta não é 2xx', async () => {
    responder({ detail: 'impressão 9999 não encontrada' }, 404)

    await expect(obterComparacao(9999)).rejects.toThrow(/404/)
  })

  it('leva o detalhe do backend na mensagem de erro', async () => {
    responder({ detail: 'impressão 9999 não encontrada' }, 404)

    await expect(obterComparacao(9999)).rejects.toThrow(/9999/)
  })

  it('expõe o código HTTP no erro para quem quiser ramificar', async () => {
    responder({ detail: 'não encontrado' }, 404)

    const erro = await obterComparacao(9999).catch((e: unknown) => e)

    expect(erro).toBeInstanceOf(ErroDaApi)
    expect((erro as ErroDaApi).status).toBe(404)
  })
})
