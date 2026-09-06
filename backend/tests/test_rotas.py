"""Ordem de declaração das rotas — onde caminho literal e parâmetro colidem.

O FastAPI casa por PADRÃO de caminho, na ordem de declaração, e só valida os
tipos depois. Então `/proposals/decided` casa tanto com a rota literal quanto
com `/proposals/{proposal_id}`, e quem for declarada primeiro vence.

O que torna isso digno de um teste é o SINTOMA quando a ordem quebra. A rota
literal não vira 404 — vira **405 Method Not Allowed**, porque o caminho casou
com `PATCH /proposals/{proposal_id}` e só o método não bateu. Foi exatamente o
que a tela do Histórico mostrou ("Não foi possível carregar o histórico: Method
Not Allowed"), e nada nessa mensagem aponta para ordem de rotas.

Inspeciona o `router` de origem, e não `app.router.routes`: esta versão do
FastAPI não achata as rotas incluídas na aplicação (guarda um `_IncludedRouter`
preguiçoso), e é no router de origem que a ordem de declaração vive de qualquer
forma. Nada de servidor, nada de banco.
"""

from __future__ import annotations

import pytest
from fastapi.routing import APIRoute

from freela.api.routes import router

ROTAS: list[APIRoute] = [r for r in router.routes if isinstance(r, APIRoute)]


def _indice(caminho: str) -> int:
    for i, r in enumerate(ROTAS):
        if r.path == caminho:
            return i
    raise AssertionError(f"rota {caminho!r} não existe")


def test_historico_vem_antes_da_rota_com_parametro():
    assert _indice("/proposals/decided") < _indice("/proposals/{proposal_id}")


def test_o_caminho_literal_resolve_para_o_historico():
    """A prova direta: é `read_decided` que atende `GET /proposals/decided`.

    Usa o padrão compilado, que é o mesmo critério do roteador em tempo de
    execução — comparar strings de caminho não pegaria a colisão.
    """
    for r in ROTAS:
        if r.path_regex.match("/proposals/decided") and "GET" in r.methods:
            assert r.endpoint.__name__ == "read_decided"
            return
    raise AssertionError("nenhuma rota GET atende /proposals/decided")


def test_a_rota_do_historico_existe_com_o_verbo_certo():
    """Guarda o contrato que o Flutter consome (`api.decided`)."""
    (rota,) = [r for r in ROTAS if r.path == "/proposals/decided"]
    assert rota.methods == {"GET"}


@pytest.mark.parametrize(
    "literal, parametrizada",
    [("/proposals/decided", "/proposals/{proposal_id}")],
)
def test_a_colisao_existe_mesmo(literal, parametrizada):
    """Sem isto, os testes acima poderiam passar por acidente.

    Se um dia a rota parametrizada mudar de forma e deixar de casar com o
    caminho literal, a ordem para de importar — e este teste avisa que a guarda
    virou decorativa, em vez de continuar dando uma falsa sensação de proteção.
    """
    param = next(r for r in ROTAS if r.path == parametrizada)
    assert param.path_regex.match(literal), (
        "a colisão sumiu: os testes de ordem acima não protegem mais nada"
    )
