/**
 * Esquemas que espelham `backend/openapi.json`.
 *
 * Toda resposta passa por aqui antes de virar dado de tela. O ganho não é
 * tipagem — TypeScript já daria isso e mentiria em tempo de execução — é a
 * **recusa**: uma carga que mudou de forma falha alto, nomeando o campo, em vez
 * de virar `undefined` numa célula.
 *
 * Nomes de tipo do design à esquerda, esquemas servidos à direita:
 * `QuoteRow` = LinhaResposta · `FxInfo` = CambioResposta ·
 * `SourceFailure` = FalhaResposta · `Series` = SerieResposta.
 *
 * Datas usam `z.iso.datetime()`, que **exige** fuso. É deliberado: um carimbo
 * sem zona seria lido como hora local pelo navegador e apareceria três horas
 * adiantado no Brasil. A validação transforma essa regressão em erro visível.
 *
 * Dinheiro chega como string decimal e permanece string até a formatação — o
 * backend evita ponto flutuante de ponta a ponta e converter aqui desfaria isso.
 */

import { z } from 'zod'

export const instanteSchema = z.iso.datetime()

export const statusDaLinhaSchema = z.enum([
  'priced',
  'not_found',
  'not_collected_yet',
  'collection_in_progress',
  'failed',
  'unavailable',
])

export const tipoDeFonteSchema = z.enum(['live', 'collection_only'])

export const jogoSchema = z.object({
  code: z.string(),
  name: z.string(),
})

export const impressaoSchema = z.object({
  id: z.number(),
  game: z.string(),
  name_en: z.string(),
  name_pt: z.string().nullable(),
  set_code: z.string(),
  set_name: z.string(),
  collector_number: z.string().nullable(),
  language: z.string(),
  finish: z.string(),
  // Data pura, sem hora: não há fuso a ambiguar.
  released_at: z.string().nullable(),
})

export const buscaSchema = z.object({
  items: z.array(impressaoSchema),
  total: z.number(),
  truncated: z.boolean(),
})

export const quoteRowSchema = z.object({
  market: z.string(),
  provider: z.string(),
  kind: tipoDeFonteSchema,
  status: statusDaLinhaSchema,
  amount: z.string().nullable(),
  currency: z.string().nullable(),
  amount_brl: z.string().nullable(),
  fx_rate: z.string().nullable(),
  fx_stale: z.boolean(),
  collected_at: instanteSchema.nullable(),
  stale: z.boolean(),
  listing_url: z.string().nullable(),
  failure_reason: z.string().nullable(),
})

export const taxaSchema = z.object({
  base: z.string(),
  quote: z.string(),
  rate: z.string(),
  fetched_at: instanteSchema.nullable(),
  stale: z.boolean(),
})

export const fxInfoSchema = z.object({
  rates: z.array(taxaSchema),
})

export const sourceFailureSchema = z.object({
  provider: z.string(),
  markets: z.array(z.string()),
  reason: z.string(),
})

export const comparacaoSchema = z.object({
  rows: z.array(quoteRowSchema),
  fx: fxInfoSchema,
  failures: z.array(sourceFailureSchema),
})

export const pontoSchema = z.object({
  collected_at: instanteSchema,
  amount_brl: z.string(),
})

export const serieSchema = z.object({
  market: z.string(),
  points: z.array(pontoSchema),
})

export const historicoSchema = z.object({
  days: z.number(),
  series: z.array(serieSchema),
  stats: z
    .object({ min: z.string(), max: z.string(), latest: z.string() })
    .nullable(),
  insufficient: z.boolean(),
})

export const itemDaListaSchema = z.object({
  print_id: z.number(),
  game: z.string(),
  name_en: z.string(),
  name_pt: z.string().nullable(),
  set_code: z.string(),
  set_name: z.string(),
  collector_number: z.string().nullable(),
  language: z.string(),
  finish: z.string(),
  added_at: instanteSchema,
  amount_brl: z.string().nullable(),
  market: z.string().nullable(),
  collected_at: instanteSchema.nullable(),
  collection_pending: z.boolean(),
})

export const listaSchema = z.object({
  items: z.array(itemDaListaSchema),
})

export const inclusaoSchema = z.object({
  already_tracked: z.boolean(),
  entry: itemDaListaSchema.nullable(),
  enqueued: z.array(z.string()),
})

export const coletaSchema = z.object({
  run_id: z.number(),
  enqueued: z.number(),
})

export const execucaoSchema = z.object({
  id: z.number(),
  trigger: z.string(),
  status: z.string(),
  points_recorded: z.number(),
  started_at: instanteSchema,
  finished_at: instanteSchema.nullable(),
})

export const execucoesSchema = z.object({
  runs: z.array(execucaoSchema),
})

export const fonteSchema = z.object({
  code: z.string(),
  kind: tipoDeFonteSchema,
  enabled: z.boolean(),
  games: z.array(z.string()),
  markets: z.array(z.string()),
  min_interval_seconds: z.number(),
  last_request_at: instanteSchema.nullable(),
})

export const taxasSchema = z.object({
  rates: z.array(taxaSchema),
})

// `/api/health` responde por JSONResponse, sem modelo no contrato; a forma é
// declarada aqui à mão e o campo de detalhe só aparece na resposta 503.
export const saudeSchema = z.object({
  status: z.string(),
  database: z.string(),
  detail: z.string().optional(),
})

export type StatusDaLinha = z.infer<typeof statusDaLinhaSchema>
export type TipoDeFonte = z.infer<typeof tipoDeFonteSchema>
export type Jogo = z.infer<typeof jogoSchema>
export type Impressao = z.infer<typeof impressaoSchema>
export type Busca = z.infer<typeof buscaSchema>
export type QuoteRow = z.infer<typeof quoteRowSchema>
export type Taxa = z.infer<typeof taxaSchema>
export type SourceFailure = z.infer<typeof sourceFailureSchema>
export type Comparacao = z.infer<typeof comparacaoSchema>
export type Serie = z.infer<typeof serieSchema>
export type Historico = z.infer<typeof historicoSchema>
export type ItemDaLista = z.infer<typeof itemDaListaSchema>
export type Lista = z.infer<typeof listaSchema>
export type Inclusao = z.infer<typeof inclusaoSchema>
export type Coleta = z.infer<typeof coletaSchema>
export type Execucao = z.infer<typeof execucaoSchema>
export type Execucoes = z.infer<typeof execucoesSchema>
export type Fonte = z.infer<typeof fonteSchema>
export type Taxas = z.infer<typeof taxasSchema>
export type Saude = z.infer<typeof saudeSchema>
