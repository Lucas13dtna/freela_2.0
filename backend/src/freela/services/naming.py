"""Normalização do nome do cliente.

A Workana mostra o nome do autor de formas inconsistentes — às vezes tudo em
maiúsculas, às vezes minúsculas. Aqui ele vira Title Case para tudo que é visto
por um humano (ou pela IA que redige a proposta).

Aplicado no USO, nunca na gravação: `lead.author` continua guardando o que foi
raspado, para a deduplicação por nome não passar a depender da caixa.
"""

from __future__ import annotations


def client_display_name(raw: str) -> str:
    """O nome do cliente em Title Case.

    Palavra a palavra (não `str.title()`, que quebra apóstrofos e dígitos):
    primeira letra maiúscula, resto minúsculo. Preserva os pontos das iniciais
    ("gustavo b." → "Gustavo B.") e nomes já corretos passam intactos.
    """
    return " ".join(p[:1].upper() + p[1:].lower() for p in raw.split())
