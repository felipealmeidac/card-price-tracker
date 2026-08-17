/**
 * Tela de histórico.
 *
 * Com menos de dois pontos a tela **não desenha gráfico**. Uma linha de um ponto
 * só, ou um gráfico vazio, sugere "o preço não mudou" — que é uma afirmação
 * sobre o mercado, e não sobre o que medimos. Dizer "ainda não há histórico
 * suficiente" é a única leitura honesta (R8.3).
 *
 * A legenda é montada aqui, e não deixada só ao Recharts, porque ela é o que
 * torna as séries legíveis quando o SVG não pode ser lido — em teste, em leitor
 * de tela, ou numa tela estreita demais para os rótulos internos.
 */

import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'

import { obterHistorico } from '../api/client'
import type { Serie } from '../api/schemas'
import { QueryBoundary } from '../components/QueryBoundary'
import { formatarInstante, formatarReal } from '../formato'

const PERIODOS = [30, 90, 365] as const
type Periodo = (typeof PERIODOS)[number]

const CORES = ['#2563eb', '#16a34a', '#d97706', '#dc2626', '#7c3aed', '#0891b2']

interface Props {
  printId: number
}

/**
 * As séries chegam separadas por mercado; o Recharts desenha a partir de linhas
 * com um instante comum. A junção é por carimbo — dois mercados coletados na
 * mesma varredura compartilham o ponto no eixo x.
 */
function juntarPorInstante(series: Serie[]): Record<string, string | number>[] {
  const porInstante = new Map<string, Record<string, string | number>>()

  for (const serie of series) {
    for (const ponto of serie.points) {
      const existente = porInstante.get(ponto.collected_at) ?? {
        quando: ponto.collected_at,
      }
      existente[serie.market] = Number(ponto.amount_brl)
      porInstante.set(ponto.collected_at, existente)
    }
  }

  return [...porInstante.values()].sort((a, b) =>
    String(a.quando).localeCompare(String(b.quando)),
  )
}

export function HistoryView({ printId }: Props) {
  const [dias, setDias] = useState<Periodo>(90)

  const historico = useQuery({
    queryKey: ['historico', printId, dias],
    queryFn: () => obterHistorico(printId, dias),
  })

  return (
    <section className="tela">
      <h2>Histórico de preços</h2>

      <div className="formulario">
        <label htmlFor="periodo">Período</label>
        <select
          id="periodo"
          value={String(dias)}
          onChange={(evento) => setDias(Number(evento.target.value) as Periodo)}
        >
          {PERIODOS.map((cada) => (
            <option key={cada} value={String(cada)}>
              {cada} dias
            </option>
          ))}
        </select>
      </div>

      <QueryBoundary consulta={historico}>
        {(dados) =>
          dados.insufficient ? (
            <p className="vazio">
              Ainda não há histórico suficiente para desenhar um gráfico — são
              necessários pelo menos dois preços no período escolhido.
            </p>
          ) : (
            <>
              {dados.stats && (
                <dl className="estatisticas">
                  <dt>Mínimo</dt>
                  <dd>{formatarReal(dados.stats.min)}</dd>
                  <dt>Máximo</dt>
                  <dd>{formatarReal(dados.stats.max)}</dd>
                  <dt>Mais recente</dt>
                  <dd>{formatarReal(dados.stats.latest)}</dd>
                </dl>
              )}

              <ul className="legenda" aria-label="Séries do gráfico">
                {dados.series.map((serie, indice) => (
                  <li key={serie.market}>
                    <span
                      className="marca"
                      style={{ background: CORES[indice % CORES.length] }}
                    />
                    {serie.market} ({serie.points.length} pontos)
                  </li>
                ))}
              </ul>

              <div className="grafico">
                <ResponsiveContainer width="100%" height={280}>
                  <LineChart data={juntarPorInstante(dados.series)}>
                    <CartesianGrid strokeDasharray="3 3" />
                    <XAxis dataKey="quando" tickFormatter={formatarInstante} />
                    <YAxis />
                    {/* O Recharts entrega o rótulo como ReactNode; converter
                        para texto antes é o que mantém o formatador com uma
                        assinatura só, usada igual aqui e no eixo. */}
                    <Tooltip labelFormatter={(rotulo) => formatarInstante(String(rotulo))} />
                    <Legend />
                    {dados.series.map((serie, indice) => (
                      <Line
                        key={serie.market}
                        type="monotone"
                        dataKey={serie.market}
                        stroke={CORES[indice % CORES.length]}
                        connectNulls
                      />
                    ))}
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </>
          )
        }
      </QueryBoundary>
    </section>
  )
}
