"""Erros de domínio compartilhados entre serviços.

Vivem aqui, e não dentro de um serviço, porque mais de um os levanta e a camada
de rotas precisa de **um** tipo para capturar. Dois erros homônimos em módulos
diferentes fariam um ``except`` deixar o outro passar como 500.
"""


class ImpressaoDesconhecida(LookupError):
    """Não existe impressão com o id pedido."""
