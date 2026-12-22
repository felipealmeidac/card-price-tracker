/**
 * Tela de comparação.
 *
 * Aqui o princípio do projeto vira interface: **nenhuma linha some.** Cada
 * mercado aparece com um status próprio, mesmo — sobretudo — quando não tem
 * preço. Filtrar a loja sem preço devolveria o silêncio que o projeto existe
 * para evitar: o usuário concluiria que a carta não é vendida ali, quando na
 * verdade não conseguimos perguntar.
 *
 * A ordem das linhas vem do backend, que já ordena por valor em real. Reordenar
 * aqui criaria duas fontes de verdade para "qual é a mais barata".
 */

import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { adicionarNaLista, obterComparacao } from '../api/client'
import type { QuoteRow, StatusDaLinha } from '../api/schemas'
import { QueryBoundary } from '../components/QueryBoundary'
import { formatarInstante, formatarReal, formatarValor } from '../formato'

/** Cada ausência com nome próprio — confundi-las mente para quem lê. */
const ROTULOS: Record<StatusDaLinha, string> = {
  priced: 'com preço',
  not_found: 'não encontrada nesta loja',
  not_collected_yet: 'ainda não coletado',
  collection_in_progress: 'coletando agora',
  failed: 'falhou',
  unavailable: 'loja não integrada',
}

interface Props {
  printId: number
}

function Situacao({ linha }: { linha: QuoteRow }) {
  if (linha.status === 'priced') {
    return (
      <span className="preco">
        <strong>{formatarReal(linha.amount_brl)}</strong>
        <small>{formatarValor(linha.amount, linha.currency)}</small>
        {linha.amount_brl === null && (
          <small className="aviso">sem taxa de câmbio para converter</small>
        )}
      </span>
    )
  }

  return (
    <span className={`situacao situacao-${linha.status}`}>
      {ROTULOS[linha.status]}
      {linha.failure_reason && <small> — {linha.failure_reason}</small>}
    </span>
  )
}

export function ComparisonView({ printId }: Props) {
  const [recado, setRecado] = useState<string | null>(null)

  const comparacao = useQuery({
    queryKey: ['comparacao', printId],
    queryFn: () => obterComparacao(printId),
  })

  const acompanhar = useMutation({
    mutationFn: () => adicionarNaLista(printId),
    onSuccess: (resultado) =>
      setRecado(
        resultado.already_tracked
          ? 'Esta carta já era acompanhada.'
          : `Carta passou a ser acompanhada. Coleta pedida a: ${
              resultado.enqueued.join(', ') || 'nenhuma fonte disponível'
            }.`,
      ),
    onError: (erro: unknown) =>
      setRecado(erro instanceof Error ? erro.message : String(erro)),
  })

  return (
    <section className="tela">
      <h2>Comparação de preços</h2>

      <button
        type="button"
        onClick={() => acompanhar.mutate()}
        disabled={acompanhar.isPending}
      >
        Acompanhar esta carta
      </button>
      {recado && <p className="recado">{recado}</p>}

      <QueryBoundary consulta={comparacao}>
        {(dados) => (
          <>
            {/* O contêiner rola sozinho: forçar a página inteira a rolar
                deixaria a navegação fora de alcance em 360 px (R10.5). */}
            <div className="rolagem" style={{ overflowX: 'auto' }}>
              <table>
                <thead>
                  <tr>
                    <th>Loja</th>
                    <th>Situação</th>
                    <th>Tipo</th>
                    <th>Coletado em</th>
                  </tr>
                </thead>
                <tbody>
                  {dados.rows.map((linha) => (
                    <tr key={linha.market}>
                      <td>
                        <strong>{linha.market}</strong>
                        {linha.provider !== linha.market && (
                          <small className="intermediario">
                            {' '}
                            via {linha.provider}
                          </small>
                        )}
                      </td>
                      <td>
                        <Situacao linha={linha} />
                      </td>
                      <td>
                        {linha.kind === 'live' ? 'ao vivo' : 'só coleta'}
                      </td>
                      <td>
                        {formatarInstante(linha.collected_at)}
                        {linha.stale && (
                          <small className="aviso"> desatualizado</small>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {dados.fx.rates.length > 0 && (
              <p className="cambio">
                Taxa de câmbio aplicada:{' '}
                {dados.fx.rates.map((taxa, i) => (
                  <span key={taxa.base}>
                    {/* Sem separador as taxas se colavam: "…15:06)USD 5.67". */}
                    {i > 0 && ' · '}
                    {taxa.base} {taxa.rate} ({formatarInstante(taxa.fetched_at)})
                    {taxa.stale && <em> — taxa desatualizada</em>}
                  </span>
                ))}
              </p>
            )}

            {dados.failures.length > 0 && (
              <ul className="falhas">
                {dados.failures.map((falha) => (
                  <li key={falha.provider}>
                    {falha.provider} ({falha.markets.join(', ')}): {falha.reason}
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </QueryBoundary>
    </section>
  )
}
