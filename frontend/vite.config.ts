import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    // Escuta em todas as interfaces para que o aparelho Android consiga
    // alcançar a interface durante o desenvolvimento na rede local.
    host: true,
    port: 5173,
  },
})
