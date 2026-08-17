/**
 * Tela da lista de desejos.
 *
 * A lista define o **escopo da coleta diária**: o coletor visita o que está aqui
 * e mais nada. O estado vazio precisa dizer isso — sem essa frase a tela parece
 * uma lista de favoritos sem consequência, e o usuário não entende por que o
 * histórico de uma carta nunca cresce (R6.7).
 *
 * "Coletando" vem do backend, não é deduzido de "sem preço": essa dedução
 * continuaria verdadeira depois que a coleta falhasse, e a tela ficaria
 * prometendo para sempre um preço que não vem.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { listarListaDeDesejos, removerDaLista } from '../api/client'
import { QueryBoundary } from '../components/QueryBoundary'
import { formatarInstante, formatarReal } from '../formato'

interface Props {
  aoSelecionar: (printId: number) => void
}

export function WishlistView({ aoSelecionar }: Props) {
  const [recado, setRecado] = useState<string | null>(null)
  const clienteDeConsultas = useQueryClient()

  const lista = useQuery({
    queryKey: ['lista'],
    queryFn: listarListaDeDesejos,
  })

  const remover = useMutation({
    mutationFn: (printId: number) => removerDaLista(printId),
    onSuccess: async () => {
      setRecado('Carta deixou de ser acompanhada. O histórico dela permanece.')
      await clienteDeConsultas.invalidateQueries({ queryKey: ['lista'] })
    },
    onError: (erro: unknown) =>
      setRecado(erro instanceof Error ? erro.message : String(erro)),
  })

  return (
    <section className="tela">
      <h2>Lista de desejos</h2>
      {recado && <p className="recado">{recado}</p>}

      <QueryBoundary consulta={lista}>
        {(dados) =>
          dados.items.length === 0 ? (
            <p className="vazio">
              Nenhuma carta acompanhada. As cartas desta lista são as cartas
              visitadas pela coleta diária das 03:00 — é o que faz o histórico de
              preços delas crescer.
            </p>
          ) : (
            <ul className="entradas">
              {dados.items.map((entrada) => (
                <li key={entrada.print_id}>
                  <div className="identidade">
                    <strong>{entrada.name_en}</strong>
                    {entrada.name_pt && <span> · {entrada.name_pt}</span>}
                    <small>
                      {' '}
                      {entrada.set_name} ({entrada.set_code})
                      {entrada.collector_number && ` nº ${entrada.collector_number}`}
                      {' '}· {entrada.finish}
                    </small>
                  </div>

                  <div className="preco">
                    {entrada.amount_brl !== null ? (
                      <>
                        <strong>{formatarReal(entrada.amount_brl)}</strong>
                        <small>
                          {' '}
                          em {entrada.market} ·{' '}
                          {formatarInstante(entrada.collected_at)}
                        </small>
                      </>
                    ) : entrada.collection_pending ? (
                      <span className="situacao">Coletando agora…</span>
                    ) : (
                      <span className="situacao">Sem preço ainda</span>
                    )}
                  </div>

                  <div className="acoes">
                    <button
                      type="button"
                      onClick={() => aoSelecionar(entrada.print_id)}
                    >
                      Histórico
                    </button>
                    <button
                      type="button"
                      onClick={() => remover.mutate(entrada.print_id)}
                      disabled={remover.isPending}
                    >
                      Parar de acompanhar
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )
        }
      </QueryBoundary>
    </section>
  )
}
