"""A interface vive noutra origem — sem CORS ela não fala com o coletor.

Este arquivo nasceu de um defeito que 330 testes não pegaram: nenhum deles usa
navegador. O backend era testado por transporte ASGI e o frontend por cliente
dublê, e nos dois casos não existe origem para cruzar. No navegador existe, e a
aplicação inteira ficava muda.

A lista de origens é explícita de propósito. Esta API não tem autenticação: com
`*`, qualquer página que o usuário abrisse poderia ler a lista de desejos dele e
disparar coletas contra as lojas em nome dele.
"""

import httpx

ORIGEM_DA_INTERFACE = "http://localhost:5173"


async def _cliente(fabrica_de_sessoes) -> httpx.AsyncClient:
    from app.composicao import Componentes
    from app.config import Settings
    from app.main import criar_app

    componentes = Componentes.para_testes(Settings(), fabrica_de_sessoes, [])
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=criar_app(componentes)),
        base_url="http://teste",
    )


async def test_a_origem_da_interface_e_liberada(
    semeado, fabrica_de_sessoes
) -> None:
    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.get(
            "/api/games", headers={"origin": ORIGEM_DA_INTERFACE}
        )

    assert resposta.status_code == 200
    assert (
        resposta.headers["access-control-allow-origin"] == ORIGEM_DA_INTERFACE
    )


async def test_uma_origem_qualquer_nao_e_liberada(
    semeado, fabrica_de_sessoes
) -> None:
    """Uma página aleatória não pode ler a lista de desejos do usuário."""
    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.get(
            "/api/games", headers={"origin": "https://site-qualquer.example"}
        )

    assert "access-control-allow-origin" not in resposta.headers


async def test_a_verificacao_previa_autoriza_os_metodos_usados(
    semeado, fabrica_de_sessoes
) -> None:
    """POST com corpo JSON e DELETE disparam preflight — precisam passar."""
    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.request(
            "OPTIONS",
            "/api/wishlist",
            headers={
                "origin": ORIGEM_DA_INTERFACE,
                "access-control-request-method": "POST",
                "access-control-request-headers": "content-type",
            },
        )

    assert resposta.status_code == 200
    permitidos = resposta.headers["access-control-allow-methods"]
    assert "POST" in permitidos
    assert "DELETE" in permitidos


async def test_credenciais_nao_sao_liberadas(semeado, fabrica_de_sessoes) -> None:
    """Não há cookie nem sessão; liberar credenciais só ampliaria a superfície."""
    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.get(
            "/api/games", headers={"origin": ORIGEM_DA_INTERFACE}
        )

    assert "access-control-allow-credentials" not in resposta.headers
