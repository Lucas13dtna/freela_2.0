/// Um item da fila de propostas.
///
/// A fila separa a DECISÃO (você olha, define o preço, enfileira — rápido) da
/// EXECUÇÃO (o app abre o navegador e envia — lento). No modelo antigo cada
/// proposta te prendia esperando o Chrome; aqui você triaga vinte leads em
/// minutos e o app mói a fila enquanto você trabalha.
class QueueItem {
  final int id;
  final int leadId;
  final String leadTitle;
  final String leadUrl;

  final double bidAmount;
  /// A moeda deste valor. Default BRL para tolerar um backend antigo —
  /// e porque tudo que ja existe e da Workana, em reais.
  final String currency;

  final String message;

  /// queued | sending | sent | failed | cancelled
  final String status;

  /// O erro REAL quando falha. O v1 dizia só "Proposal Failed." e engolia a causa.
  final String? error;
  final int attempts;

  /// manual | auto. Hoje sempre `manual`: o `auto` era do preparo automatico,
  /// removido em 08/09/2026. Fica porque viaja no payload do outbox para a
  /// MoveSet Metrics, e o historico ja gravado continua valendo.
  final String sentMode;

  /// Campos do formulário da Upwork. Nas outras plataformas ficam nos defaults
  /// e ninguém os lê.
  final String paymentMode;
  final String projectDuration;
  final int boostConnects;
  final String rateIncreaseEvery;
  final String rateIncreasePercent;
  final int scoreAtSend;
  final int? bidsAtSend;

  final DateTime queuedAt;
  final DateTime? sentAt;

  const QueueItem({
    required this.id,
    required this.leadId,
    required this.leadTitle,
    required this.leadUrl,
    required this.bidAmount,
    this.currency = 'BRL',
    required this.message,
    required this.status,
    required this.error,
    required this.attempts,
    required this.sentMode,
    required this.scoreAtSend,
    required this.bidsAtSend,
    this.paymentMode = 'project',
    this.projectDuration = '',
    this.boostConnects = 0,
    this.rateIncreaseEvery = '',
    this.rateIncreasePercent = '',
    required this.queuedAt,
    required this.sentAt,
  });

  factory QueueItem.fromJson(Map<String, dynamic> j) => QueueItem(
    id: j['id'] as int,
    leadId: j['lead_id'] as int,
    leadTitle: j['lead_title'] as String? ?? '',
    leadUrl: j['lead_url'] as String? ?? '',
    bidAmount: (j['bid_amount'] as num?)?.toDouble() ?? 0,
    currency: j['currency'] as String? ?? 'BRL',
    message: j['message'] as String? ?? '',
    status: j['status'] as String? ?? 'queued',
    error: j['error'] as String?,
    attempts: j['attempts'] as int? ?? 0,
    sentMode: j['sent_mode'] as String? ?? 'manual',
    scoreAtSend: j['score_at_send'] as int? ?? 0,
    bidsAtSend: j['bids_at_send'] as int?,
    paymentMode: j['payment_mode'] as String? ?? 'project',
    projectDuration: j['project_duration'] as String? ?? '',
    boostConnects: j['boost_connects'] as int? ?? 0,
    rateIncreaseEvery: j['rate_increase_every'] as String? ?? '',
    rateIncreasePercent: j['rate_increase_percent'] as String? ?? '',
    queuedAt: DateTime.parse(j['queued_at'] as String),
    sentAt: j['sent_at'] == null
        ? null
        : DateTime.tryParse(j['sent_at'] as String),
  );

  bool get isFailed => status == 'failed';
  bool get isSending => status == 'sending';
  bool get isQueued => status == 'queued';
}

class QueueState {
  final bool draining;
  final int sentToday;
  final int maxPerDay;
  final List<QueueItem> items;

  const QueueState({
    required this.draining,
    required this.sentToday,
    required this.maxPerDay,
    required this.items,
  });

  factory QueueState.fromJson(Map<String, dynamic> j) => QueueState(
    draining: j['draining'] as bool? ?? false,
    sentToday: j['sent_today'] as int? ?? 0,
    maxPerDay: j['max_per_day'] as int? ?? 0,
    items: (j['items'] as List)
        .map((e) => QueueItem.fromJson((e as Map).cast<String, dynamic>()))
        .toList(),
  );

  int get pending => items.where((i) => i.isQueued).length;
  int get failed => items.where((i) => i.isFailed).length;
}
