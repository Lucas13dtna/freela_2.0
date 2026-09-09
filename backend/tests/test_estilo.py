"""O filtro que tira o travessão do texto redigido pela IA.

Pedido do Lucas em 09/09/2026: `" — "` vira `", "`, porque o travessão entre
espaços é a marca registrada de texto gerado, e um cliente que já leu dez
propostas assim reconhece o padrão antes de ler o conteúdo.

O teste que importa mais aqui é o do STREAMING. A redação chega em pedaços que
quebram em qualquer lugar, e ` — ` costuma chegar partido — `" —"` num pedaço,
`" isso"` no seguinte. Um filtro aplicado pedaço a pedaço não veria padrão
nenhum e deixaria o travessão passar inteiro, enquanto o teste de texto pronto
continuaria verde.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine

from freela import config
from freela.db.models import Lead, Platform
from freela.db.session import set_setting
from freela.services import ai
from freela.services.estilo import filtrar_stream, sem_travessoes


class TestOTravessaoVaiEmbora:
    def test_o_caso_do_pedido(self):
        assert (
            sem_travessoes("Vi seu briefing — é exatamente o que faço.")
            == "Vi seu briefing, é exatamente o que faço."
        )

    @pytest.mark.parametrize("traco", ["—", "–", "―"])
    def test_os_tres_tracos_longos(self, traco):
        """O modelo alterna entre eles. Pegar só o primeiro deixaria passar o
        mesmo padrão com outro código de caractere."""
        assert sem_travessoes(f"a {traco} b") == "a, b"

    def test_varios_no_mesmo_texto(self):
        assert sem_travessoes("a — b — c") == "a, b, c"

    def test_rodar_duas_vezes_da_o_mesmo(self):
        uma = sem_travessoes("a — b")
        assert sem_travessoes(uma) == uma

    def test_texto_sem_travessao_sai_intacto(self):
        original = "Olá Sarah, faço vídeos explicativos há 8 anos."
        assert sem_travessoes(original) == original


class TestNaoPontuaDuasVezes:
    """`"algo, — mais"` viraria `"algo, , mais"`, que grita mais que o
    travessão que estávamos escondendo."""

    @pytest.mark.parametrize("sinal", [",", ";", ":", ".", "!", "?"])
    def test_depois_de_pontuacao_so_sobra_o_espaco(self, sinal):
        assert sem_travessoes(f"algo{sinal} — mais") == f"algo{sinal} mais"


class TestOQueEleNaoPodeTocar:
    def test_intervalo_numerico(self):
        """`5—10` é intervalo, não pausa: virar "5, 10" mudaria o número."""
        assert sem_travessoes("Entrego em 5—10 dias.") == "Entrego em 5—10 dias."

    def test_travessao_colado_entre_palavras(self):
        assert sem_travessoes("teste—de—colagem") == "teste—de—colagem"

    def test_marcador_de_lista_no_inicio_da_linha(self):
        """Virar ", roteiro" quebraria a lista."""
        texto = "Entrego:\n— roteiro\n— animação"
        assert sem_travessoes(texto) == texto

    def test_marcador_indentado_tambem(self):
        texto = "Entrego:\n  — roteiro"
        assert sem_travessoes(texto) == texto

    def test_nao_gruda_paragrafos(self):
        """Um travessão no fim da linha não pode juntar as duas linhas."""
        texto = "primeira linha —\nsegunda linha"
        assert "\n" in sem_travessoes(texto)


class TestOStreaming:
    """Onde o filtro ingênuo falharia."""

    def test_o_travessao_partido_entre_pedacos(self):
        pedacos = ["Vi seu briefing", " —", " é o que faço."]
        assert "".join(filtrar_stream(pedacos)) == "Vi seu briefing, é o que faço."

    def test_partido_no_pior_lugar_possivel(self):
        """Um caractere por pedaço: nenhum deles contém o padrão inteiro."""
        texto = "abc — def"
        assert "".join(filtrar_stream(list(texto))) == "abc, def"

    def test_nada_se_perde_no_caminho(self):
        pedacos = ["Olá Sarah,", " faço vídeos", " explicativos."]
        assert "".join(filtrar_stream(pedacos)) == "Olá Sarah, faço vídeos explicativos."

    def test_texto_terminando_em_espaco_nao_some(self):
        assert "".join(filtrar_stream(["fim ", " "])) == "fim  "

    def test_stream_vazio(self):
        assert "".join(filtrar_stream([])) == ""

    def test_o_resultado_e_o_MESMO_do_texto_pronto(self):
        """A invariante: filtrar em pedaços não pode diferir de filtrar tudo de
        uma vez — senão o que você lê na tela não é o que seria enviado."""
        texto = "Olá — vi o briefing, — e entrego em 5—10 dias.\n— item"
        for corte in range(1, len(texto)):
            pedacos = [texto[:corte], texto[corte:]]
            assert "".join(filtrar_stream(pedacos)) == sem_travessoes(texto), (
                f"divergiu com o corte em {corte}"
            )


class TestARedacaoPassaPeloFiltro:
    """A costura: não basta o filtro existir, ele tem que estar no caminho.

    Este é o teste que pega alguém remover a linha do `draft_proposal_stream`
    sem querer — os testes acima continuariam todos verdes.
    """

    @pytest.fixture
    def redacao(self, monkeypatch):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
        SQLModel.metadata.create_all(engine)
        with Session(engine) as s:
            s.add(Platform(id=1, name="workana", currency="BRL"))
            for chave, valor in config.DEFAULT_SETTINGS.items():
                set_setting(s, chave, valor)
            set_setting(s, "ai_enabled", True)
            set_setting(s, "ai_api_key", "sk-de-mentira")
            s.add(
                Lead(
                    id=1,
                    platform_id=1,
                    external_id="x",
                    title="Vídeo explicativo",
                    description="Somos um SaaS B2B.",
                    url="https://exemplo/x",
                )
            )
            s.commit()

        monkeypatch.setattr(ai, "get_engine", lambda: engine)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

        class Uso:
            input_tokens = 10
            output_tokens = 5

        class Final:
            usage = Uso()

        class Stream:
            #: Parte o travessão entre pedaços, como o streaming real faz.
            text_stream = ["Vi seu briefing", " —", " é o que faço."]

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def get_final_message(self):
                return Final()

        class Mensagens:
            def stream(self, **_kw):
                return Stream()

        class Cliente:
            messages = Mensagens()

        monkeypatch.setattr(ai, "_client", lambda _s: Cliente())
        return engine

    def test_o_texto_chega_sem_travessao(self, redacao):
        texto = "".join(ai.draft_proposal_stream(1, 1500.0))
        assert texto == "Vi seu briefing, é o que faço."
        assert "—" not in texto
