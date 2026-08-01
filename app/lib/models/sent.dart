/// Espelha `SentOut` — as propostas no ar e o funil.
///
/// O kanban inteiro saiu daqui: contrato fechado é da **MoveSet Metrics**, um
/// app separado que recebe pela API de ingestão. Este app volta a ser só uma
/// máquina de conseguir trabalho, e o que sobrou cabe dentro da tela da Fila.
library;

class SentProposal {
  final int id;
  final String leadTitle;
  final String leadUrl;
  final String author;
  final double bidAmount;
  final DateTime? sentAt;
  final DateTime? repliedAt;

  const SentProposal({
    required this.id,
    required this.leadTitle,
    required this.leadUrl,
    required this.author,
    required this.bidAmount,
    required this.sentAt,
    required this.repliedAt,
  });

  factory SentProposal.fromJson(Map<String, dynamic> j) => SentProposal(
    id: j['id'] as int,
    leadTitle: j['lead_title'] as String? ?? '',
    leadUrl: j['lead_url'] as String? ?? '',
    author: j['author'] as String? ?? '',
    bidAmount: (j['bid_amount'] as num?)?.toDouble() ?? 0,
    sentAt: j['sent_at'] == null
        ? null
        : DateTime.tryParse(j['sent_at'] as String),
    repliedAt: j['replied_at'] == null
        ? null
        : DateTime.tryParse(j['replied_at'] as String),
  );
}

/// O funil de conversão das propostas.
///
/// Ficou neste app (e não foi para a Metrics) porque mede a MÁQUINA DE
/// PROPOSTAS, não o negócio: quantas saíram, quantas foram respondidas, quantas
/// fecharam. Com o dashboard removido, aparece como uma faixa no topo da tela
/// de Pipeline.
class Funnel {
  final int sent;
  final int replied;
  final int won;
  final int lost;
  final int pending;
  final double replyRate;
  final double winRate;

  /// Win-rate entre as propostas que JÁ tiveram desfecho. É o número justo
  /// enquanto muitas ainda estão no ar.
  final double winRateDecided;

  const Funnel({
    required this.sent,
    required this.replied,
    required this.won,
    required this.lost,
    required this.pending,
    required this.replyRate,
    required this.winRate,
    required this.winRateDecided,
  });

  factory Funnel.fromJson(Map<String, dynamic> j) => Funnel(
    sent: (j['sent'] as num?)?.toInt() ?? 0,
    replied: (j['replied'] as num?)?.toInt() ?? 0,
    won: (j['won'] as num?)?.toInt() ?? 0,
    lost: (j['lost'] as num?)?.toInt() ?? 0,
    pending: (j['pending'] as num?)?.toInt() ?? 0,
    replyRate: (j['reply_rate'] as num?)?.toDouble() ?? 0,
    winRate: (j['win_rate'] as num?)?.toDouble() ?? 0,
    winRateDecided: (j['win_rate_decided'] as num?)?.toDouble() ?? 0,
  );
}

class SentData {
  /// Enviadas e ainda sem desfecho. Quem já respondeu vem primeiro.
  final List<SentProposal> proposals;
  final Funnel funnel;

  const SentData({required this.proposals, required this.funnel});

  factory SentData.fromJson(Map<String, dynamic> j) => SentData(
    proposals: (j['proposals'] as List)
        .map((e) => SentProposal.fromJson((e as Map).cast<String, dynamic>()))
        .toList(),
    funnel: Funnel.fromJson(
      ((j['funnel'] as Map?) ?? const {}).cast<String, dynamic>(),
    ),
  );
}

/// Estado da entrega dos contratos fechados para a MoveSet Metrics.
class OutboxStatus {
  /// Eventos ainda não entregues. A Metrics fica fechada a maior parte do
  /// tempo, então pendências são normais — o que não pode é ficarem invisíveis.
  final int pending;

  /// False quando falta URL ou chave nos Ajustes. A integração é opcional.
  final bool configured;
  final String? lastError;

  const OutboxStatus({
    required this.pending,
    required this.configured,
    required this.lastError,
  });

  factory OutboxStatus.fromJson(Map<String, dynamic> j) => OutboxStatus(
    pending: (j['pending'] as num?)?.toInt() ?? 0,
    configured: j['configured'] as bool? ?? false,
    lastError: j['last_error'] as String?,
  );
}
