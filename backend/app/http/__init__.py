"""Infraestrutura HTTP: identidade, ritmo e política de acesso."""

# Identidade única e honesta em toda requisição de saída (R5.12).
#
# Nunca imitamos navegador nem outro rastreador, e nunca a alteramos em resposta
# a um bloqueio. Um bloqueio é uma recusa declarada; contorná-lo trocando de
# identidade é exatamente o que transforma bloqueio leve em permanente — e
# tornaria o projeto indistinguível de um raspador abusivo.
USER_AGENT = "CardPriceTracker/0.1 (comparador pessoal de precos de card games)"
