/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react()],
  server: {
    // Escuta em todas as interfaces para que o aparelho Android consiga
    // alcançar a interface durante o desenvolvimento na rede local.
    host: true,
    port: 5173,
  },
  test: {
    // jsdom, e não node: os testes tocam localStorage e renderizam componentes.
    environment: 'jsdom',
    setupFiles: ['./tests/setup.ts'],
    include: ['tests/**/*.test.{ts,tsx}'],
  },
})
