/// Espelha `LeadOut` do backend.
class Lead {
  final int id;
  final String platform;
  final String title;
  final String description;
  final String url;
  final String author;

  final String budgetRaw;
  final double? budgetMin;
  final double? budgetMax;

  final int? bidsCount;
  final DateTime? postedAt;
  final List<String> skills;

  // Dossiê do cliente — escondido no popover do card da Workana.
  final double? clientRating;
  final int? clientProjectsPosted;
  final int? clientProjectsPaid;
  final double? clientPaidPercent;
  final String? clientCountry;

  final int score;
  final Map<String, dynamic> scoreBreakdown;
  final Map<String, dynamic> aiAnalysis;

  /// O valor que o app SUGERE, pela tabela por tipo de serviço. É apenas
  /// pré-preenchimento — o valor final é sempre seu.
  final double suggestedBid;
  final String bidRule;

  /// True quando o valor sugerido fica acima do teto anunciado pelo cliente.
  /// Isso NÃO é um erro: é o posicionamento. Clientes pedem barato demais em
  /// trabalho premium, e quem não pode pagar se auto-elimina.
  final bool bidAboveAnnounced;

  /// O app se recusa a sugerir valor (ex.: projeto cotado POR HORA).
  final bool bidNeedsReview;
  final String? bidReviewReason;
  final bool budgetHourly;

  /// A mensagem já montada (template + cliente + serviço). Ponto de partida
  /// editável — você sempre vê e ajusta antes de enviar.
  final String defaultMessage;

  final String status;
  final String? autoRejectedReason;

  const Lead({
    required this.id,
    required this.platform,
    required this.title,
    required this.description,
    required this.url,
    required this.author,
    required this.budgetRaw,
    required this.budgetMin,
    required this.budgetMax,
    required this.bidsCount,
    required this.postedAt,
    required this.skills,
    required this.clientRating,
    required this.clientProjectsPosted,
    required this.clientProjectsPaid,
    required this.clientPaidPercent,
    required this.clientCountry,
    required this.score,
    required this.scoreBreakdown,
    required this.aiAnalysis,
    required this.suggestedBid,
    required this.bidRule,
    required this.bidAboveAnnounced,
    required this.bidNeedsReview,
    required this.bidReviewReason,
    required this.budgetHourly,
    required this.defaultMessage,
    required this.status,
    required this.autoRejectedReason,
  });

  factory Lead.fromJson(Map<String, dynamic> j) => Lead(
    id: j['id'] as int,
    platform: j['platform'] as String? ?? '',
    title: j['title'] as String? ?? '',
    description: j['description'] as String? ?? '',
    url: j['url'] as String? ?? '',
    author: j['author'] as String? ?? '',
    budgetRaw: j['budget_raw'] as String? ?? '',
    budgetMin: (j['budget_min'] as num?)?.toDouble(),
    budgetMax: (j['budget_max'] as num?)?.toDouble(),
    bidsCount: j['bids_count'] as int?,
    postedAt: j['posted_at'] == null
        ? null
        : DateTime.tryParse(j['posted_at'] as String),
    skills: (j['skills'] as List?)?.cast<String>() ?? const [],
    clientRating: (j['client_rating'] as num?)?.toDouble(),
    clientProjectsPosted: j['client_projects_posted'] as int?,
    clientProjectsPaid: j['client_projects_paid'] as int?,
    clientPaidPercent: (j['client_paid_percent'] as num?)?.toDouble(),
    clientCountry: j['client_country'] as String?,
    score: j['score'] as int? ?? 0,
    scoreBreakdown:
        (j['score_breakdown'] as Map?)?.cast<String, dynamic>() ?? const {},
    aiAnalysis: (j['ai_analysis'] as Map?)?.cast<String, dynamic>() ?? const {},
    suggestedBid: (j['suggested_bid'] as num?)?.toDouble() ?? 0,
    bidRule: j['bid_rule'] as String? ?? '',
    bidAboveAnnounced: j['bid_above_announced'] as bool? ?? false,
    bidNeedsReview: j['bid_needs_review'] as bool? ?? false,
    bidReviewReason: j['bid_review_reason'] as String?,
    budgetHourly: j['budget_hourly'] as bool? ?? false,
    defaultMessage: j['default_message'] as String? ?? '',
    status: j['status'] as String? ?? 'new',
    autoRejectedReason: j['auto_rejected_reason'] as String?,
  );

  /// O piso REAL estimado. A faixa anunciada na Workana é inflada — o teto não
  /// significa nada; o projeto rende ~55% do piso anunciado.
  double? get estimatedFloor {
    final orc = scoreBreakdown['orcamento'] as Map?;
    return (orc?['piso_estimado'] as num?)?.toDouble();
  }

  List<String> get strongTerms {
    final af = scoreBreakdown['afinidade'] as Map?;
    final t = (af?['fortes_no_titulo'] as List?)?.cast<String>() ?? const [];
    final d = (af?['fortes_na_descricao'] as List?)?.cast<String>() ?? const [];
    return {...t, ...d}.toList();
  }

  bool get isCommodity {
    final af = scoreBreakdown['afinidade'] as Map?;
    return ((af?['commodity_no_titulo'] as List?) ?? const []).isNotEmpty;
  }

  /// Há quanto tempo o projeto foi publicado. Frescor é a alavanca nº1.
  String get age {
    if (postedAt == null) return '—';
    final d = DateTime.now().difference(postedAt!);
    if (d.inMinutes < 60) return 'há ${d.inMinutes} min';
    if (d.inHours < 24) return 'há ${d.inHours}h';
    return 'há ${d.inDays}d';
  }

  /// True quando o cliente tem histórico suficiente para o número significar algo.
  bool get clientHasHistory => (clientProjectsPosted ?? 0) >= 3;
}
