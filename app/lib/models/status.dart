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

  /// Os bloqueios ativos, plataforma -> motivo. A chave "*" e o global.
  ///
  /// O backend sempre mandou isto e a tela descartava, dizendo "a Workana
  /// pediu verificacao" mesmo quando quem tinha pedido era a Upwork -- e o
  /// botao "Abrir navegador" levava ao site errado, que e o pior momento
  /// possivel para mandar alguem para o lugar errado.
  final Map<String, String> blocks;

  /// A plataforma a levar em conta ao abrir o navegador. A primeira bloqueada
  /// que nao seja o global; "workana" quando so ha bloqueio global ou nenhum.
  String get blockedPlatform {
    for (final e in blocks.entries) {
      if (e.key != '*') return e.key;
    }
    return 'workana';
  }

  /// Você está com o navegador na mão (login aberto).
  final bool manualHold;

  final bool queueDraining;
  final int queueSize;
  final int sentToday;
  final int maxPerDay;

  final bool pollingEnabled;

  /// Quais pollers estao de fato rodando. `pollingEnabled` diz o que voce
  /// PEDIU; isto diz o que esta acontecendo — e os dois divergem quando um
  /// poller morre ou a plataforma esta bloqueada.
  final Map<String, bool> pollingRunning;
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
    this.blocks = const {},
    required this.manualHold,
    required this.queueDraining,
    required this.queueSize,
    required this.sentToday,
    required this.maxPerDay,
    required this.pollingEnabled,
    this.pollingRunning = const {},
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
      blocks: ((b['blocks'] as Map?)?.cast<String, dynamic>() ?? const {}).map(
        (k, v) => MapEntry(k, '$v'),
      ),
      manualHold: b['manual_hold'] as bool? ?? false,
      queueDraining: j['queue_draining'] as bool? ?? false,
      queueSize: j['queue_size'] as int? ?? 0,
      sentToday: j['sent_today'] as int? ?? 0,
      maxPerDay: j['max_per_day'] as int? ?? 0,
      pollingEnabled: j['polling_enabled'] as bool? ?? false,
      pollingRunning:
          ((j['polling_running'] as Map?)?.cast<String, dynamic>() ?? {}).map(
            (k, v) => MapEntry(k, v == true),
          ),
      aiEnabled: j['ai_enabled'] as bool? ?? false,
      aiCostThisMonthUsd:
          (j['ai_cost_this_month_usd'] as num?)?.toDouble() ?? 0,
      outboxPending: (j['outbox_pending'] as num?)?.toInt() ?? 0,
      minAcceptablePrice: (j['min_acceptable_price'] as num?)?.toDouble() ?? 0,
    );
  }
}
