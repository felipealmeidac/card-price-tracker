/**
 * Casca da aplicação: navegação entre as quatro telas.
 *
 * Sem biblioteca de rotas. As telas são quatro e duas delas são detalhamentos
 * de uma carta escolhida — um estado local expressa isso inteiro, e uma
 * dependência a mais precisaria justificar o que ela acrescentaria. A
 * consequência assumida é que não há URL por tela nem botão "voltar" do
 * navegador; se a embalagem Android (task 18) precisar do botão físico de
 * voltar, é aqui que ele entra.
 */

import { useState } from 'react'

import { ComparisonView } from './views/ComparisonView'
import { HistoryView } from './views/HistoryView'
import { SearchView } from './views/SearchView'
import { WishlistView } from './views/WishlistView'

type Tela = 'busca' | 'lista' | 'comparacao' | 'historico'

export function App() {
  const [tela, setTela] = useState<Tela>('busca')
  const [printId, setPrintId] = useState<number | null>(null)

  function abrirComparacao(id: number): void {
    setPrintId(id)
    setTela('comparacao')
  }

  function abrirHistorico(id: number): void {
    setPrintId(id)
    setTela('historico')
  }

  return (
    <div className="aplicacao">
      <header>
        <h1>Card Price Tracker</h1>
        <nav aria-label="Telas">
          <button type="button" onClick={() => setTela('busca')}>
            Buscar
          </button>
          <button type="button" onClick={() => setTela('lista')}>
            Lista de desejos
          </button>
          {printId !== null && (
            <>
              <button type="button" onClick={() => setTela('comparacao')}>
                Comparação
              </button>
              <button type="button" onClick={() => setTela('historico')}>
                Histórico
              </button>
            </>
          )}
        </nav>
      </header>

      <main>
        {tela === 'busca' && <SearchView aoSelecionar={abrirComparacao} />}
        {tela === 'lista' && <WishlistView aoSelecionar={abrirHistorico} />}
        {tela === 'comparacao' && printId !== null && (
          <ComparisonView printId={printId} />
        )}
        {tela === 'historico' && printId !== null && (
          <HistoryView printId={printId} />
        )}
      </main>
    </div>
  )
}
