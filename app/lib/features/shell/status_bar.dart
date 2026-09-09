import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/providers.dart';
import '../../core/theme.dart';
import '../leads/platform_tabs.dart';
import '../../models/status.dart';
import 'activity_panel.dart';

/// A barra de status. Você sempre sabe o que o app está fazendo.
class StatusBar extends ConsumerWidget {
  const StatusBar({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final status = ref.watch(statusProvider);

    // Bloqueado, a barra INTEIRA vira o alerta. É deliberado: quando a
    // plataforma nos barrou, nenhum outro indicador importa, e um aviso
    // discreto ao lado dos outros seria ignorado exatamente na hora errada.
    final s = status.value;
    if (s != null && s.blocked) {
      return _BlockedBanner(
        reason: s.blockReason,
        platform: s.blockedPlatform,
      );
    }
    if (s != null && s.manualHold) {
      return const _ManualHoldBanner();
    }

    return Container(
      height: 56,
      // Menos folga à direita: o botão de atividade já traz a sua própria área
      // de toque de 40px.
      padding: const EdgeInsets.fromLTRB(20, 0, 8, 0),
      decoration: const BoxDecoration(
        color: AppColors.surface,
        boxShadow: [kCardShadow],
      ),
      child: status.when(
        loading: () => const Row(children: [Text('Conectando...')]),
        error: (e, _) => Row(
          children: [
            const Icon(Icons.cloud_off, color: AppColors.danger, size: 18),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                'Backend indisponível: $e',
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(color: AppColors.danger),
              ),
            ),
          ],
        ),
        data: (s) => _Bar(status: s),
      ),
    );
  }
}

/// A automação está PARADA porque a plataforma interpôs um desafio.
///
/// Isto é o oposto de um erro comum: não há "tentar de novo". Cada nova
/// tentativa contra um bloqueio ativo confirma para a Workana que existe um
/// robô do outro lado — é assim que um captcha vira uma conta suspensa. Por
/// isso o app não se libera sozinho: quem diz que resolveu é você.
class _BlockedBanner extends ConsumerWidget {
  final String reason;

  /// QUAL plataforma caiu. Sem isto o banner dizia "a Workana pediu
  /// verificação" mesmo quando quem pediu era a Upwork, e o botão levava ao
  /// site errado — no exato momento em que ir ao lugar certo mais importa.
  final String platform;
  const _BlockedBanner({required this.reason, required this.platform});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Container(
      height: 56,
      padding: const EdgeInsets.symmetric(horizontal: 20),
      decoration: const BoxDecoration(color: AppColors.danger),
      child: Row(
        children: [
          const Icon(Icons.gpp_maybe, color: Colors.white, size: 20),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  'Automação parada: a ${platformInfo(platform).label} pediu '
                  'verificação.',
                  style: const TextStyle(
                    color: Colors.white,
                    fontWeight: FontWeight.w700,
                    fontSize: 13,
                  ),
                ),
                Text(
                  reason.isEmpty
                      ? 'Abra a ${platformInfo(platform).label}, resolva o '
                            'desafio e libere aqui.'
                      : '$reason — resolva na ${platformInfo(platform).label} '
                            'e libere aqui.',
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(color: Colors.white70, fontSize: 11),
                ),
              ],
            ),
          ),
          const SizedBox(width: 12),
          TextButton(
            onPressed: () async {
              await ref.read(apiProvider).openLogin(platform: platform);
              ref.invalidate(statusProvider);
            },
            style: TextButton.styleFrom(foregroundColor: Colors.white),
            child: const Text('Abrir navegador'),
          ),
          const SizedBox(width: 4),
          FilledButton(
            onPressed: () async {
              await ref.read(apiProvider).finishLogin();
              await ref.read(apiProvider).unblock();
              ref.invalidate(statusProvider);
            },
            style: FilledButton.styleFrom(
              backgroundColor: Colors.white,
              foregroundColor: AppColors.danger,
            ),
            child: const Text('Já resolvi'),
          ),
        ],
      ),
    );
  }
}

/// Você está com o navegador na mão (login aberto). A automação espera.
class _ManualHoldBanner extends ConsumerWidget {
  const _ManualHoldBanner();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Container(
      height: 56,
      padding: const EdgeInsets.symmetric(horizontal: 20),
      decoration: const BoxDecoration(color: AppColors.highlight),
      child: Row(
        children: [
          const Icon(Icons.pan_tool_alt, color: Colors.white, size: 20),
          const SizedBox(width: 10),
          const Expanded(
            child: Text(
              'Navegador em uso manual. Faça o login na janela do Chrome — '
              'a automação está pausada até você avisar.',
              style: TextStyle(color: Colors.white, fontSize: 13),
            ),
          ),
          FilledButton(
            onPressed: () async {
              await ref.read(apiProvider).finishLogin();
              ref.invalidate(statusProvider);
            },
            style: FilledButton.styleFrom(
              backgroundColor: Colors.white,
              foregroundColor: AppColors.highlight,
            ),
            child: const Text('Já fiz login'),
          ),
        ],
      ),
    );
  }
}

class _Bar extends StatelessWidget {
  final AppStatus status;
  const _Bar({required this.status});

  @override
  Widget build(BuildContext context) {
    return Row(
      children: [
        const AppLogo(size: 21),
        const SizedBox(width: 9),
        const Text(
          'MoveSet Freelas',
          style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15),
        ),
        const SizedBox(width: 24),

        // O miolo encolhe, as pontas não. A barra tem altura fixa (56), então
        // ela não pode virar `Wrap` como as toolbars das telas: o que sobra é
        // deixar os dois indicadores de texto cederem espaço com reticências.
        // Na largura mínima da janela (900 lógicos) a linha cheia — nome maior,
        // chip do outbox visível, medidor de IA e chip da fila — não cabia.
        Flexible(
          child: _Dot(
            ok: status.browserRunning,
            label: status.browserRunning
                ? 'Chrome ${status.browserOffscreen ? 'escondido' : 'visível'}'
                : 'Chrome parado',
          ),
        ),
        const SizedBox(width: 20),
        Flexible(child: _OutboxChip(status: status)),

        const Spacer(),
        if (status.aiEnabled) ...[
          _Info(
            icon: Icons.auto_awesome,
            text: 'IA: US\$ ${status.aiCostThisMonthUsd.toStringAsFixed(2)}',
            tooltip: 'Gasto com a Claude API neste mês.',
          ),
          const SizedBox(width: 14),
        ],
        _QueueChip(status: status),
        const SizedBox(width: 4),
        const ActivityButton(),
      ],
    );
  }
}

/// Contratos fechados esperando para chegar na MoveSet Metrics.
///
/// Aqui morava o indicador de ritmo em relação à meta de receita, que sumiu
/// junto com o financeiro. No lugar ficou algo mais útil de ter sempre à
/// vista: um outbox que falha em silêncio é o mesmo que não ter integração —
/// e a Metrics passa a maior parte do tempo fechada, então pendência é normal.
/// Só não pode ser invisível.
class _OutboxChip extends StatelessWidget {
  final AppStatus status;
  const _OutboxChip({required this.status});

  @override
  Widget build(BuildContext context) {
    if (status.outboxPending == 0) return const SizedBox.shrink();
    final n = status.outboxPending;

    return Tooltip(
      message:
          '$n contrato${n == 1 ? '' : 's'} fechado${n == 1 ? '' : 's'} '
          'aguardando a MoveSet Metrics.\n\n'
          'Nada se perde: eles são entregues assim que ela abrir.',
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          const Icon(
            Icons.cloud_upload_outlined,
            size: 15,
            color: AppColors.textMuted,
          ),
          const SizedBox(width: 6),
          Flexible(
            child: Text(
              '$n aguardando a Metrics',
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                fontSize: 12.5,
                color: AppColors.textMuted,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// Quanto há na fila e quanto já saiu hoje.
///
/// Aqui morava um chip de MODO ("Você define tudo" / "App enfileira" /
/// "Autônomo"). Ele existia para distinguir quem enchia a fila de quem a
/// escoava — e essas automações foram arrancadas: você enfileira, você manda
/// escoar. Sem modo a distinguir, o que sobra de útil é o número.
class _QueueChip extends StatelessWidget {
  final AppStatus status;
  const _QueueChip({required this.status});

  @override
  Widget build(BuildContext context) {
    final semTeto = status.maxPerDay <= 0;
    final enviadas = semTeto
        ? '${status.sentToday} hoje'
        : '${status.sentToday}/${status.maxPerDay} hoje';

    // O teto batido não é erro, mas muda o que acontece se você mandar escoar:
    // a fila para. Vale a cor.
    final noTeto = !semTeto && status.sentToday >= status.maxPerDay;
    final cor = noTeto ? AppColors.danger : AppColors.primary;

    return Tooltip(
      message:
          '${status.queueSize} proposta(s) na fila.\n'
          '${status.sentToday} enviada(s) hoje'
          '${semTeto ? ' (sem teto diário)' : ' de um teto de ${status.maxPerDay}'}.'
          '${noTeto ? '\n\nO teto de hoje foi atingido: a fila não escoa mais até amanhã.' : ''}',
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
        decoration: BoxDecoration(
          color: cor.withValues(alpha: 0.1),
          borderRadius: BorderRadius.circular(8),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
              noTeto ? Icons.block : Icons.playlist_play,
              size: 16,
              color: cor,
            ),
            const SizedBox(width: 6),
            Text(
              '${status.queueSize} na fila · $enviadas',
              style: TextStyle(
                fontSize: 12.5,
                fontWeight: FontWeight.w700,
                color: cor,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _Dot extends StatelessWidget {
  final bool ok;
  final String label;
  const _Dot({required this.ok, required this.label});

  @override
  Widget build(BuildContext context) => Row(
    mainAxisSize: MainAxisSize.min,
    children: [
      Container(
        width: 8,
        height: 8,
        decoration: BoxDecoration(
          color: ok ? AppColors.success : AppColors.textMuted,
          shape: BoxShape.circle,
        ),
      ),
      const SizedBox(width: 7),
      Flexible(
        child: Text(
          label,
          overflow: TextOverflow.ellipsis,
          style: const TextStyle(fontSize: 12.5, color: AppColors.textMuted),
        ),
      ),
    ],
  );
}

class _Info extends StatelessWidget {
  final IconData icon;
  final String text;
  final String tooltip;
  const _Info({required this.icon, required this.text, required this.tooltip});

  @override
  Widget build(BuildContext context) => Tooltip(
    message: tooltip,
    child: Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(icon, size: 15, color: AppColors.textMuted),
        const SizedBox(width: 6),
        Text(
          text,
          style: const TextStyle(fontSize: 12.5, color: AppColors.textMuted),
        ),
      ],
    ),
  );
}
