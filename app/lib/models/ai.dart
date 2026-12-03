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

/// Espelha `AiUsageOut` — se a IA pode ser chamada. Ela sai só pelo plano
/// Claude (assinatura), nunca pela API paga.
class AiUsage {
  final bool enabled;
  final String? reason;

  /// 'plan' quando o plano pode atender; null quando não.
  final String? source;

  const AiUsage({
    required this.enabled,
    required this.reason,
    this.source,
  });

  /// A IA está pronta para uso (ligada e com o plano logado)?
  bool get available => reason == null;

  factory AiUsage.fromJson(Map<String, dynamic> j) => AiUsage(
    enabled: j['enabled'] as bool? ?? false,
    reason: j['reason'] as String?,
    source: j['source'] as String?,
  );
}
