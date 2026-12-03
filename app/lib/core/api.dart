import 'dart:convert';

import 'package:http/http.dart' as http;

import '../models/ai.dart';
import '../models/lead.dart';
import '../models/sent.dart';
import '../models/queue_item.dart';
import '../models/status.dart';

class ApiException implements Exception {
  final String message;
  ApiException(this.message);
  @override
  String toString() => message;
}

/// A sessão na plataforma expirou.
///
/// É uma exceção PRÓPRIA porque a UI a trata de forma especial: em vez de
/// "erro na busca", ela mostra um banner com o botão de login. Sem isso, a
/// falha seria "0 leads encontrados" — e você acharia que não há trabalho.
class NotLoggedInException implements Exception {
  final String platform;
  final String loginUrl;
  NotLoggedInException(this.platform, this.loginUrl);
  @override
  String toString() => 'Sua sessão na $platform expirou.';
}

class Api {
  final String baseUrl;
  Api(this.baseUrl);

  Uri _u(String path, [Map<String, dynamic>? q]) => Uri.parse(
    '$baseUrl$path',
  ).replace(queryParameters: q?.map((k, v) => MapEntry(k, '$v')));

  Future<dynamic> _decode(http.Response r) async {
    if (r.statusCode >= 400) {
      Object? detail = r.body;
      try {
        detail = (jsonDecode(utf8.decode(r.bodyBytes)) as Map)['detail'];
      } catch (_) {}

      // Sessão expirada tem tratamento próprio: a UI oferece o login em vez de
      // mostrar um erro genérico.
      if (r.statusCode == 401 && detail is Map) {
        throw NotLoggedInException(
          detail['platform']?.toString() ?? 'plataforma',
          detail['login_url']?.toString() ?? '',
        );
      }
      throw ApiException(detail?.toString() ?? r.body);
    }
    return jsonDecode(utf8.decode(r.bodyBytes));
  }

  Future<List<Lead>> leads({int minScore = 0}) async {
    final r = await http.get(_u('/leads', {'min_score': minScore}));
    final data = await _decode(r) as List;
    return data
        .map((e) => Lead.fromJson((e as Map).cast<String, dynamic>()))
        .toList();
  }

  /// Busca na plataforma. Demora (abre navegador, raspa, pontua) — a UI mostra
  /// o progresso pelo WebSocket enquanto isso.
  ///
  /// `pages` nulo usa o valor dos Ajustes (3 por padrão). As páginas são
  /// varridas EM PARALELO no backend.
  Future<({int found, int isNew, List<Lead> leads})> search({
    String platform = 'workana',
    String category = 'default',
    int page = 1,
    int? pages,
  }) async {
    final r = await http
        .post(
          _u('/leads/search'),
          headers: {'Content-Type': 'application/json'},
          body: jsonEncode({
            'platform': platform,
            'category': category,
            'page': page,
            'pages': ?pages,
          }),
        )
        .timeout(const Duration(minutes: 5));
    final data = (await _decode(r) as Map).cast<String, dynamic>();
    return (
      found: data['found'] as int,
      isNew: data['new'] as int,
      leads: (data['leads'] as List)
          .map((e) => Lead.fromJson((e as Map).cast<String, dynamic>()))
          .toList(),
    );
  }

  Future<Lead> dismiss(int leadId) async {
    final r = await http.post(_u('/leads/$leadId/dismiss'));
    return Lead.fromJson((await _decode(r) as Map).cast<String, dynamic>());
  }

  /// Seus portfólios (por link), para escolher quais entregar.
  Future<
    List<({int id, String label, String ref, List<String> tags, String platform})>
  >
  portfolios() async {
    final r = await http.get(_u('/portfolios'));
    final data = await _decode(r) as List;
    return data.map((e) {
      final m = (e as Map).cast<String, dynamic>();
      return (
        id: m['id'] as int,
        label: m['label'] as String,
        ref: m['external_ref'] as String,
        tags: (m['tags'] as List?)?.cast<String>() ?? const <String>[],
        platform: m['platform'] as String? ?? 'workana',
      );
    }).toList();
  }

  /// Le os titulos reais dos portfolios direto da plataforma.
  ///
  /// Abre o formulario de proposta de um projeto ao qual nao vamos nos
  /// candidatar -- operacao rara e explicita, nunca automatica. Na Upwork nao
  /// gasta connects: o debito acontece no envio.
  Future<void> syncPortfolios({String platform = 'workana'}) async {
    await _decode(
      await http
          .post(_u('/portfolios/sync', {'platform': platform}))
          .timeout(const Duration(minutes: 2)),
    );
  }

  /// Rótulo e/ou tags de um portfólio. As tags são o que a IA usa para casar a
  /// peça com o briefing — quantas você quiser por item.
  Future<void> updatePortfolio(
    int id, {
    String? label,
    List<String>? tags,
  }) async {
    await _decode(
      await http.patch(
        _u('/portfolios/$id'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({'label': ?label, 'tags': ?tags}),
      ),
    );
  }

  /// Tags de um anexo. O NOME não é editável: é a chave que a automação usa
  /// para achar o arquivo na Workana.
  Future<void> updateAttachmentTags(int id, List<String> tags) async {
    await _decode(
      await http.patch(
        _u('/attachments/$id'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({'tags': tags}),
      ),
    );
  }

  /// Os arquivos de anexo já sincronizados, com o GRUPO de cada um (o sufixo
  /// do nome: `NVS_SAAS.mp4` -> `SAAS`) — para o seletor. A regra do sufixo é
  /// do backend; aqui só se consome.
  Future<List<({String name, String suffix})>> attachments() async {
    final r = await http.get(_u('/attachments'));
    final data = await _decode(r) as List;
    return data.map((e) {
      final m = (e as Map).cast<String, dynamic>();
      return (
        name: m['filename'] as String,
        suffix: m['suffix'] as String? ?? '',
      );
    }).toList();
  }

  /// Os anexos completos (id, nome, tags) — para o editor nos Ajustes.
  Future<List<({int id, String filename, List<String> tags})>>
  attachmentItems() async {
    final r = await http.get(_u('/attachments'));
    final data = await _decode(r) as List;
    return data.map((e) {
      final m = (e as Map).cast<String, dynamic>();
      return (
        id: m['id'] as int,
        filename: m['filename'] as String,
        tags: (m['tags'] as List?)?.cast<String>() ?? const <String>[],
      );
    }).toList();
  }

  /// Lê os nomes reais dos anexos direto da Workana e atualiza a lista.
  /// Abre o navegador e o formulário — pode demorar alguns segundos.
  Future<List<String>> syncAttachments() async {
    final r = await http
        .post(_u('/attachments/sync'))
        .timeout(const Duration(minutes: 2));
    final data = await _decode(r) as List;
    return data.map((e) => (e as Map)['filename'] as String).toList();
  }

  /// Captura a descrição COMPLETA do projeto (o card traz só um trecho). Abre a
  /// página na Workana; idempotente e instantâneo se já foi capturada.
  Future<String> fullDescription(int leadId) async {
    final r = await http
        .post(_u('/leads/$leadId/description'))
        .timeout(const Duration(seconds: 45));
    return (await _decode(r) as Map)['description'] as String? ?? '';
  }

  Future<AppStatus> status() async {
    final r = await http.get(_u('/status'));
    return AppStatus.fromJson(
      (await _decode(r) as Map).cast<String, dynamic>(),
    );
  }

  // ---------------------------------------------------------------------
  // Propostas no ar — o desfecho
  //
  // Contrato fechado é da MoveSet Metrics, que recebe pelo outbox. Este app
  // não tem mais kanban, dashboard financeiro nem tabela de projetos.
  // ---------------------------------------------------------------------

  Future<SentData> sent() async {
    final r = await http.get(_u('/sent'));
    return SentData.fromJson((await _decode(r) as Map).cast<String, dynamic>());
  }

  /// O histórico: propostas que já tiveram desfecho, da mais recente à mais
  /// antiga. `outcome` é `won` ou `lost`.
  ///
  /// Rota própria, fora de [sent]: aquela lista é uma caixa de entrada que cabe
  /// inteira na resposta, esta só cresce — e juntá-las faria a aba Fila carregar
  /// o passado inteiro para mostrar o presente.
  Future<List<DecidedProposal>> decided(
    String outcome, {
    int limit = 50,
  }) async {
    final r = await http.get(
      _u('/proposals/decided?outcome=$outcome&limit=$limit'),
    );
    return (await _decode(r) as List)
        .map(
          (e) => DecidedProposal.fromJson((e as Map).cast<String, dynamic>()),
        )
        .toList();
  }

  Future<void> markReplied(int proposalId) async =>
      _decode(await http.post(_u('/proposals/$proposalId/replied')));

  Future<void> markLost(int proposalId) async =>
      _decode(await http.post(_u('/proposals/$proposalId/lost')));

  /// A proposta virou contrato. O valor é o RENEGOCIADO, que costuma diferir
  /// do proposto.
  ///
  /// É também o caminho da REVERSÃO: uma perdida (inclusive uma que a varredura
  /// por tempo enterrou) vira ganha por aqui, sem rota especial. O contrário não
  /// existe — o contrato já saiu para a Metrics.
  ///
  /// Devolve o estado do outbox: se a Metrics estiver fechada, o contrato fica
  /// esperando na fila e a UI avisa — nada se perde.
  Future<OutboxStatus> markWon(
    int proposalId, {
    double? budget,
    DateTime? deadline,
  }) async {
    final r = await http.post(
      _u('/proposals/$proposalId/won'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({
        'budget': ?budget,
        'deadline': ?deadline?.toIso8601String(),
      }),
    );
    final j = (await _decode(r) as Map).cast<String, dynamic>();
    return OutboxStatus.fromJson(
      ((j['outbox'] as Map?) ?? const {}).cast<String, dynamic>(),
    );
  }

  /// Corrige o valor de uma proposta já enviada (só registro; não reenvia).
  Future<void> updateProposal(int proposalId, {double? bidAmount}) async {
    await _decode(
      await http.patch(
        _u('/proposals/$proposalId'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({'bid_amount': ?bidAmount}),
      ),
    );
  }

  // ---------------------------------------------------------------------
  // MoveSet Metrics — a fila de saída
  // ---------------------------------------------------------------------

  Future<OutboxStatus> outbox() async {
    final r = await http.get(_u('/outbox'));
    return OutboxStatus.fromJson(
      (await _decode(r) as Map).cast<String, dynamic>(),
    );
  }

  Future<OutboxStatus> flushOutbox() async {
    final r = await http.post(_u('/outbox/flush'));
    return OutboxStatus.fromJson(
      (await _decode(r) as Map).cast<String, dynamic>(),
    );
  }

  // ---------------------------------------------------------------------
  // Telegram — aviso de projetos novos no celular
  // ---------------------------------------------------------------------

  /// Descobre o seu chat com o bot e manda uma mensagem de teste. Levanta
  /// `ApiException` com o motivo (token inválido, faltou o /start...).
  Future<void> testTelegram() async {
    final r = await http
        .post(_u('/telegram/test'))
        .timeout(const Duration(seconds: 40));
    await _decode(r);
  }

  // ---------------------------------------------------------------------
  // IA (Claude API) — opcional
  // ---------------------------------------------------------------------

  Future<AiUsage> aiUsage() async {
    final r = await http.get(_u('/ai/usage'));
    return AiUsage.fromJson((await _decode(r) as Map).cast<String, dynamic>());
  }

  /// Análise estruturada do briefing. Lança [ApiException] se a IA está
  /// indisponível (sem chave, desligada, sem crédito) — a mensagem explica.
  Future<AiAnalysis> analyzeLead(int leadId) async {
    final r = await http
        .post(_u('/leads/$leadId/analyze'))
        .timeout(const Duration(seconds: 60));
    return AiAnalysis.fromJson(
      (await _decode(r) as Map).cast<String, dynamic>(),
    );
  }

  /// Redige a proposta em STREAMING: cada pedaço de texto chega assim que a IA
  /// o gera, para a UI mostrar o texto surgindo ao vivo.
  Stream<String> draftProposal(
    int leadId, {
    required double amount,
    String? extra,
  }) async* {
    final req = http.Request('POST', _u('/leads/$leadId/draft'))
      ..headers['Content-Type'] = 'application/json'
      ..body = jsonEncode({'amount': amount, 'extra': ?extra});
    final resp = await http.Client().send(req);
    if (resp.statusCode >= 400) {
      final body = await resp.stream.bytesToString();
      Object? detail = body;
      try {
        detail = (jsonDecode(body) as Map)['detail'];
      } catch (_) {}
      throw ApiException(detail?.toString() ?? body);
    }
    yield* resp.stream.transform(utf8.decoder);
  }

  // ---------------------------------------------------------------------
  // Texto padrão da proposta
  // ---------------------------------------------------------------------

  /// O template que vem pré-preenchido no diálogo de enfileirar.
  Future<({int id, String name, String body, Map<String, String> placeholders})>
  template({String? platform}) async {
    final r = await http.get(
      _u('/template', {'platform': ?platform}),
    );
    final m = (await _decode(r) as Map).cast<String, dynamic>();
    return (
      id: m['id'] as int,
      name: m['name'] as String,
      body: m['body'] as String,
      placeholders: ((m['placeholders'] as Map?) ?? {}).map(
        (k, v) => MapEntry('$k', '$v'),
      ),
    );
  }

  Future<void> updateTemplate({
    String? name,
    String? body,
    String? platform,
  }) async {
    await _decode(
      await http.patch(
        _u('/template', {'platform': ?platform}),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({'name': ?name, 'body': ?body}),
      ),
    );
  }

  /// O template renderizado num lead real — o texto exato que o cliente veria.
  Future<String> templatePreview({String? platform}) async {
    final r = await http.get(
      _u('/template/preview', {'platform': ?platform}),
    );
    return (await _decode(r) as Map)['rendered'] as String? ?? '';
  }

  Future<Map<String, dynamic>> settings() async {
    final r = await http.get(_u('/settings'));
    final data = (await _decode(r) as Map).cast<String, dynamic>();
    return (data['values'] as Map).cast<String, dynamic>();
  }

  Future<Map<String, dynamic>> patchSettings(
    Map<String, dynamic> values,
  ) async {
    final r = await http.patch(
      _u('/settings'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({'values': values}),
    );
    final data = (await _decode(r) as Map).cast<String, dynamic>();
    return (data['values'] as Map).cast<String, dynamic>();
  }

  /// Reordena tudo na hora quando você mexe nos pesos ou na meta — sem precisar
  /// buscar de novo na Workana.
  Future<int> rescore() async {
    final r = await http.post(_u('/leads/rescore'));
    return ((await _decode(r) as Map)['rescored'] as int);
  }

  /// Esconde a janela do Chrome, ou traz de volta. Vale na hora e fica salvo.
  ///
  /// Substituiu o antigo `setHeadless`. O navegador agora é SEMPRE o Chrome
  /// real: em headless ele anunciava `Sec-CH-UA: "HeadlessChrome"` em toda
  /// requisição, o que entregava a automação de graça.
  Future<void> setOffscreen(bool offscreen) async {
    await _decode(
      await http.post(_u('/browser/offscreen', {'offscreen': offscreen})),
    );
  }

  /// Abre o navegador na página de login e SUSPENDE a automação enquanto isso.
  /// Você digita sua senha no site — o app nunca a vê.
  Future<void> openLogin({String platform = 'workana'}) async {
    await _decode(
      await http.post(_u('/browser/login', {'platform': platform})),
    );
  }

  /// Preenche a proposta no navegador e ENTREGA a janela, sem enviar.
  ///
  /// Devolve a mensagem do backend, que diz o que conferir. NAO muda o estado
  /// da proposta: ela continua na fila do jeito que estava, e quem envia e
  /// voce, com o proprio dedo.
  Future<String> previewQueued(int proposalId) async {
    final r = await _decode(
      await http.post(_u('/queue/$proposalId/preview')),
    );
    return ((r as Map)['message'] as String?) ?? 'Formulário preenchido.';
  }

  /// Você terminou de logar; a automação volta a poder usar o navegador.
  Future<void> finishLogin() async {
    await _decode(await http.post(_u('/browser/login/done')));
  }

  /// Fecha o disjuntor depois de um desafio (captcha).
  ///
  /// Só você chama isto, e só depois de resolver na Workana: o app nunca se
  /// libera sozinho, porque insistir contra um bloqueio ativo é como um
  /// captcha vira uma conta suspensa.
  Future<void> unblock() async {
    await _decode(await http.post(_u('/browser/unblock')));
  }

  // ---------------------------------------------------------------------
  // Fila de propostas
  // ---------------------------------------------------------------------

  Future<QueueState> queue() async {
    final r = await http.get(_u('/queue'));
    return QueueState.fromJson(
      (await _decode(r) as Map).cast<String, dynamic>(),
    );
  }

  /// Enfileira uma proposta. VOCÊ define preço, mensagem, portfólios e anexos.
  Future<QueueItem> enqueue({
    required int leadId,
    required double bidAmount,
    String? message,
    List<String> portfolioRefs = const [],
    List<String> attachmentNames = const [],
    String paymentMode = 'project',
    String projectDuration = '',
    int boostConnects = 0,
    String rateIncreaseEvery = '',
    String rateIncreasePercent = '',
  }) async {
    final r = await http.post(
      _u('/queue'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({
        'lead_id': leadId,
        'bid_amount': bidAmount,
        // Sem mensagem, o backend renderiza o template.
        'message': ?message,
        'portfolio_refs': portfolioRefs,
        'attachment_names': attachmentNames,
        'payment_mode': paymentMode,
        'project_duration': projectDuration,
        'boost_connects': boostConnects,
        'rate_increase_every': rateIncreaseEvery,
        'rate_increase_percent': rateIncreasePercent,
      }),
    );
    return QueueItem.fromJson(
      (await _decode(r) as Map).cast<String, dynamic>(),
    );
  }

  /// Começa a escoar. As propostas saem uma a cada N segundos.
  Future<void> drainQueue() async {
    await _decode(await http.post(_u('/queue/drain')));
  }

  /// O botão de pânico. Para a fila na hora.
  Future<void> stopQueue() async {
    await _decode(await http.post(_u('/queue/stop')));
  }

  Future<void> cancelQueued(int proposalId) async {
    await _decode(await http.delete(_u('/queue/$proposalId')));
  }

  /// "Eu já mandei esta à mão." Tira da fila sem reenviar.
  Future<void> markQueuedSent(int proposalId) async {
    await _decode(await http.post(_u('/queue/$proposalId/sent')));
  }

  Future<void> retryQueued(int proposalId) async {
    await _decode(await http.post(_u('/queue/$proposalId/retry')));
  }

  /// Edita uma proposta que ainda NAO saiu.
  ///
  /// Campo `null` significa "nao mexa", nao "apague": a UI manda so o que
  /// mudou, e um dialogo que nao carregou os anexos nao pode limpa-los ao
  /// salvar o texto.
  ///
  /// A fila escoa devagar de proposito, entao uma proposta enfileirada de
  /// manha pode sair a tarde -- da tempo de corrigir uma frase sem cancelar e
  /// refazer o valor, os portfolios e os anexos por causa de uma linha.
  Future<void> updateQueued(
    int proposalId, {
    double? bidAmount,
    String? message,
    List<String>? portfolioRefs,
    List<String>? attachmentNames,
    String? paymentMode,
    String? projectDuration,
    int? boostConnects,
    String? rateIncreaseEvery,
    String? rateIncreasePercent,
  }) async {
    await _decode(
      await http.patch(
        _u('/queue/$proposalId'),
        headers: const {'Content-Type': 'application/json'},
        body: jsonEncode({
          'bid_amount': ?bidAmount,
          'message': ?message,
          'portfolio_refs': ?portfolioRefs,
          'attachment_names': ?attachmentNames,
          'payment_mode': ?paymentMode,
          'project_duration': ?projectDuration,
          'boost_connects': ?boostConnects,
          'rate_increase_every': ?rateIncreaseEvery,
          'rate_increase_percent': ?rateIncreasePercent,
        }),
      ),
    );
  }

}
