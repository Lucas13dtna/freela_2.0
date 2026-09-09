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
  /// A moeda deste valor. Default BRL para tolerar um backend antigo —
  /// e porque tudo que ja existe e da Workana, em reais.
  final String currency;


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

  /// Apareceu na varredura MAIS RECENTE desta plataforma.
  ///
  /// O backend poe estes no topo da lista e limpa a marca na varredura
  /// seguinte, quando eles se dispersam pela ordem de pontuacao normal. Assim
  /// o destaque significa sempre "novo desde a ultima vez que voce olhou".
  final bool isNewBatch;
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
    this.currency = 'BRL',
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
    this.isNewBatch = false,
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
    currency: j['currency'] as String? ?? 'BRL',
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
    isNewBatch: j['is_new_batch'] as bool? ?? false,
    autoRejectedReason: j['auto_rejected_reason'] as String?,
  );

  /// O piso REAL estimado. A faixa anunciada na Workana é inflada — o teto não
  /// significa nada; o projeto rende ~55% do piso anunciado.
  double? get estimatedFloor {
    final orc = scoreBreakdown['orcamento'] as Map?;
    return (orc?['piso_estimado'] as num?)?.toDouble();
  }

  Map<String, dynamic> get _classe =>
      (scoreBreakdown['classe'] as Map?)?.cast<String, dynamic>() ?? const {};

  /// A chave estável do tipo de trabalho: `explicativo`, `animado`,
  /// `institucional`, `edicao`, `pessoal`, `indefinido`. Use isto para
  /// comparar; `workTierLabel` é só o texto na tela.
  String get workTier => _classe['tipo'] as String? ?? 'indefinido';

  /// O rótulo bonito, já pronto pelo backend — a UI não remonta a tradução.
  String get workTierLabel => _classe['rotulo'] as String? ?? 'Indefinido';

  /// `empresa` | `pessoa` | `indefinido`. A Workana não expõe esse campo; o
  /// backend infere do briefing, e "indefinido" é uma resposta legítima —
  /// a descrição da listagem vem truncada.
  String get audience => _classe['publico'] as String? ?? 'indefinido';

  bool get isForBusiness => audience == 'empresa';

  /// Casamento, anime, TCC, aniversário. Ficam no fundo da lista, mas
  /// continuam visíveis: o score prioriza, não barra.
  bool get isPersonalProject => workTier == 'pessoal';

  /// Empresa lançando ou apresentando um produto — o cenário ideal.
  bool get hasLaunchSignal => _classe['lancamento'] == true;

  /// Os termos que decidiram a classificação. É a justificativa que o card
  /// mostra: você vê POR QUE o lead pontuou o que pontuou.
  List<String> get tierTerms =>
      (_classe['termos_tipo'] as List?)?.cast<String>() ?? const [];

  List<String> get audienceTerms =>
      (_classe['termos_publico'] as List?)?.cast<String>() ?? const [];

  /// O piso e o teto da banda desta classe. Nenhuma circunstância tira o lead
  /// daqui — é isso que faz a hierarquia valer.
  (double, double)? get scoreBand {
    final b = _classe['banda'] as List?;
    if (b == null || b.length != 2) return null;
    return ((b[0] as num).toDouble(), (b[1] as num).toDouble());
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
