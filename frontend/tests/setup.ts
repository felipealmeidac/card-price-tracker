// Registra os matchers de DOM (`toBeInTheDocument` e companhia) no expect do
// Vitest. Sem isto, uma asserção de DOM falha como "não é uma função" — erro
// que aponta para o lugar errado.
import '@testing-library/jest-dom/vitest'

import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

// A limpeza automática da Testing Library só se registra sozinha quando o
// Vitest roda com `globals: true`. Aqui os testes importam tudo explicitamente,
// então ela precisa ser registrada à mão — sem isso o DOM acumula os renders
// dos testes anteriores e as buscas falham com "found multiple elements",
// apontando para o teste errado.
afterEach(cleanup)
