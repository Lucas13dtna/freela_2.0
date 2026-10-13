import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

import '../models/lead.dart';
import '../models/queue_item.dart';
import '../models/sent.dart';
import '../models/status.dart';
import 'api.dart';
import 'backend.dart';
import 'notifications.dart';

final backendProvider = Provider<BackendSupervisor>((_) => BackendSupervisor());

/// Seus portfólios, para o seletor no diálogo de enfileirar.
final portfoliosProvider = FutureProvider(
  (ref) => ref.watch(apiProvider).portfolios(),
);

/// Seus anexos (por nome), sincronizados da Workana. Para o seletor de envio.
final attachmentsProvider = FutureProvider<List<({String name, String suffix})>>(
  (ref) => ref.watch(apiProvider).attachments(),
);

/// Os anexos completos (id, nome, tags) — para o editor de tags nos Ajustes.
final attachmentItemsProvider = FutureProvider(
  (ref) => ref.watch(apiProvider).attachmentItems(),
);

/// O texto padrão da proposta, POR PLATAFORMA.
///
/// `family` e não um provider solto: a Upwork escreve em inglês e a Workana em
/// português, e um provider só faria a tela mostrar o texto de uma ao trocar
/// para a aba da outra até o refetch chegar.
final templateProvider = FutureProvider.family<
  ({int id, String name, String body, Map<String, String> placeholders}),
  String
>((ref, platform) => ref.watch(apiProvider).template(platform: platform));

/// Todas as configurações (chave/valor). A tela de Ajustes lê e grava aqui.
final settingsProvider = FutureProvider<Map<String, dynamic>>(
  (ref) => ref.watch(apiProvider).settings(),
);

/// Se a IA pode ser chamada (ligada e com chave).
final aiUsageProvider = FutureProvider(
  (ref) => ref.watch(apiProvider).aiUsage(),
);

/// As propostas no ar (enviadas, sem desfecho) e o funil. Aparecem na Fila.
final sentProvider = FutureProvider((ref) => ref.watch(apiProvider).sent());

/// O histórico de propostas decididas, por desfecho (`won` / `lost`).
///
/// Família e não provider único porque a seção Histórico mostra uma aba de cada
/// vez: buscar as duas listas para exibir uma seria carregar o dobro do passado
/// a cada abertura da Fila.
final decidedProvider = FutureProvider.family<List<DecidedProposal>, String>(
  (ref, outcome) => ref.watch(apiProvider).decided(outcome),
);

/// Eventos aguardando entrega na MoveSet Metrics. Fica visível na UI porque
/// um outbox que falha em silêncio é o mesmo que não ter integração.
final outboxProvider = FutureProvider((ref) => ref.watch(apiProvider).outbox());

/// Tela ativa: 0 Leads · 1 Fila · 2 Ajustes.
/// É provider (e não estado local) para o app poder te levar até a fila depois
/// de enfileirar uma proposta.
class NavIndex extends Notifier<int> {
  @override
  int build() => 0;
  void set(int i) => state = i;
}

final navIndexProvider = NotifierProvider<NavIndex, int>(NavIndex.new);

final apiProvider = Provider<Api>(
  (ref) => Api(ref.watch(backendProvider).baseUrl),
);

// ---------------------------------------------------------------------------
// Painel de atividade: substitui os print() do v1, que só existiam no terminal.
// ---------------------------------------------------------------------------

class ActivityLog extends Notifier<List<String>> {
  @override
  List<String> build() => [];

  void add(String message) {
    final ts = DateTime.now();
    final hh = ts.hour.toString().padLeft(2, '0');
    final mm = ts.minute.toString().padLeft(2, '0');
    final ss = ts.second.toString().padLeft(2, '0');
    state = [...state, '$hh:$mm:$ss  $message'].takeLast(200);
  }
}

extension _TakeLast<T> on List<T> {
  List<T> takeLast(int n) => length <= n ? this : sublist(length - n);
}

final activityLogProvider = NotifierProvider<ActivityLog, List<String>>(
  ActivityLog.new,
);

// ---------------------------------------------------------------------------
// WebSocket: eventos ao vivo do backend.
// ---------------------------------------------------------------------------

final eventsProvider = StreamProvider<Map<String, dynamic>>((ref) {
  final url = ref.watch(backendProvider).wsUrl;
  final channel = WebSocketChannel.connect(Uri.parse(url));
  ref.onDispose(() => channel.sink.close());

  return channel.stream.map((raw) {
    final event = (jsonDecode(raw as String) as Map).cast<String, dynamic>();

    // Todo evento vira uma linha no painel de atividade.
    final log = ref.read(activityLogProvider.notifier);
    switch (event['event']) {
      case 'search_progress':
        final stage = event['stage'];
        final extra = [
          if (event['count'] != null) '${event['count']} encontrados',
          if (event['new'] != null) '${event['new']} novos',
        ].join(', ');
        log.add(
          '${event['platform']}: $stage${extra.isEmpty ? '' : ' ($extra)'}',
        );
      case 'hot_leads':
        final onde = (event['platform'] as String?) ?? '';
        final quantos = (event['count'] as num?)?.toInt() ?? 0;
        final titulo = (event['best_title'] as String?) ?? '';
        final score = (event['best_score'] as num?)?.toInt() ?? 0;
        log.add(
          '$quantos projeto(s) novo(s)${onde.isEmpty ? '' : ' na $onde'} '
          '— melhor ($score): $titulo',
        );
        // Notificacao NATIVA, e nao so a linha no painel: com a busca
        // automatica o app acha coisa enquanto voce faz outra coisa, e um
        // aviso que exige olhar a tela nao avisa ninguem.
        notifyHotLeads(
          platform: onde,
          count: quantos,
          bestTitle: titulo,
          bestScore: score,
        );
      case 'leads_changed':
        // O poller achou coisa nova. A lista se atualiza sozinha — sem isto,
        // o Lucas so veria os leads novos na proxima vez que trocasse de aba.
        ref.invalidate(leadsProvider);
      case 'log':
        log.add(event['message'] as String);
      case 'status_changed':
        ref.invalidate(statusProvider);
      case 'queue_changed':
        // A fila escoando empurra isto a cada envio — a tela acompanha ao vivo.
        ref.invalidate(queueProvider);
        ref.invalidate(statusProvider);
        ref.invalidate(leadsProvider);
        // `sentProvider` faltava aqui: uma proposta que acabou de sair entra em
        // "No ar" no banco, mas a seção só mostrava na próxima troca de aba.
        // A fila e as propostas no ar são a MESMA lista em dois momentos, então
        // o evento que mexe numa mexe na outra.
        ref.invalidate(sentProvider);
    }
    return event;
  });
});

// ---------------------------------------------------------------------------
// Status e leads
// ---------------------------------------------------------------------------

final statusProvider = FutureProvider<AppStatus>(
  (ref) => ref.watch(apiProvider).status(),
);

/// Filtro de score mínimo. O score PRIORIZA, não barra — conexão é barata —
/// então o padrão é 0: tudo aparece, ordenado por relevância.
/// A plataforma em foco na tela de Leads.
///
/// Provider e nao estado local do widget porque a barra de ferramentas e a
/// lista sao irmas: o botao precisa saber a aba para dizer "Buscar na Upwork",
/// e a lista precisa saber para filtrar. Mesmo motivo do filtro de score.
class PlatformTab extends Notifier<String> {
  @override
  String build() => 'workana';

  void set(String platform) => state = platform;
}

final platformTabProvider = NotifierProvider<PlatformTab, String>(
  PlatformTab.new,
);

class MinScoreFilter extends Notifier<int> {
  @override
  int build() => 0;

  void set(int value) => state = value;
}

final minScoreFilterProvider = NotifierProvider<MinScoreFilter, int>(
  MinScoreFilter.new,
);

/// Filtro por CLASSE de trabalho (`explicativo`, `animado`, ...). Vazio = tudo.
///
/// Complementa o score mínimo em vez de repetir: o slider corta por "quão bom",
/// isto corta por "que tipo". Um dia em que ele só quer explicativo é um
/// clique, não uma conta de qual número de score corresponde àquela banda.
class WorkTierFilter extends Notifier<Set<String>> {
  @override
  Set<String> build() => const {};

  void toggle(String tier) {
    final novo = {...state};
    novo.contains(tier) ? novo.remove(tier) : novo.add(tier);
    state = novo;
  }

  void clear() => state = const {};
}

final workTierFilterProvider = NotifierProvider<WorkTierFilter, Set<String>>(
  WorkTierFilter.new,
);

class LeadsNotifier extends AsyncNotifier<List<Lead>> {
  @override
  Future<List<Lead>> build() async {
    // Busca a lista INTEIRA (score >= 0). O filtro de score mínimo é aplicado na
    // tela, localmente — assim mover o slider é instantâneo e não re-busca no
    // backend a cada micro-movimento (o que causava o flicker).
    return ref.watch(apiProvider).leads(minScore: 0);
  }

  /// Busca na plataforma. Não trava a UI: o WebSocket vai narrando o progresso.
  Future<void> search({String platform = 'workana'}) async {
    state = const AsyncValue.loading();
    try {
      final api = ref.read(apiProvider);
      await api.search(platform: platform);
      state = AsyncValue.data(await api.leads(minScore: 0));
      ref.invalidate(statusProvider);
    } on NotLoggedInException catch (e, st) {
      // NÃO é um erro qualquer: a tela mostra o banner de login. Sem isso, a
      // sessão expirada apareceria como "0 leads" e você acharia que não há
      // trabalho — que era o comportamento do v1.
      ref
          .read(activityLogProvider.notifier)
          .add('Sessão expirada na ${e.platform}.');
      state = AsyncValue.error(e, st);
    } catch (e, st) {
      ref.read(activityLogProvider.notifier).add('Falha na busca: $e');
      state = AsyncValue.error(e, st);
    }
  }

  Future<void> dismiss(int leadId) async {
    // Some da lista na hora; o backend confirma depois.
    final atual = state.value ?? const <Lead>[];
    state = AsyncValue.data(atual.where((l) => l.id != leadId).toList());
    try {
      await ref.read(apiProvider).dismiss(leadId);
    } catch (e) {
      ref.read(activityLogProvider.notifier).add('Falha ao dispensar: $e');
      ref.invalidateSelf();
    }
  }

  /// Recalcula os scores com os pesos atuais.
  ///
  /// O `try/catch` não é cerimônia: sem ele, a exceção subia para o `onPressed`
  /// do botão e o Flutter a engolia no console. A rota vinha estourando 500 há
  /// tempos (um `cfg.pace` que sobreviveu à aposentadoria do `Pace`) e o
  /// sintoma visível era nenhum — o botão simplesmente "não fazia nada".
  Future<void> rescore() async {
    final log = ref.read(activityLogProvider.notifier);
    try {
      final n = await ref.read(apiProvider).rescore();
      log.add('$n leads repontuados.');
      ref.invalidateSelf();
    } catch (e) {
      log.add('Falha ao repontuar: $e');
    }
  }
}

final leadsProvider = AsyncNotifierProvider<LeadsNotifier, List<Lead>>(
  LeadsNotifier.new,
);

// ---------------------------------------------------------------------------
// A fila de propostas — o centro do app.
// ---------------------------------------------------------------------------

class QueueNotifier extends AsyncNotifier<QueueState> {
  @override
  Future<QueueState> build() => ref.watch(apiProvider).queue();

  /// Enfileira. VOCÊ definiu preço, mensagem, portfólios e anexos.
  Future<String?> enqueue({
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
    try {
      await ref
          .read(apiProvider)
          .enqueue(
            leadId: leadId,
            bidAmount: bidAmount,
            message: message,
            portfolioRefs: portfolioRefs,
            attachmentNames: attachmentNames,
            paymentMode: paymentMode,
            projectDuration: projectDuration,
            boostConnects: boostConnects,
            rateIncreaseEvery: rateIncreaseEvery,
            rateIncreasePercent: rateIncreasePercent,
          );
      ref.invalidateSelf();
      ref.invalidate(statusProvider);
      return null;
    } on ApiException catch (e) {
      // Ex.: 409 quando o lead já está na fila. A guarda contra envio
      // duplicado é do backend; aqui só mostramos o motivo.
      return e.message;
    }
  }

  Future<void> drain() async {
    await ref.read(apiProvider).drainQueue();
    ref.invalidateSelf();
  }

  /// O botão de pânico.
  Future<void> stop() async {
    await ref.read(apiProvider).stopQueue();
    ref.invalidateSelf();
  }

  Future<void> cancel(int id) async {
    await ref.read(apiProvider).cancelQueued(id);
    ref.invalidateSelf();
    ref.invalidate(statusProvider);
  }

  Future<void> retry(int id) async {
    await ref.read(apiProvider).retryQueued(id);
    ref.invalidateSelf();
  }

  /// Você concluiu o envio na Workana (o caso do CAPTCHA no meio do envio).
  /// Invalida o status junto: o teto diário e o "enviadas hoje" mudam.
  Future<void> markSent(int id) async {
    await ref.read(apiProvider).markQueuedSent(id);
    ref.invalidateSelf();
    ref.invalidate(statusProvider);
  }

  /// Ajusta uma proposta que ainda esta na fila -- texto, valor, entregaveis.
  Future<void> updateDraft(
    int id, {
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
    await ref
        .read(apiProvider)
        .updateQueued(
          id,
          bidAmount: bidAmount,
          message: message,
          portfolioRefs: portfolioRefs,
          attachmentNames: attachmentNames,
          paymentMode: paymentMode,
          projectDuration: projectDuration,
          boostConnects: boostConnects,
          rateIncreaseEvery: rateIncreaseEvery,
          rateIncreasePercent: rateIncreasePercent,
        );
    ref.invalidateSelf();
  }
}

final queueProvider = AsyncNotifierProvider<QueueNotifier, QueueState>(
  QueueNotifier.new,
);
