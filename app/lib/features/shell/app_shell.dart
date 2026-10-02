import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/providers.dart';
import '../../core/theme.dart';
import '../leads/leads_screen.dart';
import '../queue/queue_screen.dart';
import '../settings/settings_screen.dart';
import 'activity_panel.dart';
import 'status_bar.dart';

/// A casca do app.
///
/// A navegação mudou de eixo em relação ao v1: não é mais por PLATAFORMA
/// (aba Workana, aba Contra), é por ETAPA DO TRABALHO — e a fila é a segunda
/// parada natural depois de triar os leads.
///
/// São três abas. Pipeline e Dashboard saíram quando o acompanhamento de
/// contrato virou um app próprio (MoveSet Metrics): o que restava do
/// follow-up — as propostas no ar, esperando desfecho — coube dentro da Fila,
/// que é onde elas já nasciam.
class AppShell extends ConsumerWidget {
  const AppShell({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    // Mantém o WebSocket vivo enquanto o app estiver aberto.
    ref.watch(eventsProvider);

    final index = ref.watch(navIndexProvider);
    final fila = ref.watch(queueProvider).value;
    final pendentes = fila?.pending ?? 0;
    final falhas = fila?.failed ?? 0;

    return Scaffold(
      body: Column(
        children: [
          const StatusBar(),
          Expanded(
            child: Row(
              children: [
                NavigationRail(
                  selectedIndex: index,
                  onDestinationSelected: ref
                      .read(navIndexProvider.notifier)
                      .set,
                  labelType: NavigationRailLabelType.all,
                  // Cores, indicador e tipografia vêm do `navigationRailTheme`.
                  leading: const Padding(
                    padding: EdgeInsets.only(top: 4, bottom: 18),
                    child: AppLogo(size: 30),
                  ),
                  // O que sobrou da barra superior: as enviadas de hoje e o
                  // registro de atividade, no rodapé.
                  trailingAtBottom: true,
                  trailing: const Padding(
                    padding: EdgeInsets.only(bottom: 12),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        SentTodayCounter(),
                        SizedBox(height: 6),
                        ActivityButton(),
                      ],
                    ),
                  ),
                  destinations: [
                    const NavigationRailDestination(
                      icon: Icon(Icons.bolt_outlined),
                      selectedIcon: Icon(Icons.bolt),
                      label: Text('Leads'),
                    ),
                    NavigationRailDestination(
                      icon: _FilaBadge(
                        pendentes: pendentes,
                        falhas: falhas,
                        child: const Icon(Icons.playlist_play_outlined),
                      ),
                      selectedIcon: _FilaBadge(
                        pendentes: pendentes,
                        falhas: falhas,
                        child: const Icon(Icons.playlist_play),
                      ),
                      label: const Text('Fila'),
                    ),
                    const NavigationRailDestination(
                      icon: Icon(Icons.settings_outlined),
                      selectedIcon: Icon(Icons.settings),
                      label: Text('Ajustes'),
                    ),
                  ],
                ),
                Expanded(
                  child: Padding(
                    padding: const EdgeInsets.fromLTRB(24, 20, 24, 0),
                    child: switch (index) {
                      0 => const LeadsScreen(),
                      1 => const QueueScreen(),
                      _ => const SettingsScreen(),
                    },
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// O contador sobre o ícone da Fila.
///
/// Vermelho quando há falha, marinho quando é só espera — e a falha vence o
/// número de pendentes, porque uma proposta que não saiu é a única das duas que
/// exige você. Estava escrito duas vezes, uma para o ícone normal e outra para o
/// selecionado, e as duas cópias tinham de concordar na regra da cor.
class _FilaBadge extends StatelessWidget {
  final int pendentes;
  final int falhas;
  final Widget child;

  const _FilaBadge({
    required this.pendentes,
    required this.falhas,
    required this.child,
  });

  /// A precedencia e por URGENCIA, nao por quantidade: uma falha pede conserto;
  /// a fila comum nao pede nada — ela ja foi aprovada e esta so esperando a vez.
  @override
  Widget build(BuildContext context) {
    final (numero, cor) = falhas > 0
        ? (falhas, AppColors.danger)
        : (pendentes, AppColors.primary);

    return Badge(
      isLabelVisible: numero > 0,
      backgroundColor: cor,
      label: Text('$numero'),
      child: child,
    );
  }
}
