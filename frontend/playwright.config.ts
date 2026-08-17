/**
 * Configuração da suíte ponta a ponta.
 *
 * Sobe a aplicação inteira — coletor e interface — contra um banco preparado por
 * `backend/scripts/preparar_e2e.py`. Esse banco deixa os provedores ao vivo em
 * quarentena, então **nenhuma requisição externa sai durante a suíte**: ela roda
 * igual com ou sem internet, e sem gastar o orçamento de ritmo das lojas.
 *
 * A consequência assumida: o E2E não vê nenhuma linha com preço vindo de fonte
 * ao vivo. Não é o que ele existe para vigiar. O que ele vigia é a regressão do
 * silêncio — uma loja sumir da tabela em vez de aparecer com um status —, e essa
 * é observável sem rede.
 */

import { defineConfig, devices } from '@playwright/test'

const INTERFACE = 'http://127.0.0.1:5173'
const COLETOR = 'http://127.0.0.1:8000'

const BANCO = 'e2e.db'

export default defineConfig({
  testDir: './e2e',
  // O banco é preparado por `e2e/preparar.mjs`, encadeado no script npm — e
  // NÃO por `globalSetup`: o Playwright sobe os servidores antes de chamar o
  // setup, então nesse ponto o uvicorn já segura o arquivo.
  fullyParallel: false,
  // Um trabalhador só: os dois servidores compartilham um banco SQLite, e
  // testes concorrentes disputariam a mesma lista de desejos.
  workers: 1,
  reporter: [['list']],
  timeout: 30_000,

  use: {
    baseURL: INTERFACE,
    trace: 'retain-on-failure',
  },

  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'] } },
  ],

  webServer: [
    {
      // A fábrica é a mesma que os testes de integração montam — subir por um
      // caminho diferente provaria outra coisa.
      command:
        '.venv\\Scripts\\python.exe -m uvicorn app.main:criar_app --factory --host 127.0.0.1 --port 8000',
      cwd: '../backend',
      env: { CPT_DATABASE_URL: `sqlite+aiosqlite:///./${BANCO}` },
      url: `${COLETOR}/api/health`,
      // Nunca reaproveitar: um servidor de outra execução aponta para outro
      // banco, e a suíte passaria a testar dados que não são os dela.
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: 'npm run dev -- --port 5173 --strictPort',
      url: INTERFACE,
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
})
