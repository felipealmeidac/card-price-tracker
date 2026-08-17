"""Instantes na fronteira da API carregam fuso.

Sem isto, ``"2026-08-17T16:41:03"`` sai do backend e o JavaScript o lê como hora
local: no Brasil, três horas adiantado. O erro é silencioso e plausível — nenhum
campo fica vazio, só errado.
"""

from datetime import UTC, datetime, timedelta

from pydantic import BaseModel

from app.api.tempo import InstanteUtc, marcar_utc


class _Modelo(BaseModel):
    quando: InstanteUtc
    talvez: InstanteUtc | None


def test_instante_ingenuo_sai_marcado_como_utc() -> None:
    modelo = _Modelo(quando=datetime(2026, 8, 17, 16, 41, 3), talvez=None)

    assert modelo.model_dump_json() == (
        '{"quando":"2026-08-17T16:41:03Z","talvez":null}'
    )


def test_instante_ja_ciente_nao_e_reinterpretado() -> None:
    """Carimbar UTC num valor que já tem fuso mudaria o instante."""
    fuso = UTC
    original = datetime(2026, 8, 17, 16, 41, 3, tzinfo=fuso) - timedelta(hours=3)

    assert marcar_utc(original) is original


def test_o_esquema_continua_declarando_data_e_hora() -> None:
    """Serializar como string crua perderia o `format` que o contrato publica."""
    esquema = _Modelo.model_json_schema(mode="serialization")["properties"]

    assert esquema["quando"]["format"] == "date-time"
    assert any(
        alternativa.get("format") == "date-time"
        for alternativa in esquema["talvez"]["anyOf"]
    )
