import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/providers.dart';
import '../../core/theme.dart';
import 'settings_screen.dart';

/// Preços por tipo de serviço.
///
/// IMPORTANTE: os valores que vieram no app são ESTIMATIVA (derivados do
/// histórico do Lucas). Ele precisa corrigir com os números reais dele. A regra
/// classifica o projeto pelo título/descrição; a PRIMEIRA que casa vence, por
/// isso a ordem importa (as premium vêm primeiro).
class BidRulesEditor extends ConsumerStatefulWidget {
  const BidRulesEditor({super.key});

  @override
  ConsumerState<BidRulesEditor> createState() => _BidRulesEditorState();
}

class _BidRulesEditorState extends ConsumerState<BidRulesEditor> {
  List<Map<String, dynamic>>? _rules;
  final _defaultCtrl = TextEditingController();
  final Map<int, TextEditingController> _amountCtrls = {};

  @override
  void dispose() {
    _defaultCtrl.dispose();
    for (final c in _amountCtrls.values) {
      c.dispose();
    }
    super.dispose();
  }

  void _load(Map<String, dynamic> settings) {
    if (_rules != null) return;
    _rules = ((settings['bid_rules'] as List?) ?? [])
        .map((e) => (e as Map).cast<String, dynamic>())
        .toList();
    for (var i = 0; i < _rules!.length; i++) {
      _amountCtrls[i] = TextEditingController(
        text: (_rules![i]['amount'] as num?)?.toStringAsFixed(0) ?? '0',
      );
    }
    _defaultCtrl.text =
        (settings['bid_default_amount'] as num?)?.toStringAsFixed(0) ?? '600';
  }

  Future<void> _save() async {
    for (var i = 0; i < _rules!.length; i++) {
      _rules![i]['amount'] =
          double.tryParse(_amountCtrls[i]!.text.replaceAll(',', '.')) ?? 0;
    }
    await saveSettings(context, ref, {
      'bid_rules': _rules,
      'bid_default_amount':
          double.tryParse(_defaultCtrl.text.replaceAll(',', '.')) ?? 600,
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
          'O valor sugerido ao enfileirar, pelo tipo de projeto. É só sugestão — '
          'você sempre ajusta na hora. ATENÇÃO: estes valores começaram como '
          'estimativa; corrija com os seus números reais.',
      children: [
        for (var i = 0; i < _rules!.length; i++) _ruleRow(i),
        const Divider(height: 28),
        Row(
          children: [
            SizedBox(
              width: 130,
              child: TextField(
                controller: _defaultCtrl,
                keyboardType: TextInputType.number,
                inputFormatters: [
                  FilteringTextInputFormatter.allow(RegExp(r'[0-9.]')),
                ],
                decoration: const InputDecoration(prefixText: 'R\$ '),
              ),
            ),
            const SizedBox(width: 14),
            const Expanded(
              child: Text(
                'Valor padrão (quando nenhuma regra casa)',
                style: TextStyle(fontSize: 13, color: AppColors.textMuted),
              ),
            ),
          ],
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

  Widget _ruleRow(int i) {
    final rule = _rules![i];
    final terms = (rule['match_any'] as List?)?.cast<String>() ?? const [];
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: 130,
            child: TextField(
              controller: _amountCtrls[i],
              keyboardType: TextInputType.number,
              inputFormatters: [
                FilteringTextInputFormatter.allow(RegExp(r'[0-9.]')),
              ],
              decoration: const InputDecoration(
                prefixText: 'R\$ ',
                isDense: true,
              ),
            ),
          ),
          const SizedBox(width: 14),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  rule['name']?.toString() ?? '',
                  style: const TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  'casa com: ${terms.take(6).join(', ')}${terms.length > 6 ? '...' : ''}',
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
