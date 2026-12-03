import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api.dart';
import '../../core/providers.dart';
import 'platform_tabs.dart';
import '../../core/theme.dart';
import 'enqueue_dialog.dart';
import 'lead_card.dart';

class LeadsScreen extends ConsumerWidget {
  const LeadsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final leads = ref.watch(leadsProvider);
    final minScore = ref.watch(minScoreFilterProvider);
    final tiers = ref.watch(workTierFilterProvider);

    // Quais leads já viraram proposta. Vem da FILA, não do lead: `QueueItemOut`
    // já traz o `lead_id`, então cruzar as duas listas aqui evita uma consulta
    // por lead no backend.
    //
    // E resolve de graça o "restaurar o botão se sair da fila": o backend só
    // devolve na fila o que está em queued/sending/failed, então uma proposta
    // cancelada some daqui sozinha. O evento `queue_changed` já invalida os dois
    // providers (ver core/providers.dart), então isso acompanha ao vivo.
    final naFila = {
      for (final item in ref.watch(queueProvider).value?.items ?? const [])
        item.leadId: item.status,
    };

    final aba = ref.watch(platformTabProvider);
    // A contagem sai da lista COMPLETA, antes de qualquer filtro: o numero na
    // aba responde "tem lead ali?", nao "tem lead ali que passa nos filtros que
    // eu escolhi aqui" — que seria uma pergunta sobre a outra aba.
    final porPlataforma = <String, int>{};
    for (final l in ref.watch(leadsProvider).value ?? const []) {
      porPlataforma[l.platform] = (porPlataforma[l.platform] ?? 0) + 1;
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        PlatformTabs(contagem: porPlataforma),
        const SizedBox(height: 12),
        _Toolbar(minScore: minScore, platform: aba),
        const SizedBox(height: 10),
        _FiltroDeClasse(selecionadas: tiers),
        const SizedBox(height: 12),
        Expanded(
          child: leads.when(
            loading: () => _Busy(platform: aba),
            error: (e, _) => e is NotLoggedInException
                ? _LoginExpired(error: e)
                : _Error(message: '$e', platform: aba),
            data: (all) {
              // Filtros aplicados AQUI, na tela — instantâneo, sem re-buscar
              // no backend (era o que fazia o slider piscar).
              final daPlataforma = all.where((l) => l.platform == aba);
              final list = daPlataforma
                  .where((l) => l.score >= minScore)
                  .where((l) => tiers.isEmpty || tiers.contains(l.workTier))
                  .toList();
              // "Vazio" agora e por ABA: ter 40 leads da Workana nao significa
              // que a aba da Upwork tem o que mostrar.
              if (daPlataforma.isEmpty) return _Empty(platform: aba);
              if (list.isEmpty) {
                return _NadaNoFiltro(minScore: minScore, tiers: tiers);
              }
              return ListView.builder(
                padding: const EdgeInsets.only(right: 8, bottom: 20),
                itemCount: list.length,
                itemBuilder: (_, i) {
                  final lead = list[i];
                  return LeadCard(
                    lead: lead,
                    queueStatus: naFila[lead.id],
                    onDismiss: () =>
                        ref.read(leadsProvider.notifier).dismiss(lead.id),
                    onEnqueue: () => showDialog<void>(
                      context: context,
                      builder: (_) => EnqueueDialog(lead: lead),
                    ),
                    onOpenQueue: () =>
                        ref.read(navIndexProvider.notifier).set(1),
                  );
                },
              );
            },
          ),
        ),
      ],
    );
  }
}

class _Toolbar extends ConsumerWidget {
  final int minScore;
  final String platform;
  const _Toolbar({required this.minScore, required this.platform});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final busy = ref.watch(leadsProvider).isLoading;

    // Wrap, não Row: numa janela estreita (o mínimo é 900 lógicos, e numa tela
    // 1080p a 125% sobram ~1229) esta barra estourava em ~90px, com a tarja
    // amarela de overflow por cima do botão de repontuar.
    return Wrap(
      crossAxisAlignment: WrapCrossAlignment.center,
      spacing: 8,
      runSpacing: 8,
      children: [
        FilledButton.icon(
          onPressed: busy
              ? null
              : () =>
                    ref.read(leadsProvider.notifier).search(platform: platform),
          icon: busy
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(
                    strokeWidth: 2,
                    color: Colors.white,
                  ),
                )
              : const Icon(Icons.refresh, size: 18),
          label: Text(
            busy ? 'Buscando...' : 'Buscar na ${platformInfo(platform).label}',
          ),
        ),
        Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            const SizedBox(width: 8),
            const Text(
              'Score mínimo',
              style: TextStyle(color: AppColors.textMuted),
            ),
            SizedBox(
              width: 150,
              child: Slider(
                value: minScore.toDouble(),
                max: 100,
                divisions: 20,
                label: '$minScore',
                onChanged: (v) =>
                    ref.read(minScoreFilterProvider.notifier).set(v.round()),
              ),
            ),
            Text(
              '$minScore',
              style: const TextStyle(fontWeight: FontWeight.w700),
            ),
          ],
        ),
        // Navegador visível: para depurar (ver o que a automação faz) e para
        // fazer login. O login sobrevive à troca — o perfil é persistente.
        const _BrowserToggle(),
        TextButton.icon(
          onPressed: () => ref.read(leadsProvider.notifier).rescore(),
          icon: const Icon(Icons.calculate_outlined, size: 18),
          label: const Text('Repontuar'),
        ),
      ],
    );
  }
}

class _BrowserToggle extends ConsumerWidget {
  const _BrowserToggle();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final status = ref.watch(statusProvider).value;
    final foraDaTela = status?.browserOffscreen ?? false;

    return TextButton.icon(
      onPressed: () async {
        await ref.read(apiProvider).setOffscreen(!foraDaTela);
        ref.invalidate(statusProvider);
        ref.invalidate(settingsProvider); // é o mesmo interruptor dos Ajustes
      },
      icon: Icon(
        foraDaTela ? Icons.visibility_off : Icons.visibility,
        size: 18,
      ),
      label: Text(foraDaTela ? 'Janela escondida' : 'Janela visível'),
      style: TextButton.styleFrom(
        foregroundColor: foraDaTela ? AppColors.textMuted : AppColors.highlight,
      ),
    );
  }
}

/// Sessão expirada.
///
/// O v1 falharia em silêncio aqui: o parser não acharia nenhum card na página
/// de login e a busca terminaria "com sucesso", trazendo zero projetos. Você
/// concluiria que não há trabalho — quando na verdade só precisa logar de novo.
class _LoginExpired extends ConsumerStatefulWidget {
  final NotLoggedInException error;
  const _LoginExpired({required this.error});

  @override
  ConsumerState<_LoginExpired> createState() => _LoginExpiredState();
}

class _LoginExpiredState extends ConsumerState<_LoginExpired> {
  bool _abrindo = false;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 560),
        child: AppCard(
          padding: const EdgeInsets.all(28),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(
                Icons.lock_outline,
                size: 44,
                color: AppColors.warning,
              ),
              const SizedBox(height: 14),
              Text(
                'Sua sessão na ${widget.error.platform} expirou',
                style: const TextStyle(
                  fontSize: 18,
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 10),
              const Text(
                'O app vai abrir o navegador para você entrar. Sua senha é digitada '
                'no site da plataforma — o app nunca a vê nem a guarda.\n\n'
                'Depois de logar, volte aqui e busque de novo. O login fica salvo.',
                textAlign: TextAlign.center,
                style: TextStyle(color: AppColors.textMuted, height: 1.5),
              ),
              const SizedBox(height: 22),
              Row(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  FilledButton.icon(
                    onPressed: _abrindo
                        ? null
                        : () async {
                            setState(() => _abrindo = true);
                            // A plataforma da ABA: e nela que a busca acabou
                            // de falhar por falta de login.
                            await ref
                                .read(apiProvider)
                                .openLogin(platform: ref.read(platformTabProvider));
                            ref.invalidate(statusProvider);
                            if (mounted) setState(() => _abrindo = false);
                          },
                    icon: _abrindo
                        ? const SizedBox(
                            width: 14,
                            height: 14,
                            child: CircularProgressIndicator(
                              strokeWidth: 2,
                              color: Colors.white,
                            ),
                          )
                        : const Icon(Icons.open_in_browser, size: 18),
                    label: const Text('Abrir navegador para logar'),
                  ),
                  const SizedBox(width: 10),
                  OutlinedButton(
                    onPressed: () => ref.read(leadsProvider.notifier).search(),
                    child: const Text('Já logei, buscar'),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _Busy extends StatelessWidget {
  final String platform;
  const _Busy({required this.platform});
  @override
  Widget build(BuildContext context) => Center(
    child: Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        const CircularProgressIndicator(),
        const SizedBox(height: 16),
        Text(
          'Lendo a ${platformInfo(platform).label}...',
          style: const TextStyle(color: AppColors.textMuted),
        ),
        SizedBox(height: 4),
        Text(
          'As páginas são abertas em paralelo.',
          style: TextStyle(fontSize: 12, color: AppColors.textMuted),
        ),
      ],
    ),
  );
}

/// Os tipos de trabalho, na ORDEM DE VALOR do ranking.
///
/// Vale a pena serem chips e não um dropdown: a ordem da esquerda para a
/// direita é a própria hierarquia, então a barra também ensina o modelo.
const _kTiers = <String, String>{
  'explicativo': 'Explicativo / SaaS',
  'animado': 'Animado',
  'institucional': 'Institucional',
  'edicao': 'Edição',
  'indefinido': 'Indefinido',
  'pessoal': 'Pessoal',
  // Só no Contra, que lista logo, site e UI junto com vídeo. Fim do ranking.
  'nao_video': 'Não é vídeo',
};

class _FiltroDeClasse extends ConsumerWidget {
  final Set<String> selecionadas;
  const _FiltroDeClasse({required this.selecionadas});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final filtro = ref.read(workTierFilterProvider.notifier);
    return Wrap(
      spacing: 6,
      runSpacing: 6,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        for (final e in _kTiers.entries)
          FilterChip(
            label: Text(e.value),
            selected: selecionadas.contains(e.key),
            onSelected: (_) => filtro.toggle(e.key),
            showCheckmark: false,
            visualDensity: VisualDensity.compact,
          ),
        if (selecionadas.isNotEmpty)
          TextButton(onPressed: filtro.clear, child: const Text('Limpar')),
      ],
    );
  }
}

class _NadaNoFiltro extends StatelessWidget {
  final int minScore;
  final Set<String> tiers;
  const _NadaNoFiltro({required this.minScore, required this.tiers});

  @override
  Widget build(BuildContext context) {
    // Dizer QUAL filtro esvaziou a lista, porque agora são dois e o usuário
    // não deve ter que adivinhar em qual mexer.
    final porClasse = tiers.isNotEmpty;
    final motivo = porClasse && minScore > 0
        ? 'Nenhum lead dessas classes com score ≥ $minScore.'
        : porClasse
        ? 'Nenhum lead das classes selecionadas.'
        : 'Nenhum lead com score ≥ $minScore.';
    final saida = porClasse
        ? 'Selecione mais classes ou limpe o filtro.'
        : 'Abaixe o score mínimo para ver mais.';

    return Center(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          const Icon(
            Icons.filter_alt_off_outlined,
            size: 44,
            color: AppColors.textMuted,
          ),
          const SizedBox(height: 12),
          Text(
            motivo,
            style: const TextStyle(fontSize: 15, color: AppColors.textMuted),
          ),
          const SizedBox(height: 4),
          Text(
            saida,
            style: const TextStyle(fontSize: 12, color: AppColors.textMuted),
          ),
        ],
      ),
    );
  }
}

class _Empty extends StatelessWidget {
  const _Empty({required this.platform});

  final String platform;

  @override
  Widget build(BuildContext context) {
    final nome = platformInfo(platform).label;
    return Center(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          const Icon(
            Icons.inbox_outlined,
            size: 48,
            color: AppColors.textMuted,
          ),
          const SizedBox(height: 12),
          Text(
            'Nenhum lead da $nome por aqui.',
            style: const TextStyle(fontSize: 16, color: AppColors.textMuted),
          ),
          const SizedBox(height: 4),
          Text(
            'Clique em "Buscar na $nome" para procurar projetos.',
            style: const TextStyle(color: AppColors.textMuted),
          ),
        ],
      ),
    );
  }
}

/// O v1 mostrava "Fail to Update Projects" e pronto. Aqui o erro diz o que houve.
class _Error extends StatelessWidget {
  final String message;
  final String platform;
  const _Error({required this.message, required this.platform});

  @override
  Widget build(BuildContext context) => Center(
    child: ConstrainedBox(
      constraints: const BoxConstraints(maxWidth: 520),
      child: AppCard(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(Icons.error_outline, size: 40, color: AppColors.danger),
            const SizedBox(height: 12),
            const Text(
              'A busca falhou',
              style: TextStyle(fontSize: 17, fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 8),
            Text(
              message,
              textAlign: TextAlign.center,
              style: const TextStyle(color: AppColors.textMuted),
            ),
            const SizedBox(height: 8),
            Text(
              'Se a ${platformInfo(platform).label} mudou o layout, o parser para '
              'de achar projetos. Nesse caso, rode os testes do backend — eles '
              'apontam o seletor quebrado.',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 12, color: AppColors.textMuted),
            ),
          ],
        ),
      ),
    ),
  );
}
