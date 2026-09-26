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
  /// A moeda deste valor. Default BRL para tolerar um backend antigo —
  /// e porque tudo que ja existe e da Workana, em reais.
  final String currency;

  final DateTime? sentAt;
  final DateTime? repliedAt;

  const SentProposal({
    required this.id,
    required this.leadTitle,
    required this.leadUrl,
    required this.author,
    required this.bidAmount,
    this.currency = 'BRL',
    required this.sentAt,
    required this.repliedAt,
  });

  factory SentProposal.fromJson(Map<String, dynamic> j) => SentProposal(
    id: j['id'] as int,
    leadTitle: j['lead_title'] as String? ?? '',
    leadUrl: j['lead_url'] as String? ?? '',
    author: j['author'] as String? ?? '',
    bidAmount: (j['bid_amount'] as num?)?.toDouble() ?? 0,
    currency: j['currency'] as String? ?? 'BRL',
    sentAt: j['sent_at'] == null
        ? null
        : DateTime.tryParse(j['sent_at'] as String),
    repliedAt: j['replied_at'] == null
        ? null
        : DateTime.tryParse(j['replied_at'] as String),
  );
}

/// Uma proposta do HISTÓRICO — já ganha ou já perdida. Espelha
/// `DecidedProposalOut`.
///
/// Existe separada de [SentProposal] porque as duas listas respondem perguntas
/// diferentes: "no ar" é uma caixa de entrada que você quer esvaziar, o
/// histórico é um registro que só cresce. E só esta carrega o desfecho — sem
/// [outcomeAuto] não daria para avisar que a derrota foi assumida pelo app.
class DecidedProposal {
  final int id;
  final String leadTitle;
  final String leadUrl;
  final String author;
  final double bidAmount;
  /// A moeda deste valor. Default BRL para tolerar um backend antigo —
  /// e porque tudo que ja existe e da Workana, em reais.
  final String currency;


  /// O valor RENEGOCIADO, quando ganha. Costuma diferir do proposto.
  final double? wonAmount;

  final DateTime? sentAt;
  final DateTime? repliedAt;

  /// `won` ou `lost`.
  final String outcome;
  final DateTime? outcomeAt;

  /// True quando foi a varredura por tempo que assumiu a derrota, não você.
  final bool outcomeAuto;

  final int scoreAtSend;

  const DecidedProposal({
    required this.id,
    required this.leadTitle,
    required this.leadUrl,
    required this.author,
    required this.bidAmount,
    this.currency = 'BRL',
    required this.wonAmount,
    required this.sentAt,
    required this.repliedAt,
    required this.outcome,
    required this.outcomeAt,
    required this.outcomeAuto,
    required this.scoreAtSend,
  });

  factory DecidedProposal.fromJson(Map<String, dynamic> j) => DecidedProposal(
    id: j['id'] as int,
    leadTitle: j['lead_title'] as String? ?? '',
    leadUrl: j['lead_url'] as String? ?? '',
    author: j['author'] as String? ?? '',
    bidAmount: (j['bid_amount'] as num?)?.toDouble() ?? 0,
    currency: j['currency'] as String? ?? 'BRL',
    wonAmount: (j['won_amount'] as num?)?.toDouble(),
    sentAt: j['sent_at'] == null
        ? null
        : DateTime.tryParse(j['sent_at'] as String),
    repliedAt: j['replied_at'] == null
        ? null
        : DateTime.tryParse(j['replied_at'] as String),
    outcome: j['outcome'] as String? ?? '',
    outcomeAt: j['outcome_at'] == null
        ? null
        : DateTime.tryParse(j['outcome_at'] as String),
    outcomeAuto: j['outcome_auto'] as bool? ?? false,
    scoreAtSend: (j['score_at_send'] as num?)?.toInt() ?? 0,
  );

  bool get isWon => outcome == 'won';

  /// O que de fato entrou: o renegociado quando existe, senão o proposto.
  double get amount => wonAmount ?? bidAmount;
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

  /// Quantas das [lost] a varredura por tempo assumiu, em vez de você ter
  /// confirmado. A taxa de vitória melhora quando o app deduz derrotas — e um
  /// número que melhora assim precisa poder dizer de onde veio.
  final int lostAuto;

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
    required this.lostAuto,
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
    lostAuto: (j['lost_auto'] as num?)?.toInt() ?? 0,
    replyRate: (j['reply_rate'] as num?)?.toDouble() ?? 0,
    winRate: (j['win_rate'] as num?)?.toDouble() ?? 0,
    winRateDecided: (j['win_rate_decided'] as num?)?.toDouble() ?? 0,
  );
}

class SentData {
  /// Enviadas e ainda sem desfecho. Quem já respondeu vem primeiro.
  final List<SentProposal> proposals;
  final Funnel funnel;

  /// O mesmo funil por plataforma -- so as que ja enviaram alguma coisa. As
  /// taxas nao se somam com sentido: a Workana envia muito e barato, o Contra
  /// e gratis, a Upwork custa connects.
  final Map<String, Funnel> funnelsByPlatform;

  /// A economia das propostas onde elas CUSTAM. `null` quando nao ha nenhuma
  /// enviada na Upwork -- e so ela, porque na Workana `connects_spent` e 1
  /// fixo e uma metrica sobre um numero fixo e ruido.
  final ConnectsEconomics? connects;

  const SentData({
    required this.proposals,
    required this.funnel,
    this.funnelsByPlatform = const {},
    this.connects,
  });

  factory SentData.fromJson(Map<String, dynamic> j) => SentData(
    proposals: (j['proposals'] as List)
        .map((e) => SentProposal.fromJson((e as Map).cast<String, dynamic>()))
        .toList(),
    funnel: Funnel.fromJson(
      ((j['funnel'] as Map?) ?? const {}).cast<String, dynamic>(),
    ),
    funnelsByPlatform: {
      for (final e
          in ((j['funnels_by_platform'] as Map?) ?? const {}).entries)
        e.key as String: Funnel.fromJson(
          (e.value as Map).cast<String, dynamic>(),
        ),
    },
    connects: j['connects'] == null
        ? null
        : ConnectsEconomics.fromJson(
            (j['connects'] as Map).cast<String, dynamic>(),
          ),
  );
}

/// Quanto custa GANHAR um contrato, em connects.
///
/// O denominador sao os contratos ganhos e o numerador e o gasto INTEIRO,
/// inclusive nas propostas perdidas -- e e isso que faz dele um custo de
/// aquisicao. Contar so a proposta vencedora diria "9 connects" quando o custo
/// real de chegar la foi noventa.
class ConnectsEconomics {
  final String platform;
  final int sent;
  final int won;
  final int connects;
  final double revenue;
  final String currency;

  /// `null` enquanto nao houve vitoria. Zero seria a mentira agradavel -- "nao
  /// custa nada ganhar" -- e e justamente o estado inicial.
  final double? connectsPerWin;
  final double? revenuePerWin;

  const ConnectsEconomics({
    required this.platform,
    required this.sent,
    required this.won,
    required this.connects,
    required this.revenue,
    required this.currency,
    this.connectsPerWin,
    this.revenuePerWin,
  });

  factory ConnectsEconomics.fromJson(Map<String, dynamic> j) =>
      ConnectsEconomics(
        platform: j['platform'] as String? ?? '',
        sent: j['sent'] as int? ?? 0,
        won: j['won'] as int? ?? 0,
        connects: j['connects'] as int? ?? 0,
        revenue: (j['revenue'] as num?)?.toDouble() ?? 0,
        currency: j['currency'] as String? ?? 'USD',
        connectsPerWin: (j['connects_per_win'] as num?)?.toDouble(),
        revenuePerWin: (j['revenue_per_win'] as num?)?.toDouble(),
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
