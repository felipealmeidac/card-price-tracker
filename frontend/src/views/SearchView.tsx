/**
 * Tela de busca.
 *
 * O limiar de três caracteres é a regra que dá forma a tudo aqui (R1.5): abaixo
 * dele nenhuma requisição sai. Uma busca por tecla digitada gastaria o orçamento
 * de ritmo das fontes e devolveria ruído — "r" casa com meio catálogo.
 *
 * Cada resultado mostra edição, número, idioma e acabamento porque sem eles duas
 * impressões da mesma carta ficam indistinguíveis, e é justamente entre elas que
 * o preço varia de duas a cinco vezes (R1.6).
 */

import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'

import { buscarCartas, listarJogos } from '../api/client'
import { QueryBoundary } from '../components/QueryBoundary'

const MINIMO_DE_CARACTERES = 3
const ATRASO_PADRAO_MS = 350
/** O catálogo do Riftbound não expõe idioma — buscar em português não acha nada. */
const JOGO_SO_EM_INGLES = 'RFT'

interface Props {
  aoSelecionar: (printId: number) => void
  /** Injetável para o teste não depender do relógio. */
  atrasoMs?: number
}

export function SearchView({
  aoSelecionar,
  atrasoMs = ATRASO_PADRAO_MS,
}: Props) {
  const [termo, setTermo] = useState('')
  const [termoAdiado, setTermoAdiado] = useState('')
  const [jogo, setJogo] = useState('MTG')

  useEffect(() => {
    if (atrasoMs === 0) {
      setTermoAdiado(termo)
      return
    }
    const relogio = setTimeout(() => setTermoAdiado(termo), atrasoMs)
    return () => clearTimeout(relogio)
  }, [termo, atrasoMs])

  const jogos = useQuery({ queryKey: ['jogos'], queryFn: listarJogos })

  const curto = termoAdiado.trim().length < MINIMO_DE_CARACTERES
  const busca = useQuery({
    queryKey: ['busca', jogo, termoAdiado],
    queryFn: () => buscarCartas(termoAdiado.trim(), jogo),
    // `enabled` é onde a R1.5 vira código: sem ele o TanStack dispararia a
    // consulta a cada tecla e a validação viraria só uma mensagem na tela.
    enabled: !curto,
  })

  return (
    <section className="tela">
      <h2>Buscar cartas</h2>

      <div className="formulario">
        <label htmlFor="jogo">Jogo</label>
        <select
          id="jogo"
          value={jogo}
          onChange={(evento) => setJogo(evento.target.value)}
        >
          {(jogos.data ?? []).map((cada) => (
            <option key={cada.code} value={cada.code}>
              {cada.name}
            </option>
          ))}
        </select>

        <label htmlFor="termo">Nome da carta</label>
        <input
          id="termo"
          type="search"
          value={termo}
          placeholder="Raio, Lightning Bolt…"
          onChange={(evento) => setTermo(evento.target.value)}
        />
      </div>

      {jogo === JOGO_SO_EM_INGLES && (
        <p className="aviso">
          O catálogo de Riftbound aceita busca <strong>somente em inglês</strong>.
        </p>
      )}

      {curto ? (
        <p className="dica">Digite pelo menos 3 caracteres para buscar.</p>
      ) : (
        <QueryBoundary consulta={busca}>
          {(resultado) =>
            resultado.items.length === 0 ? (
              <p className="vazio">Nenhuma carta encontrada para “{termoAdiado}”.</p>
            ) : (
              <>
                {resultado.truncated && (
                  <p className="aviso">
                    Mostrando {resultado.items.length} de muitos resultados —
                    refine a busca para ver o restante.
                  </p>
                )}
                <ul className="resultados">
                  {resultado.items.map((impressao) => (
                    <li key={impressao.id}>
                      <div className="identidade">
                        <strong>{impressao.name_en}</strong>
                        {impressao.name_pt && <span> · {impressao.name_pt}</span>}
                      </div>
                      <div className="detalhes">
                        <span>{impressao.game}</span>
                        <span>
                          {impressao.set_name} ({impressao.set_code})
                        </span>
                        {impressao.collector_number && (
                          <span>nº {impressao.collector_number}</span>
                        )}
                        <span>{impressao.language}</span>
                        <span>{impressao.finish}</span>
                      </div>
                      <button
                        type="button"
                        onClick={() => aoSelecionar(impressao.id)}
                      >
                        Comparar preços
                      </button>
                    </li>
                  ))}
                </ul>
              </>
            )
          }
        </QueryBoundary>
      )}
    </section>
  )
}
