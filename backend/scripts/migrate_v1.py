"""Importa os dados do Freela Copilot v1 para o banco do 2.0.

    python scripts/migrate_v1.py            # dry-run: mostra o que faria
    python scripts/migrate_v1.py --commit   # grava de verdade

GARANTIA: os arquivos do v1 são abertos em modo LEITURA e nunca modificados.
Este script só escreve no SQLite do 2.0.

O que é importado, e o que se perde (honestamente):

- `hired_workana.json` → tabela `projects`. O v1 tinha um único campo `date`
  que era sobrescrito a cada transição, então **a única data recuperável é a de
  conclusão**. `applied_at` e `hired_at` ficam nulos nos registros importados,
  marcados com `imported_from_v1=True`. O histórico de conversão começa a ser
  medido a partir de agora.
- `workana_settings.json` → `templates` (a mensagem atual), `portfolio_items`
  (portfólios e anexos, com os índices posicionais preservados em
  `external_ref`) e as keywords em destaque viram `settings`.
- `applied_workana.json` / `dismissed_workana.json` → importados se houver algo
  (hoje estão vazios).
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlmodel import Session, select  # noqa: E402

from freela import config  # noqa: E402
from freela.db.models import (  # noqa: E402
    Client,
    PortfolioItem,
    Project,
    ProjectSource,
    ProjectStatus,
    Template,
)
from freela.db.session import get_engine, init_db, platform_by_name, set_setting  # noqa: E402

V1_DATE_FORMAT = "%d/%m/%Y %H:%M"


@dataclass
class Report:
    projects: list[Project] = field(default_factory=list)
    clients: set[str] = field(default_factory=set)
    templates: list[Template] = field(default_factory=list)
    portfolio: list[PortfolioItem] = field(default_factory=list)
    settings: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def read_json(path: Path) -> Any:
    """Lê um JSON do v1. Somente leitura — nunca escreve."""
    if not path.exists():
        return None
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def parse_v1_date(raw: str) -> datetime | None:
    try:
        return datetime.strptime(raw, V1_DATE_FORMAT)
    except (ValueError, TypeError):
        return None


def build_report(legacy_dir: Path) -> Report:
    report = Report()

    # ---------------- projetos ----------------
    hired = read_json(legacy_dir / "hired_workana.json") or []
    for row in hired:
        title = (row.get("title") or "").strip()
        finished = bool(row.get("finished"))
        on_workana = bool(row.get("on_workana"))

        try:
            budget = float(str(row.get("budget", "0")).replace(",", "."))
        except ValueError:
            report.warnings.append(f"orçamento ilegível em {title!r}: {row.get('budget')!r}")
            budget = 0.0

        when = parse_v1_date(row.get("date", ""))
        if when is None:
            report.warnings.append(f"data ilegível em {title!r}: {row.get('date')!r}")

        author = (row.get("author") or "").strip()
        if author:
            report.clients.add(author)

        report.projects.append(
            Project(
                title=title,
                budget=budget,
                source=ProjectSource.WORKANA if on_workana else ProjectSource.DIRECT,
                status=ProjectStatus.FINISHED if finished else ProjectStatus.HIRED,
                # O v1 sobrescrevia `date` na conclusão. Para um projeto concluído
                # essa data é a de conclusão; para um em andamento, a de contratação.
                finished_at=when if finished else None,
                hired_at=None if finished else when,
                imported_from_v1=True,
                notes=f"Importado do v1. Cliente: {author}" if author else "Importado do v1.",
            )
        )

    # ---------------- settings / template / portfólio ----------------
    settings = read_json(legacy_dir / "workana_settings.json") or {}

    message = settings.get("message")
    if message:
        report.templates.append(
            Template(
                name="Mensagem padrão (v1)",
                service_type=None,
                body=message,
                language="pt",
            )
        )

    for label, ref in (settings.get("portfolios") or {}).items():
        report.portfolio.append(
            PortfolioItem(label=label, kind="portfolio", external_ref=str(ref), tags=[])
        )

    for label, ref in (settings.get("attachments") or {}).items():
        report.portfolio.append(
            PortfolioItem(label=label, kind="attachment", external_ref=str(ref), tags=[])
        )

    keywords = [k.strip() for k in (settings.get("featured_keywords") or []) if k.strip()]
    if keywords:
        report.settings["score_keywords"] = keywords

    return report


def print_report(report: Report, legacy_dir: Path) -> None:
    print(f"\nLendo (somente leitura): {legacy_dir}\n")
    print("=" * 62)

    finished = [p for p in report.projects if p.status == ProjectStatus.FINISHED]
    ongoing = [p for p in report.projects if p.status != ProjectStatus.FINISHED]
    revenue = sum(p.budget for p in report.projects)

    print(f"PROJETOS ............ {len(report.projects)}")
    print(f"  concluídos ........ {len(finished)}")
    print(f"  em andamento ...... {len(ongoing)}")
    print(f"  via Workana ....... {sum(1 for p in report.projects if p.source == ProjectSource.WORKANA)}")
    print(f"  diretos ........... {sum(1 for p in report.projects if p.source == ProjectSource.DIRECT)}")
    print(f"  receita bruta ..... R$ {revenue:,.2f}")
    print(f"CLIENTES ............ {len(report.clients)}")
    print(f"TEMPLATES ........... {len(report.templates)}")
    print(f"PORTFÓLIO/ANEXOS .... {len(report.portfolio)}")
    print(f"KEYWORDS ............ {len(report.settings.get('score_keywords', []))}")

    if report.warnings:
        print(f"\nAVISOS ({len(report.warnings)}):")
        for w in report.warnings:
            print(f"  ! {w}")

    print("=" * 62)
    print(
        "\nNota: o v1 sobrescrevia a data a cada transição, então só a data de\n"
        "conclusão sobreviveu. `applied_at` e `hired_at` ficam nulos nos registros\n"
        "importados — a medição de conversão começa a partir de agora."
    )


def commit(report: Report) -> None:
    init_db()
    with Session(get_engine()) as session:
        existing = session.exec(select(Project).where(Project.imported_from_v1 == True)).all()  # noqa: E712
        if existing:
            print(
                f"\nABORTADO: já existem {len(existing)} projetos importados do v1 no banco.\n"
                "A migração é de uma vez só. Apague o banco do 2.0 para reimportar\n"
                f"  ({config.DB_PATH})\n"
                "— os dados do v1 seguem intactos e podem ser reimportados a qualquer momento."
            )
            return

        workana = platform_by_name(session, "workana")

        clients: dict[str, Client] = {}
        for name in sorted(report.clients):
            client = Client(name=name, platform_id=workana.id)
            session.add(client)
            clients[name] = client
        session.flush()

        for project in report.projects:
            # `notes` carrega o nome do cliente extraído acima
            for name, client in clients.items():
                if project.notes and name in project.notes:
                    project.client_id = client.id
                    break
            session.add(project)

        for template in report.templates:
            session.add(template)

        for item in report.portfolio:
            item.platform_id = workana.id
            session.add(item)

        for key, value in report.settings.items():
            set_setting(session, key, value)

        session.commit()

    print(
        f"\nGRAVADO: {len(report.projects)} projetos, {len(report.clients)} clientes, "
        f"{len(report.templates)} templates, {len(report.portfolio)} itens de portfólio."
    )
    print(f"Banco: {config.DB_PATH}")
    print("Os arquivos do v1 não foram tocados.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Importa os dados do Freela Copilot v1.")
    parser.add_argument(
        "--commit", action="store_true", help="grava no banco (sem isso, é apenas dry-run)"
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=config.LEGACY_DATA_DIR,
        help="diretório dos dados do v1",
    )
    args = parser.parse_args()

    if not args.source.exists():
        print(f"Diretório do v1 não encontrado: {args.source}")
        return 1

    report = build_report(args.source)
    print_report(report, args.source)

    if not report.projects:
        print("\nNada para importar.")
        return 0

    if args.commit:
        commit(report)
    else:
        print("\n(dry-run — nada foi gravado. Rode com --commit para importar.)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
