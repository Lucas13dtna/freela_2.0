import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../core/theme.dart';
import '../../models/lead.dart';
import 'platform_tabs.dart';

/// Como o card se apresenta quando o lead já virou proposta.
///
/// Os três estados que a fila expõe merecem tratamentos diferentes. "Falhou" em
/// especial NÃO pode voltar a mostrar "Enfileirar": a proposta continua na Fila
/// esperando um "tentar de novo", e a guarda contra duplicata do backend cobre
/// fila/enviando/enviada mas **não** falha — clicar ali criaria uma SEGUNDA
/// proposta para o mesmo lead.
enum _EstadoNaFila {
  naFila('Na fila', 'NA FILA', AppColors.primary, Icons.schedule),
  enviando('Enviando', 'ENVIANDO', AppColors.highlight, Icons.send),
  falhou('Falhou', 'FALHOU', AppColors.danger, Icons.error_outline);

  final String rotuloBotao;
  final String selo;
  final Color cor;
  final IconData icone;

  const _EstadoNaFila(this.rotuloBotao, this.selo, this.cor, this.icone);

  static _EstadoNaFila? de(String? status) => switch (status) {
    'queued' => naFila,
    'sending' => enviando,
    'failed' => falhou,
    _ => null,
  };
}

/// O card de lead.
///
/// Diferente do v1, ele mostra o PORQUÊ do score, não só um selo "Destaque".
/// Cada sinal visível aqui era invisível no v1:
///   - a CLASSE do trabalho (tipo × público), que é o que decide o ranking
///   - nº de propostas concorrentes
///   - tempo desde a publicação
///   - nota e taxa de pagamento do cliente
///   - os termos que decidiram a classificação
class LeadCard extends StatelessWidget {
  final Lead lead;
  final VoidCallback onDismiss;
  final VoidCallback onEnqueue;

  /// `queued` | `sending` | `failed` quando este lead já virou proposta, `null`
  /// quando ainda não. Vem da fila, não do lead: `QueueItemOut` já traz o
  /// `lead_id`, então cruzar as duas listas na tela evita uma consulta por lead
  /// no backend — e ganha de graça a restauração do botão, porque uma proposta
  /// cancelada simplesmente some da fila.
  final String? queueStatus;

  /// Leva até a aba Fila. Só usado quando o lead já está enfileirado.
  final VoidCallback? onOpenQueue;

  const LeadCard({
    super.key,
    required this.lead,
    required this.onDismiss,
    required this.onEnqueue,
    this.queueStatus,
    this.onOpenQueue,
  });

  @override
  Widget build(BuildContext context) {
    final scoreColor = AppColors.forScore(lead.score);
    final naFila = _EstadoNaFila.de(queueStatus);

    return AppCard(
      margin: const EdgeInsets.only(bottom: 14),
      padding: const EdgeInsets.fromLTRB(20, 18, 20, 14),
      accent: scoreColor,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              _ScoreBadge(score: lead.score, color: scoreColor),
              const SizedBox(width: 16),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Expanded(
                          child: Text(
                            lead.title,
                            style: const TextStyle(
                              fontSize: 17,
                              fontWeight: FontWeight.w700,
                              height: 1.25,
                            ),
                          ),
                        ),
                        // "NEW" no topo direito: apareceu na varredura mais
                        // recente. Some na próxima, quando o lead se dispersa
                        // pela ordem de pontuação normal.
                        //
                        // ANTES do selo da fila, e não sobreposto ao canto do
                        // card: os dois moram no mesmo lado, e um `Positioned`
                        // no canto colidiria com ele nos leads já enfileirados.
                        if (lead.isNewBatch) ...[
                          const SizedBox(width: 10),
                          const _SeloNovo(),
                        ],
                        if (naFila != null) ...[
                          const SizedBox(width: 10),
                          _SeloDaFila(estado: naFila),
                        ],
                      ],
                    ),
                    const SizedBox(height: 8),
                    Row(
                      children: [
                        _ClasseChip(lead: lead),
                        const SizedBox(width: 10),
                        PlatformChip(platform: lead.platform),
                      ],
                    ),
                    const SizedBox(height: 8),
                    _Signals(lead: lead),
                  ],
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          _Reasons(lead: lead),
          const SizedBox(height: 12),
          Text(
            lead.description,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 13.5,
              color: AppColors.textMuted,
              height: 1.4,
            ),
          ),
          const SizedBox(height: 12),
          Row(
            children: [
              _ClientChip(lead: lead),
              const Spacer(),
              TextButton(onPressed: onDismiss, child: const Text('Dispensar')),
              const SizedBox(width: 6),
              OutlinedButton(
                onPressed: () => launchUrl(Uri.parse(lead.url)),
                child: const Text('Abrir'),
              ),
              const SizedBox(width: 6),
              if (naFila == null)
                FilledButton.icon(
                  onPressed: onEnqueue,
                  icon: const Icon(Icons.playlist_add, size: 18),
                  label: const Text('Enfileirar'),
                )
              else
                // Enfileirar de novo está fora de questão, mas um botão morto é
                // uma pergunta sem resposta ("e agora?"). Este responde: leva
                // para a Fila, onde dá para cancelar, editar ou tentar de novo.
                FilledButton.icon(
                  onPressed: onOpenQueue,
                  icon: Icon(naFila.icone, size: 18),
                  label: Text(naFila.rotuloBotao),
                  style: FilledButton.styleFrom(
                    backgroundColor: naFila.cor.withValues(alpha: 0.15),
                    foregroundColor: naFila.cor,
                    elevation: 0,
                  ),
                ),
            ],
          ),
        ],
      ),
    );
  }
}

/// O selo no topo do card. Existe além do botão porque numa lista longa você
/// varre os títulos, não os botões.
class _SeloDaFila extends StatelessWidget {
  final _EstadoNaFila estado;
  const _SeloDaFila({required this.estado});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
      decoration: BoxDecoration(
        color: estado.cor.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(6),
        border: Border.all(color: estado.cor.withValues(alpha: 0.45)),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(estado.icone, size: 12, color: estado.cor),
          const SizedBox(width: 5),
          Text(
            estado.selo,
            style: TextStyle(
              fontSize: 10.5,
              fontWeight: FontWeight.w800,
              letterSpacing: 0.4,
              color: estado.cor,
            ),
          ),
        ],
      ),
    );
  }
}

/// "NEW" — apareceu na varredura mais recente desta plataforma.
///
/// Vermelho e sólido de propósito: é um sinal de ATENÇÃO momentâneo, não uma
/// categoria. Some sozinho na varredura seguinte, então não compete por espaço
/// permanente com a cor do score (que ordena a decisão) nem com os chips de
/// classe e plataforma (que descrevem o lead).
class _SeloNovo extends StatelessWidget {
  const _SeloNovo();

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
    decoration: BoxDecoration(
      color: AppColors.danger,
      borderRadius: BorderRadius.circular(6),
    ),
    child: const Text(
      'NEW',
      style: TextStyle(
        fontSize: 10,
        fontWeight: FontWeight.w800,
        letterSpacing: 0.6,
        color: Colors.white,
      ),
    ),
  );
}

class _ScoreBadge extends StatelessWidget {
  final int score;
  final Color color;
  const _ScoreBadge({required this.score, required this.color});

  @override
  Widget build(BuildContext context) {
    return Container(
      width: 52,
      height: 52,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.12),
        shape: BoxShape.circle,
        border: Border.all(color: color, width: 2),
      ),
      child: Text(
        '$score',
        style: TextStyle(
          fontSize: 19,
          fontWeight: FontWeight.w800,
          color: color,
        ),
      ),
    );
  }
}

/// Os fatos duros: piso real, concorrência, frescor.
class _Signals extends StatelessWidget {
  final Lead lead;
  const _Signals({required this.lead});

  @override
  Widget build(BuildContext context) {
    final bids = lead.bidsCount;

    return Wrap(
      spacing: 16,
      runSpacing: 4,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        // A faixa anunciada, como está no projeto.
        //
        // O scoring INTERNAMENTE trabalha com um piso estimado (a faixa é
        // inflada, e premiar o teto seria premiar inflação), mas isso é um
        // raciocínio de ranqueamento — não uma informação para ler no card.
        if (lead.budgetRaw.isNotEmpty)
          Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(
                Icons.payments_outlined,
                size: 15,
                color: AppColors.textMuted,
              ),
              const SizedBox(width: 5),
              Text(
                lead.budgetRaw,
                style: const TextStyle(
                  fontSize: 13.5,
                  fontWeight: FontWeight.w700,
                  color: AppColors.textPrimary,
                ),
              ),
            ],
          ),
        if (bids != null)
          _Fact(
            icon: Icons.groups_outlined,
            text: bids == 0
                ? 'nenhuma proposta ainda'
                : '$bids ${bids == 1 ? 'proposta' : 'propostas'}',
            highlight: bids <= 2,
          ),
        _Fact(
          icon: Icons.schedule,
          text: lead.age,
          highlight:
              (lead.postedAt != null &&
              DateTime.now().difference(lead.postedAt!).inHours < 2),
        ),
      ],
    );
  }
}

class _Fact extends StatelessWidget {
  final IconData icon;
  final String text;
  final bool highlight;
  const _Fact({required this.icon, required this.text, this.highlight = false});

  @override
  Widget build(BuildContext context) {
    final color = highlight ? AppColors.success : AppColors.textMuted;
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(icon, size: 15, color: color),
        const SizedBox(width: 5),
        Text(
          text,
          style: TextStyle(
            fontSize: 13.5,
            color: color,
            fontWeight: highlight ? FontWeight.w700 : FontWeight.w500,
          ),
        ),
      ],
    );
  }
}

/// A classe do trabalho, que é o que de fato decide o ranking.
///
/// Fica no card porque o score sozinho não explica a ordem: dois leads com 61 e
/// 40 não estão a 21 pontos de distância por acaso — estão em BANDAS
/// diferentes, e nenhuma circunstância os cruza. Ver `score_bands` no backend.
class _ClasseChip extends StatelessWidget {
  final Lead lead;
  const _ClasseChip({required this.lead});

  @override
  Widget build(BuildContext context) {
    final pessoal = lead.isPersonalProject;
    final cor = pessoal
        ? AppColors.textMuted
        : (lead.isForBusiness ? AppColors.primary : AppColors.textMuted);

    final banda = lead.scoreBand;
    final tooltip = StringBuffer(lead.workTierLabel)
      ..write(' · ')
      ..write(switch (lead.audience) {
        'empresa' => 'cliente empresa',
        'pessoa' => 'cliente pessoa física',
        _ => 'público não identificado no briefing',
      });
    if (banda != null) {
      tooltip.write(
        '\nBanda de score: ${banda.$1.toStringAsFixed(0)}–'
        '${banda.$2.toStringAsFixed(0)}. As circunstâncias (frescor, '
        'concorrência, cliente, valor) só ordenam dentro dela.',
      );
    }

    return Tooltip(
      message: tooltip.toString(),
      child: Wrap(
        spacing: 6,
        runSpacing: 6,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          _Tag(text: lead.workTierLabel, color: cor, filled: true),
          if (lead.isForBusiness)
            const _Tag(text: 'empresa', color: AppColors.primary),
          if (lead.audience == 'pessoa')
            const _Tag(text: 'pessoa física', color: AppColors.textMuted),
          if (lead.hasLaunchSignal)
            const _Tag(
              text: 'lançamento',
              color: AppColors.highlight,
              filled: true,
            ),
          if (pessoal)
            const _Tag(text: 'projeto pessoal', color: AppColors.textMuted),
        ],
      ),
    );
  }
}

/// O "porquê" da classificação: os termos que a decidiram.
class _Reasons extends StatelessWidget {
  final Lead lead;
  const _Reasons({required this.lead});

  @override
  Widget build(BuildContext context) {
    final tipo = lead.tierTerms;
    final publico = lead.audienceTerms;
    if (tipo.isEmpty && publico.isEmpty) return const SizedBox.shrink();

    // Os termos de tipo vêm em destaque: são eles que escolhem a banda. Os de
    // público entram apagados, como contexto — deslocam a banda, não a definem.
    return Wrap(
      spacing: 6,
      runSpacing: 6,
      children: [
        for (final term in tipo.take(5))
          _Tag(
            text: term,
            color: lead.isPersonalProject
                ? AppColors.textMuted
                : AppColors.highlight,
            filled: true,
          ),
        for (final term in publico.take(3))
          _Tag(text: term, color: AppColors.textMuted),
      ],
    );
  }
}

class _Tag extends StatelessWidget {
  final String text;
  final Color color;
  final bool filled;
  const _Tag({required this.text, required this.color, this.filled = false});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
      decoration: BoxDecoration(
        color: filled ? color.withValues(alpha: 0.1) : Colors.transparent,
        borderRadius: BorderRadius.circular(6),
        border: Border.all(color: color.withValues(alpha: 0.45)),
      ),
      child: Text(
        text,
        style: TextStyle(
          fontSize: 11.5,
          fontWeight: FontWeight.w700,
          color: color,
        ),
      ),
    );
  }
}

/// O dossiê do cliente — escondido no popover da Workana, invisível no v1.
class _ClientChip extends StatelessWidget {
  final Lead lead;
  const _ClientChip({required this.lead});

  @override
  Widget build(BuildContext context) {
    final rating = lead.clientRating;
    final posted = lead.clientProjectsPosted;
    final paid = lead.clientProjectsPaid;
    final pct = lead.clientPaidPercent;

    // Sem histórico não é "cliente ruim" — é cliente novo. Metade dos anúncios
    // da Workana são assim; punir seria descartar metade do mercado.
    if (!lead.clientHasHistory) {
      return Tooltip(
        message:
            'Cliente novo na plataforma: publicou ${posted ?? 0} projeto(s).\n'
            'Sem histórico ainda — não é um sinal ruim, é ausência de sinal.',
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(
              Icons.person_outline,
              size: 15,
              color: AppColors.textMuted,
            ),
            const SizedBox(width: 5),
            Text(
              '${lead.author} · cliente novo',
              style: const TextStyle(
                fontSize: 12.5,
                color: AppColors.textMuted,
              ),
            ),
          ],
        ),
      );
    }

    final bom = (rating ?? 0) >= 4 && (pct ?? 0) >= 60;
    final ruim = (rating ?? 0) < 3.5 && (rating ?? 0) > 0;
    final color = ruim
        ? AppColors.danger
        : (bom ? AppColors.success : AppColors.textMuted);

    return Tooltip(
      message:
          'Publicou $posted projetos, pagou $paid (${pct?.toStringAsFixed(0)}%).\n'
          'A taxa de pagamento indica se o cliente realmente contrata alguém.',
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(Icons.star_rounded, size: 16, color: color),
          const SizedBox(width: 4),
          Text(
            '${rating?.toStringAsFixed(1)}',
            style: TextStyle(
              fontSize: 12.5,
              fontWeight: FontWeight.w700,
              color: color,
            ),
          ),
          const SizedBox(width: 8),
          Text(
            'pagou ${pct?.toStringAsFixed(0)}% de $posted',
            style: TextStyle(fontSize: 12.5, color: color),
          ),
        ],
      ),
    );
  }
}
