/// As abas de plataforma da tela de Leads.
///
/// Abas, e não uma lista única com selo, porque as duas plataformas não são
/// comparáveis num olhar: uma cobra em real e a outra em dólar, uma tem conexão
/// barata e a outra cobra 9 connects por proposta. Misturadas, a ordenação por
/// score sugeriria uma comparação que não existe — um lead de R$ 800 e um de
/// US$ 800 lado a lado, como se fossem a mesma decisão.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/providers.dart';
import '../../core/theme.dart';

/// O que a UI precisa saber de cada plataforma.
typedef PlatformInfo = ({
  String label,
  String currency,

  /// Como a plataforma chama a moeda de candidatura. Na Workana são "conexões"
  /// e são baratas; na Upwork são "connects" e custam dinheiro de verdade.
  String bidCurrency,
  IconData icon,
});

const kPlatforms = <String, PlatformInfo>{
  'workana': (
    label: 'Workana',
    currency: 'BRL',
    bidCurrency: 'conexões',
    icon: Icons.work_outline,
  ),
  'upwork': (
    label: 'Upwork',
    currency: 'USD',
    bidCurrency: 'connects',
    icon: Icons.public,
  ),
  // Candidatar-se no Contra não consome saldo nenhum.
  'contra': (
    label: 'Contra',
    currency: 'USD',
    bidCurrency: '',
    icon: Icons.handshake_outlined,
  ),
};

PlatformInfo platformInfo(String key) =>
    kPlatforms[key] ??
    (
      label: key,
      currency: 'BRL',
      bidCurrency: 'conexões',
      icon: Icons.work_outline,
    );

/// A linha de abas. `ChoiceChip`, o mesmo padrão do histórico em `sent_section`.
class PlatformTabs extends ConsumerWidget {
  const PlatformTabs({super.key, required this.contagem});

  /// Quantos leads visíveis cada plataforma tem. O número na aba é o que
  /// evita a pergunta "será que não achou nada, ou estou na aba errada?".
  final Map<String, int> contagem;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final atual = ref.watch(platformTabProvider);

    return Wrap(
      spacing: 8,
      children: [
        for (final entry in kPlatforms.entries)
          ChoiceChip(
            avatar: Icon(
              entry.value.icon,
              size: 15,
              color: atual == entry.key
                  ? AppColors.primary
                  : AppColors.textMuted,
            ),
            label: Text(
              '${entry.value.label}  ${contagem[entry.key] ?? 0}',
              style: const TextStyle(fontSize: 12.5),
            ),
            selected: atual == entry.key,
            onSelected: (_) =>
                ref.read(platformTabProvider.notifier).set(entry.key),
          ),
      ],
    );
  }
}

/// A linha de abas dos AJUSTES.
///
/// Separada da `PlatformTabs` acima porque a seleção é local ao card: trocar de
/// plataforma nos Ajustes não deve mexer na aba que você deixou aberta na tela
/// de Leads.
///
/// Uma só, compartilhada pelos três cards que a usam. Eram três cópias
/// privadas, e a terceira ia nascer junto com a correção dos interruptores por
/// plataforma — o momento certo de parar de copiar.
class SettingsPlatformTabs extends StatelessWidget {
  const SettingsPlatformTabs({
    super.key,
    required this.atual,
    required this.onChanged,
    this.comMoeda = false,
  });

  final String atual;
  final ValueChanged<String> onChanged;

  /// Mostra a moeda no rótulo. Vale no editor de preços, onde a moeda É o
  /// assunto; nos outros cards seria ruído.
  final bool comMoeda;

  @override
  Widget build(BuildContext context) => Wrap(
    spacing: 8,
    children: [
      for (final e in kPlatforms.entries)
        ChoiceChip(
          avatar: Icon(
            e.value.icon,
            size: 15,
            color: atual == e.key ? AppColors.primary : AppColors.textMuted,
          ),
          label: Text(
            comMoeda ? '${e.value.label} · ${e.value.currency}' : e.value.label,
            style: const TextStyle(fontSize: 12.5),
          ),
          selected: atual == e.key,
          onSelected: (_) => onChanged(e.key),
        ),
    ],
  );
}

/// O selo de origem no card do lead.
///
/// Discreto de propósito: dentro de uma aba, todos os cards são da mesma
/// plataforma, então o selo é confirmação e não informação nova. Ele existe
/// para o momento em que você volta ao app sem lembrar em que aba parou.
class PlatformChip extends StatelessWidget {
  const PlatformChip({super.key, required this.platform});

  final String platform;

  @override
  Widget build(BuildContext context) {
    final info = platformInfo(platform);
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(info.icon, size: 12, color: AppColors.textMuted),
        const SizedBox(width: 3),
        Text(
          info.label,
          style: const TextStyle(fontSize: 11, color: AppColors.textMuted),
        ),
      ],
    );
  }
}
