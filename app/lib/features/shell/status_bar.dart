import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/providers.dart';
import '../../core/theme.dart';
import '../leads/platform_tabs.dart';

/// A faixa de ALERTA do topo. Só aparece quando há algo a fazer.
///
/// Até 02/10/2026 era uma barra fixa com logo, nome, status do Chrome, outbox,
/// gasto de IA e a fila — e a logo aparecia três vezes (janela, barra lateral e
/// aqui). O Lucas pediu para tirar: do que ela mostrava, o que ele usa é o
/// número de enviadas por dia, que foi para o rodapé da barra lateral
/// (`SentTodayCounter`). O que fica aqui é o que NÃO pode ser discreto: a
/// automação parada por desafio, o navegador em uso manual e o backend fora.
class StatusBar extends ConsumerWidget {
  const StatusBar({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final status = ref.watch(statusProvider);

    // Bloqueado, a faixa vira o alerta. É deliberado: quando a plataforma nos
    // barrou, nenhum outro indicador importa.
    final s = status.value;
    if (s != null && s.blocked) {
      return _BlockedBanner(reason: s.blockReason, platform: s.blockedPlatform);
    }
    if (s != null && s.manualHold) {
      return const _ManualHoldBanner();
    }
    if (status.hasError && s == null) {
      return Container(
        height: 40,
        padding: const EdgeInsets.symmetric(horizontal: 20),
        color: AppColors.danger.withValues(alpha: 0.1),
        child: Row(
          children: [
            const Icon(Icons.cloud_off, color: AppColors.danger, size: 18),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                'Backend indisponível: ${status.error}',
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(color: AppColors.danger),
              ),
            ),
          ],
        ),
      );
    }
    return const SizedBox.shrink();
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

/// Quantas propostas saíram hoje, no rodapé da barra lateral.
///
/// O único dado da antiga barra superior que o Lucas quis manter. Vertical e
/// compacto porque mora numa coluna de ~80px. Vermelho no teto diário: não é
/// erro, mas muda o que acontece se você mandar escoar — a fila para.
class SentTodayCounter extends ConsumerWidget {
  const SentTodayCounter({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final status = ref.watch(statusProvider).value;
    if (status == null) return const SizedBox.shrink();

    final semTeto = status.maxPerDay <= 0;
    final noTeto = !semTeto && status.sentToday >= status.maxPerDay;
    final cor = noTeto ? AppColors.danger : AppColors.primary;

    return Tooltip(
      message:
          '${status.sentToday} proposta(s) enviada(s) hoje'
          '${semTeto ? ' (sem teto diário)' : ' de um teto de ${status.maxPerDay}'}.'
          '${noTeto ? '\n\nO teto de hoje foi atingido: a fila não escoa mais até amanhã.' : ''}',
      child: Container(
        width: 64,
        padding: const EdgeInsets.symmetric(vertical: 8),
        decoration: BoxDecoration(
          color: cor.withValues(alpha: 0.1),
          borderRadius: BorderRadius.circular(10),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(
              semTeto
                  ? '${status.sentToday}'
                  : '${status.sentToday}/${status.maxPerDay}',
              style: TextStyle(
                fontSize: 16,
                fontWeight: FontWeight.w800,
                color: cor,
              ),
            ),
            Text(
              'enviadas\nhoje',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 10.5, height: 1.15, color: cor),
            ),
          ],
        ),
      ),
    );
  }
}
