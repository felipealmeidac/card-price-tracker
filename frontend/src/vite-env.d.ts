/// <reference types="vite/client" />

interface ImportMetaEnv {
  /**
   * Endereço do coletor fixado no build. É só o **segundo** na ordem de
   * resolução: o endereço guardado pelo usuário vence, porque ele é decidido
   * depois — no aparelho, onde `localhost` não existe (R10.2, R11.2).
   */
  readonly VITE_API_BASE_URL?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
