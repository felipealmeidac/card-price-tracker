/**
 * Reconstrói o banco da suíte ponta a ponta.
 *
 * Roda **antes** do Playwright, e não como `globalSetup`: o Playwright sobe os
 * servidores primeiro e só então chama o setup, de modo que o uvicorn já teria o
 * arquivo aberto e nenhuma tentativa de apagá-lo daria certo. O sintoma era um
 * WinError 32 que parecia corrida com a execução anterior e não era — era a
 * execução atual segurando o próprio banco.
 *
 * Reconstruir a cada corrida é o que impede a suíte de depender de quantas vezes
 * já rodou: sem isso a lista de desejos chega povoada da vez passada.
 */

import { spawnSync } from 'node:child_process'

const PYTHON = '.venv\\Scripts\\python.exe'
const BACKEND = '../backend'

const resultado = spawnSync(PYTHON, ['-m', 'scripts.preparar_e2e', 'e2e.db'], {
  cwd: BACKEND,
  encoding: 'utf8',
})

if (resultado.status !== 0) {
  process.stderr.write(
    `preparo do banco de E2E falhou (código ${resultado.status}):\n` +
      `${resultado.stdout ?? ''}\n${resultado.stderr ?? ''}\n`,
  )
  process.exit(1)
}

process.stdout.write(`banco de E2E pronto (impressão ${resultado.stdout.trim()})\n`)
