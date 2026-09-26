/// Espelha `AiAnalysisOut` — a leitura estruturada do briefing pela IA.
class AiAnalysis {
  final String serviceType;
  final String budgetRealism;
  final List<String> redFlags;
  final List<String> suggestedPortfolioRefs;
  final List<String> suggestedAttachmentNames;

  /// O GRUPO de anexos que a IA escolheu (o sufixo, ex. `SAAS`). Os nomes
  /// acima sao os arquivos dele, ja expandidos pelo backend.
  final String suggestedAttachmentSuffix;
  final int scoreAdjustment;
  final String summary;

  const AiAnalysis({
    required this.serviceType,
    required this.budgetRealism,
    required this.redFlags,
    required this.suggestedPortfolioRefs,
    required this.suggestedAttachmentNames,
    this.suggestedAttachmentSuffix = '',
    required this.scoreAdjustment,
    required this.summary,
  });

  factory AiAnalysis.fromJson(Map<String, dynamic> j) => AiAnalysis(
    serviceType: j['service_type'] as String? ?? '',
    budgetRealism: j['budget_realism'] as String? ?? 'desconhecido',
    redFlags: (j['red_flags'] as List?)?.cast<String>() ?? const [],
    suggestedPortfolioRefs:
        (j['suggested_portfolio_refs'] as List?)?.cast<String>() ?? const [],
    suggestedAttachmentNames:
        (j['suggested_attachment_names'] as List?)?.cast<String>() ?? const [],
    suggestedAttachmentSuffix:
        j['suggested_attachment_suffix'] as String? ?? '',
    scoreAdjustment: j['score_adjustment'] as int? ?? 0,
    summary: j['summary'] as String? ?? '',
  );
}

/// Espelha `AiUsageOut` — o medidor de custo do mês.
class AiUsage {
  final double monthCostUsd;
  final double monthBudgetUsd;
  final int calls;
  final int inputTokens;
  final int outputTokens;
  final int cacheReadTokens;
  final bool enabled;
  final bool hasKey;
  final String? reason;

  const AiUsage({
    required this.monthCostUsd,
    required this.monthBudgetUsd,
    required this.calls,
    required this.inputTokens,
    required this.outputTokens,
    required this.cacheReadTokens,
    required this.enabled,
    required this.hasKey,
    required this.reason,
  });

  /// A IA está pronta para uso (ligada, com chave, dentro do teto)?
  bool get available => reason == null;

  factory AiUsage.fromJson(Map<String, dynamic> j) => AiUsage(
    monthCostUsd: (j['month_cost_usd'] as num?)?.toDouble() ?? 0,
    monthBudgetUsd: (j['month_budget_usd'] as num?)?.toDouble() ?? 0,
    calls: j['calls'] as int? ?? 0,
    inputTokens: j['input_tokens'] as int? ?? 0,
    outputTokens: j['output_tokens'] as int? ?? 0,
    cacheReadTokens: j['cache_read_tokens'] as int? ?? 0,
    enabled: j['enabled'] as bool? ?? false,
    hasKey: j['has_key'] as bool? ?? false,
    reason: j['reason'] as String?,
  );
}
