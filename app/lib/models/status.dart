/// Espelha `StatusOut` — o que a barra de status mostra.
///
/// Não há mais "modo": você enfileira, você manda escoar. Os três modos
/// (manual/assistido/autônomo) viraram dois interruptores, e os dois
/// interruptores foram arrancados quando o app congelou neste desenho.
class AppStatus {
  final bool browserRunning;

  /// A janela do Chrome fica num canto fora da tela. Substituiu o antigo
  /// `headless`, que era um interruptor de DETECÇÃO disfarçado de conveniência.
  final bool browserOffscreen;

  /// A plataforma interpôs um desafio (captcha) e a automação está PARADA.
  /// Nada volta a rodar até você resolver e liberar.
  final bool blocked;
  final String blockReason;

  /// Você está com o navegador na mão (login aberto).
  final bool manualHold;

  final bool queueDraining;
  final int queueSize;
  final int sentToday;
  final int maxPerDay;

  final bool pollingEnabled;
  final bool aiEnabled;
  final double aiCostThisMonthUsd;

  /// Contratos fechados aguardando entrega na MoveSet Metrics.
  final int outboxPending;

  final double minAcceptablePrice;

  const AppStatus({
    required this.browserRunning,
    required this.browserOffscreen,
    required this.blocked,
    required this.blockReason,
    required this.manualHold,
    required this.queueDraining,
    required this.queueSize,
    required this.sentToday,
    required this.maxPerDay,
    required this.pollingEnabled,
    required this.aiEnabled,
    required this.aiCostThisMonthUsd,
    required this.outboxPending,
    required this.minAcceptablePrice,
  });

  factory AppStatus.fromJson(Map<String, dynamic> j) {
    final b = (j['browser'] as Map).cast<String, dynamic>();
    return AppStatus(
      browserRunning: b['running'] as bool? ?? false,
      browserOffscreen: b['offscreen'] as bool? ?? false,
      blocked: b['blocked'] as bool? ?? false,
      blockReason: b['block_reason'] as String? ?? '',
      manualHold: b['manual_hold'] as bool? ?? false,
      queueDraining: j['queue_draining'] as bool? ?? false,
      queueSize: j['queue_size'] as int? ?? 0,
      sentToday: j['sent_today'] as int? ?? 0,
      maxPerDay: j['max_per_day'] as int? ?? 0,
      pollingEnabled: j['polling_enabled'] as bool? ?? false,
      aiEnabled: j['ai_enabled'] as bool? ?? false,
      aiCostThisMonthUsd:
          (j['ai_cost_this_month_usd'] as num?)?.toDouble() ?? 0,
      outboxPending: (j['outbox_pending'] as num?)?.toInt() ?? 0,
      minAcceptablePrice: (j['min_acceptable_price'] as num?)?.toDouble() ?? 0,
    );
  }
}
