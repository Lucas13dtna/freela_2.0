"""Backend do MoveSet Freelas.

Roda como processo filho do app Flutter, em 127.0.0.1. O Flutter aguarda o
`/health` responder antes de exibir a janela.

O app passou a se chamar "MoveSet Freelas" (era "Freela Copilot 2.0"), mas só o
NOME MUDOU. Três identificadores continuam com a grafia antiga porque são chaves,
não rótulos, e trocá-los quebraria dados que já existem:

  * ``config.APP_DIR_NAME = "Freela_Copilot_2"`` — é onde o banco de produção
    mora. Renomear apagaria leads, fila, ajustes e a chave da IA do mapa.
  * ``outbox: source_app = "freela_copilot"`` — metade da identidade
    ``(source_app, external_id)`` na MoveSet Metrics. Trocar faria os 67
    contratos já entregues entrarem de novo, como se fossem outros.
  * o prefixo ``freela_copilot:`` da ``idempotency_key`` em ``followup`` — mesma
    história, no nível do evento.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from freela import config
from freela.api.events import bus
from freela.api.routes import router
from freela.browser import BrowserBlocked, ManualHold, browser
from freela.db.session import init_db
from freela.platforms.base import ChallengeDetected, NotLoggedIn

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
)
log = logging.getLogger("freela")


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_dirs()
    init_db()
    log.info("banco pronto em %s", config.DB_PATH)

    # Resolve propostas presas em 'sending' de um envio que foi interrompido
    # (o backend fechou no meio). Sem isso, o lead nunca vira 'aplicado' e o
    # projeto reaparece na busca como se estivesse aberto.
    from sqlmodel import Session

    from freela.db.session import get_engine, get_setting
    from freela.services.followup import sweep_auto_lost
    from freela.services.poller import supervisor
    from freela.services.leads import rescore_all
    from freela.services.queue import recover_orphaned_sends

    with Session(get_engine()) as session:
        n = recover_orphaned_sends(session)
        if n:
            log.warning("%d envio(s) interrompido(s) marcado(s) para revisão", n)

        # O ajuste da janela vale desde o início. O `_offscreen` nasce False, e
        # quem sobe o Chrome sem informar nada (`begin_manual`, `session_pages`)
        # usaria esse False: a janela ficaria à vista, com o ajuste ligado, até
        # o app fechar, porque com o Chrome aberto o `start()` não faz nada.
        await browser.set_offscreen(bool(get_setting(session, "browser_offscreen")))

        # Assume a derrota do que passou do prazo sem notícia. Roda também em
        # `GET /sent`, que é onde ela quase sempre acontece; aqui é para o caso
        # do app ficar aberto por dias sem ninguém abrir a aba Fila.
        perdidas = sweep_auto_lost(session)
        if perdidas:
            log.info("%d proposta(s) marcada(s) como perdida por tempo", perdidas)

        # REPONTUA tudo. O score é dado DERIVADO, não um fato gravado.
        #
        # Ele depende de coisas que mudam sem ninguém tocar num lead: o frescor
        # decai com as horas, e os ajustes de pontuação podem ter mudado desde a
        # última busca — inclusive por uma MIGRAÇÃO que acabou de rodar duas
        # linhas acima, em `init_db`.
        #
        # Foi exatamente esse o sintoma em 09/09/2026: a penalidade de
        # concorrência da Upwork foi semeada, os ajustes estavam certos no
        # banco, e a tela continuava mostrando projetos com 50 propostas no topo
        # — porque os scores eram os de antes. "Mudei o ajuste e nada aconteceu"
        # é o modo de falha que este app documenta ter pago caro mais de uma vez.
        #
        # Barato: é computação pura sobre os leads visíveis, sem rede. O poller
        # já repontua tudo a cada ciclo, então isto não é um comportamento novo
        # — só deixa de depender de um ciclo acontecer.
        try:
            repontuados = rescore_all(session)
            if repontuados:
                log.info("%d lead(s) repontuado(s) na abertura", repontuados)
        except Exception:
            log.exception("falha ao repontuar na abertura")

        # Liga os pollers habilitados nos Ajustes. Dirigido pelo SETTING e não
        # por rota, para não criar um segundo interruptor que possa divergir.
        supervisor.reconcile(session)

        # O bot do Telegram (propostas pelo celular), se estiver configurado.
        from freela.services.telegram_bot import bot as telegram_bot

        telegram_bot.reconcile(session)

    yield
    telegram_bot.stop()
    # Os pollers ANTES do navegador: um ciclo acordando com o Chrome já fechado
    # falharia no meio de uma varredura, e o log terminaria com um erro que não
    # aconteceu de verdade.
    await supervisor.stop_all()
    # O navegador é caro de largar aberto: fecha explicitamente. O v1 dependia
    # de um sys.exit() numa worker thread, o que nem sempre matava o Chrome.
    await browser.stop()
    log.info("backend encerrado")


app = FastAPI(title="MoveSet Freelas", version="2.0.0", lifespan=lifespan)

# SEM CORS de propósito. O cliente é o Flutter DESKTOP (dart:io), que não é um
# navegador e não manda header Origin — logo não precisa de CORS nenhum. Um
# `allow_origins=["*"]` aqui seria só um furo: como o backend escuta em
# localhost, qualquer página aberta no navegador do usuário poderia fazer
# `fetch('http://127.0.0.1:8765/settings')` e LER a resposta (incluindo a chave
# da API). Sem o header Access-Control-Allow-Origin, o navegador bloqueia a
# leitura cross-origin — que é exatamente o que queremos.


app.include_router(router)


# ---------------------------------------------------------------------------
# Falhas de plataforma viram respostas com significado, num lugar só.
#
# Antes, cada rota que tocava o navegador repetia o mesmo `except NotLoggedIn`
# — e as rotas que esqueciam (a maioria) devolviam 500 genérico para uma sessão
# expirada. Tratar aqui garante que TODA rota, inclusive as que ainda nem
# existem, responda a mesma coisa para a mesma causa.
# ---------------------------------------------------------------------------


@app.exception_handler(NotLoggedIn)
async def _not_logged_in(request: Request, exc: NotLoggedIn) -> JSONResponse:
    # 401 e NÃO 502: a UI trata isso de forma especial, oferecendo o login. Sem
    # essa distinção o app diria "0 leads" e você acharia que não há trabalho —
    # quando na verdade a sessão expirou.
    await bus.log(f"Sessão expirada na {exc.platform}.", level="error")
    return JSONResponse(
        status_code=401,
        content={
            "detail": {
                "error": "not_logged_in",
                "platform": exc.platform,
                "login_url": exc.login_url,
                "message": str(exc),
            }
        },
    )


@app.exception_handler(ChallengeDetected)
async def _challenge(request: Request, exc: ChallengeDetected) -> JSONResponse:
    """Um desafio ABRE O DISJUNTOR — não é só um erro de requisição.

    O tratamento vive aqui, e não em cada rota, porque a regra é do app inteiro:
    detectou desafio numa plataforma, para tudo NAQUELA plataforma. A automação
    dela só volta quando o Lucas disser que resolveu.

    O bloqueio é por plataforma, e não global, desde que passaram a existir
    duas: a Upwork interpõe desafio muito mais que a Workana, e um captcha lá
    pararia a fila da Workana junto — sem que nada na Workana tivesse
    acontecido.
    """
    evidencia = await browser.screenshot_evidence("rota")
    browser.block(f"desafio da {exc.platform} ({exc.evidence})", platform=exc.key)
    await bus.log(f"BLOQUEIO: {exc}", level="error")
    await bus.status_changed()
    return JSONResponse(
        status_code=423,  # Locked
        content={
            "detail": {
                "error": "challenge",
                "platform": exc.platform,
                "platform_key": exc.key,
                "evidence": exc.evidence,
                "url": exc.url,
                "screenshot": evidencia,
                "message": str(exc),
            }
        },
    )


@app.exception_handler(BrowserBlocked)
async def _blocked(request: Request, exc: BrowserBlocked) -> JSONResponse:
    return JSONResponse(
        status_code=423,
        content={
            "detail": {
                "error": "blocked",
                "reason": exc.reason,
                "until": exc.until.isoformat() if exc.until else None,
                "message": str(exc),
            }
        },
    )


@app.exception_handler(ManualHold)
async def _manual_hold(request: Request, exc: ManualHold) -> JSONResponse:
    return JSONResponse(
        status_code=409,
        content={"detail": {"error": "manual_hold", "message": str(exc)}},
    )


@app.get("/health")
async def health() -> dict[str, object]:
    return {
        "status": "ok",
        "version": "2.0.0",
        "data_dir": str(config.DATA_DIR),
        "db": str(config.DB_PATH),
    }


@app.post("/shutdown")
async def shutdown() -> dict[str, object]:
    """Fecha o navegador COM GRAÇA. O app chama isto antes de matar o processo.

    É o que preserva o login da Workana entre execuções. O Chromium só grava os
    cookies no disco quando fecha direito — e no Windows **não existe SIGTERM**:
    o `Process.kill()` do Flutter é um TerminateProcess, então o `lifespan` de
    shutdown do uvicorn NUNCA roda e o `browser.stop()` daqui de baixo nunca
    acontecia.

    O efeito era pior que perder cookies: o Chromium sobrevivia como ÓRFÃO,
    continuava segurando o lock do perfil, e a execução seguinte não conseguia
    usar o perfil — daí o "faça login de novo" a cada reinício, mesmo com o
    `workana_session` intacto no disco.

    Com o navegador já fechado aqui, matar o Python depois é inofensivo.

    Os POLLERS param ANTES do navegador, e a ordem não é detalhe: entre este
    shutdown e o `Process.kill()` do Flutter existe uma janela de segundos, e um
    poller que acordasse nela subiria o Chrome de novo. O resultado seria
    exatamente o órfão que o parágrafo acima descreve — segurando o lock do
    perfil, com o Python já morto e ninguém para fechá-lo.
    """
    from freela.services.poller import supervisor
    from freela.services.telegram_bot import bot as telegram_bot

    await supervisor.stop_all()
    # O bot também: um "Analisar" tocado no celular nesta janela abriria o
    # Chrome de novo — o mesmo órfão do parágrafo acima.
    await telegram_bot.stop_and_wait()
    await browser.stop()
    log.info("navegador fechado a pedido do app; seguro matar o processo agora")
    return {"ok": True}
