import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/providers.dart';
import '../../core/theme.dart';
import 'settings_screen.dart';

/// Os tipos de trabalho, na ORDEM DE VALOR do ranking, com o que cada um
/// significa. As chaves espelham os valores do enum `ServiceTier` do backend.
///
/// A ordem aqui é a do RANKING, não a do preço — e é de propósito que elas não
/// coincidam: institucional custa mais que animado, embora animado ranqueie
/// acima. O ranking mede o quanto o Lucas quer o trabalho; o preço mede a
/// âncora de mercado daquele tipo de vídeo. A legenda abaixo diz isso na tela,
/// para que a inversão não pareça um bug quando ele estiver editando.
const _kTiers = <String, (String, String)>{
  'explicativo': (
    'Explicativo / SaaS',
    'Explicar um produto de software. O trabalho ideal.',
  ),
  'animado': ('Animado', 'Animação e motion sem contexto de produto.'),
  'institucional': ('Institucional', 'Apresentação de empresa, VSL, treinamento.'),
  'edicao': ('Edição', 'Reels, cortes, legendas. Trabalho de volume.'),
  'indefinido': ('Indefinido', 'Quando o app não conseguiu classificar.'),
  'pessoal': ('Pessoal', 'Casamento, anime, TCC. Fundo do ranking.'),
};

/// Preços por tipo de serviço.
///
/// IMPORTANTE: os valores que vieram no app são ESTIMATIVA (derivados do
/// histórico do Lucas). Ele precisa corrigir com os números reais dele.
///
/// Este editor já foi uma lista de REGRAS, cada uma com o próprio conjunto de
/// termos, em que a primeira que casasse vencia. Isso deu duas classificações
/// independentes do mesmo texto — uma para o ranking, outra para o preço — e
/// elas divergiam em silêncio. Agora a classificação é uma só, e aqui se edita
/// apenas o VALOR de cada tipo; os termos vivem em `taxonomy_terms`, no
/// backend.
class BidRulesEditor extends ConsumerStatefulWidget {
  const BidRulesEditor({super.key});

  @override
  ConsumerState<BidRulesEditor> createState() => _BidRulesEditorState();
}

class _BidRulesEditorState extends ConsumerState<BidRulesEditor> {
  bool _carregado = false;
  final _defaultCtrl = TextEditingController();
  final Map<String, TextEditingController> _ctrls = {};

  @override
  void dispose() {
    _defaultCtrl.dispose();
    for (final c in _ctrls.values) {
      c.dispose();
    }
    super.dispose();
  }

  void _load(Map<String, dynamic> settings) {
    if (_carregado) return;
    _carregado = true;

    final valores =
        (settings['bid_amounts_by_tier'] as Map?)?.cast<String, dynamic>() ??
        const {};
    for (final tier in _kTiers.keys) {
      _ctrls[tier] = TextEditingController(
        text: (valores[tier] as num?)?.toStringAsFixed(0) ?? '0',
      );
    }
    _defaultCtrl.text =
        (settings['bid_default_amount'] as num?)?.toStringAsFixed(0) ?? '600';
  }

  double _num(TextEditingController c, double fallback) =>
      double.tryParse(c.text.replaceAll(',', '.')) ?? fallback;

  Future<void> _save() async {
    await saveSettings(context, ref, {
      'bid_amounts_by_tier': {
        for (final tier in _kTiers.keys) tier: _num(_ctrls[tier]!, 0),
      },
      'bid_default_amount': _num(_defaultCtrl, 600),
    });
  }

  @override
  Widget build(BuildContext context) {
    final settings = ref.watch(settingsProvider).value;
    if (settings == null) return const SizedBox.shrink();
    _load(settings);

    return SettingsCard(
      title: 'Preços por tipo de serviço',
      subtitle:
          'O valor sugerido ao enfileirar, pelo tipo de projeto detectado. É só '
          'sugestão — você sempre ajusta na hora. ATENÇÃO: estes valores '
          'começaram como estimativa; corrija com os seus números reais.',
      children: [
        for (final e in _kTiers.entries)
          _linha(tier: e.key, nome: e.value.$1, descricao: e.value.$2),
        const Divider(height: 28),
        Row(
          children: [
            SizedBox(width: 130, child: _campo(_defaultCtrl, dense: false)),
            const SizedBox(width: 14),
            const Expanded(
              child: Text(
                'Valor padrão (quando o tipo não tem valor configurado)',
                style: TextStyle(fontSize: 13, color: AppColors.textMuted),
              ),
            ),
          ],
        ),
        const SizedBox(height: 12),
        const Text(
          'A ordem acima é a do RANKING. O preço não segue a mesma ordem, e '
          'está certo: institucional costuma pagar mais que uma animação '
          'avulsa, mesmo aparecendo mais abaixo na lista.',
          style: TextStyle(fontSize: 11.5, color: AppColors.textMuted),
        ),
        const SizedBox(height: 16),
        Align(
          alignment: Alignment.centerRight,
          child: FilledButton(
            onPressed: _save,
            child: const Text('Salvar preços'),
          ),
        ),
      ],
    );
  }

  Widget _campo(TextEditingController c, {bool dense = true}) => TextField(
    controller: c,
    keyboardType: TextInputType.number,
    inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'[0-9.]'))],
    decoration: InputDecoration(prefixText: 'R\$ ', isDense: dense),
  );

  Widget _linha({
    required String tier,
    required String nome,
    required String descricao,
  }) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(width: 130, child: _campo(_ctrls[tier]!)),
          const SizedBox(width: 14),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  nome,
                  style: const TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  descricao,
                  style: const TextStyle(
                    fontSize: 11,
                    color: AppColors.textMuted,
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
