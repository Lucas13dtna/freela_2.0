import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../core/api.dart';
import '../../core/providers.dart';
import '../../core/theme.dart';
import '../../models/queue_item.dart';
import 'sent_section.dart';
import '../../core/money.dart';
import '../leads/enqueue_dialog.dart';

/// A fila de propostas.
///
/// Você triaga os leads e enfileira com o preço que definiu. Aqui a fila escoa —
/// uma proposta a cada 30 segundos — enquanto você faz outra coisa.
class QueueScreen extends ConsumerWidget {
  const QueueScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final fila = ref.watch(queueProvider);

    return fila.when(
      loading: () => const Center(child: CircularProgressIndicator()),
      error: (e, _) => Center(child: Text('Erro ao ler a fila: $e')),
      data: (q) => Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _Toolbar(state: q),
          const SizedBox(height: 14),
          Expanded(
            // Uma rolagem só para a fila e para as propostas no ar: são o
            // mesmo assunto em dois momentos — a caminho e já lá fora.
            child: ListView(
              padding: const EdgeInsets.only(right: 8, bottom: 20),
              children: [
                if (q.items.isEmpty)
                  const _Empty()
                else
                  for (final item in q.items) _Item(item: item),
                const SizedBox(height: 22),
                const SentSection(),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _Toolbar extends ConsumerWidget {
  final QueueState state;
  const _Toolbar({required this.state});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final n = ref.read(queueProvider.notifier);
    // maxPerDay <= 0 significa SEM TETO — nunca bloqueia por limite diário.
    final semTeto = state.maxPerDay <= 0;
    final atingiuTeto = !semTeto && state.sentToday >= state.maxPerDay;

    return Row(
      children: [
        if (state.draining)
          // O botão de pânico. Para a fila na hora.
          FilledButton.icon(
            style: FilledButton.styleFrom(backgroundColor: AppColors.danger),
            onPressed: n.stop,
            icon: const Icon(Icons.stop_rounded, size: 20),
            label: const Text('Parar fila'),
          )
        else
          FilledButton.icon(
            onPressed: (state.pending == 0 || atingiuTeto) ? null : n.drain,
            icon: const Icon(Icons.send_rounded, size: 18),
            label: Text('Enviar fila (${state.pending})'),
          ),
        const SizedBox(width: 16),
        if (state.draining)
          const Row(
            children: [
              SizedBox(
                width: 14,
                height: 14,
                child: CircularProgressIndicator(strokeWidth: 2),
              ),
              SizedBox(width: 8),
              Text(
                'Enviando, uma a cada 30s...',
                style: TextStyle(color: AppColors.textMuted, fontSize: 13),
              ),
            ],
          )
        else if (atingiuTeto)
          const Text(
            'Teto diário atingido. A fila volta amanhã.',
            style: TextStyle(color: AppColors.warning, fontSize: 13),
          ),
        const Spacer(),
        if (state.failed > 0) ...[
          Icon(Icons.error_outline, size: 16, color: AppColors.danger),
          const SizedBox(width: 6),
          Text(
            '${state.failed} ${state.failed == 1 ? 'falhou' : 'falharam'}',
            style: const TextStyle(color: AppColors.danger, fontSize: 13),
          ),
          const SizedBox(width: 20),
        ],
        Text(
          semTeto
              ? 'Enviadas hoje: ${state.sentToday}'
              : 'Enviadas hoje: ${state.sentToday}/${state.maxPerDay}',
          style: const TextStyle(color: AppColors.textMuted, fontSize: 13),
        ),
      ],
    );
  }
}

class _Item extends ConsumerWidget {
  final QueueItem item;
  const _Item({required this.item});

  /// Onde vale a pena conferir antes de enviar.
  ///
  /// Só a Upwork, hoje, e o critério é o custo: lá a proposta custa 9 connects
  /// de um saldo de 32; na Workana a conexão é barata e sem teto, e um botão a
  /// mais no cartão custaria mais atenção do que economiza. Lista de quem TEM,
  /// como os entregáveis — o padrão é a ausência.
  ///
  /// O Contra entra por outro motivo: a candidatura é grátis, mas o adapter é
  /// novo (24/09/2026) e conferir é o jeito de validar os seletores ao vivo
  /// sem mandar nada.
  bool get _temConferencia =>
      item.leadUrl.contains('upwork.com') ||
      item.leadUrl.contains('contra.com');

  /// Reabre o MESMO diálogo de enfileirar, já preenchido.
  ///
  /// Em vez de um segundo editor aqui dentro: os campos que só existem lá
  /// (portfólios, anexos, e os da plataforma) ficariam inalcançáveis, e dois
  /// editores divergiriam na primeira vez que alguém mexesse em um deles.
  ///
  /// Precisa do LEAD, que o item da fila não carrega — ele traz só o título.
  /// Busca na lista de leads; se o lead já saiu da listagem, avisa em vez de
  /// abrir um diálogo pela metade.
  /// Preenche a proposta no navegador e para, para você conferir e enviar.
  ///
  /// Existe pela economia da Upwork: 9 connects por proposta de um saldo de 32
  /// são TRÊS tentativas. Um campo obrigatório que o preenchimento erre não
  /// devolve "faltou o campo X" — devolve "o formulário continuou na tela", e o
  /// saldo já foi. Isto valida cada seletor contra o site real por zero
  /// connects, e continua útil depois como o caminho de "quero olhar esta
  /// aqui antes".
  ///
  /// A proposta NÃO muda de estado: se você fechar sem enviar, nada aconteceu.
  Future<void> _conferir(BuildContext context, WidgetRef ref) async {
    final messenger = ScaffoldMessenger.of(context);
    messenger.showSnackBar(
      const SnackBar(content: Text('Preenchendo no navegador...')),
    );
    try {
      final msg = await ref.read(apiProvider).previewQueued(item.id);
      messenger.showSnackBar(
        SnackBar(content: Text(msg), duration: const Duration(seconds: 8)),
      );
    } on ApiException catch (e) {
      messenger.showSnackBar(
        SnackBar(content: Text('Não consegui preencher: ${e.message}')),
      );
    }
    ref.invalidate(statusProvider);
  }

  Future<void> _editar(BuildContext context, WidgetRef ref) async {
    final leads = ref.read(leadsProvider).value ?? const [];
    final lead = leads.where((l) => l.id == item.leadId).firstOrNull;

    if (lead == null) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text(
            'O lead saiu da listagem. Busque de novo na plataforma para editar '
            'esta proposta.',
          ),
        ),
      );
      return;
    }

    await showDialog<void>(
      context: context,
      builder: (_) => EnqueueDialog(lead: lead, editando: item),
    );
  }

  /// Confirma antes de marcar. Um clique errado aqui não some com a proposta —
  /// ela deixa de ser enviada e você só descobre não vendo resposta nenhuma.
  Future<void> _confirmarEnvioManual(
    BuildContext context,
    QueueNotifier n,
  ) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Já enviei esta', style: TextStyle(fontSize: 17)),
        content: SizedBox(
          width: 380,
          child: Text(
            'Confirma que a proposta para "${item.leadTitle}" já foi enviada '
            'por você na Workana?\n\n'
            'Ela sai da fila e passa a contar como enviada — o app não vai '
            'mandá-la de novo.',
            style: const TextStyle(fontSize: 13.5, height: 1.45),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Cancelar'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Sim, já enviei'),
          ),
        ],
      ),
    );
    if (ok == true) await n.markSent(item.id);
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final n = ref.read(queueProvider.notifier);

    final (cor, rotulo, icone) = switch (item.status) {
      'sending' => (AppColors.primary, 'Enviando', Icons.upload_rounded),
      'failed' => (AppColors.danger, 'Falhou', Icons.error_outline),
      _ => (AppColors.textMuted, 'Na fila', Icons.schedule),
    };

    return AppCard(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.fromLTRB(16, 14, 16, 14),
      radius: 10,
      accent: cor,
      accentWidth: 4,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(icone, size: 16, color: cor),
              const SizedBox(width: 8),
              Text(
                rotulo,
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w700,
                  color: cor,
                ),
              ),
              // Sem valor (as candidaturas do Contra): sem selo. "US$ 0" diria
              // que você se ofereceu de graça.
              if (item.bidAmount > 0) ...[
                const SizedBox(width: 12),
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 8,
                    vertical: 2,
                  ),
                  decoration: BoxDecoration(
                    color: AppColors.success.withValues(alpha: 0.1),
                    borderRadius: BorderRadius.circular(5),
                  ),
                  child: Text(
                    formatMoney(item.bidAmount, item.currency),
                    style: const TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w800,
                      color: AppColors.success,
                    ),
                  ),
                ),
              ],
              const SizedBox(width: 10),
              Text(
                'score ${item.scoreAtSend}',
                style: const TextStyle(
                  fontSize: 12,
                  color: AppColors.textMuted,
                ),
              ),
              const Spacer(),
              if (item.isFailed)
                TextButton.icon(
                  onPressed: () => n.retry(item.id),
                  icon: const Icon(Icons.refresh, size: 16),
                  label: const Text('Tentar de novo'),
                ),
              // Só enquanto está na fila. Em SENDING o navegador já está
              // preenchendo o formulário, e o backend recusa a edição.
              if (item.isQueued)
                TextButton.icon(
                  onPressed: () => _editar(context, ref),
                  icon: const Icon(Icons.edit_outlined, size: 16),
                  label: const Text('Editar'),
                ),
              if (item.isQueued && _temConferencia)
                TextButton.icon(
                  onPressed: () => _conferir(context, ref),
                  icon: const Icon(Icons.preview_outlined, size: 16),
                  label: const Text('Conferir no site'),
                ),
              // Quando a Workana pede o CAPTCHA no meio do envio e você conclui
              // a proposta à mão, ela FOI — mas o app a devolveu para a fila e
              // reenviaria ao liberar, gastando outra conexão e mandando duas
              // mensagens ao mesmo cliente. Este botão é como você conta ao app
              // o que aconteceu do lado de fora.
              if (!item.isSending)
                TextButton.icon(
                  onPressed: () => _confirmarEnvioManual(context, n),
                  icon: const Icon(Icons.check_circle_outline, size: 16),
                  label: const Text('Já enviei'),
                ),
              if (!item.isSending)
                IconButton(
                  tooltip: 'Remover da fila',
                  icon: const Icon(Icons.close, size: 18),
                  onPressed: () => n.cancel(item.id),
                ),
            ],
          ),
          const SizedBox(height: 6),
          InkWell(
            onTap: () => launchUrl(Uri.parse(item.leadUrl)),
            child: Text(
              item.leadTitle,
              style: const TextStyle(
                fontSize: 14.5,
                fontWeight: FontWeight.w600,
              ),
            ),
          ),

          // A CAUSA REAL da falha. O v1 mostrava só "Proposal Failed." e
          // engolia o motivo — você nunca sabia se era a Workana, o seletor,
          // ou a sua conexão.
          if (item.isFailed && item.error != null) ...[
            const SizedBox(height: 10),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: AppColors.danger.withValues(alpha: 0.06),
                borderRadius: BorderRadius.circular(7),
              ),
              child: SelectableText(
                item.error!,
                style: const TextStyle(
                  fontSize: 11.5,
                  height: 1.4,
                  color: AppColors.danger,
                ),
              ),
            ),
            if (item.attempts > 1)
              Padding(
                padding: const EdgeInsets.only(top: 5),
                child: Text(
                  '${item.attempts} tentativas',
                  style: const TextStyle(
                    fontSize: 11,
                    color: AppColors.textMuted,
                  ),
                ),
              ),
          ],
        ],
      ),
    );
  }
}

class _Empty extends ConsumerWidget {
  const _Empty();

  @override
  Widget build(BuildContext context, WidgetRef ref) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 28),
    child: Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        const Icon(
          Icons.playlist_add_check,
          size: 48,
          color: AppColors.textMuted,
        ),
        const SizedBox(height: 12),
        const Text(
          'A fila está vazia.',
          style: TextStyle(fontSize: 16, color: AppColors.textMuted),
        ),
        const SizedBox(height: 6),
        const Text(
          'Vá em Leads, defina o preço de cada proposta e enfileire.\n'
          'Depois volte aqui e mande todas de uma vez.',
          textAlign: TextAlign.center,
          style: TextStyle(color: AppColors.textMuted, height: 1.5),
        ),
        const SizedBox(height: 18),
        OutlinedButton.icon(
          onPressed: () => ref.read(navIndexProvider.notifier).set(0),
          icon: const Icon(Icons.bolt, size: 18),
          label: const Text('Ir para os leads'),
        ),
      ],
    ),
  );
}
