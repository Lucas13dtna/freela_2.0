import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/providers.dart';
import '../../core/theme.dart';
import 'settings_screen.dart';

/// IA (Claude API) — opcional. Liga/desliga, chave, modelo, teto de gasto e o
/// medidor de custo do mês. Sem chave, o app funciona no template estático.
class AiSettings extends ConsumerStatefulWidget {
  final Map<String, dynamic> values;
  const AiSettings({super.key, required this.values});
  @override
  ConsumerState<AiSettings> createState() => _AiSettingsState();
}

/// Sentinela combinada com o backend: "mantenha a chave já salva, não troque".
/// O backend nunca devolve a chave real; devolve isto quando há uma configurada.
const _secretKept = '__KEEP__';

class _AiSettingsState extends ConsumerState<AiSettings> {
  late final TextEditingController _key;
  late final TextEditingController _model;
  late final TextEditingController _budget;
  late final TextEditingController _guidance;
  late bool _enabled;
  late bool _hadKey; // já existe uma chave salva no backend?
  bool _obscure = true;

  @override
  void initState() {
    super.initState();
    final v = widget.values;
    // A chave NUNCA chega em texto puro: vem o marcador (_secretKept) ou vazio.
    // O campo começa vazio; só se digita algo para TROCAR.
    _hadKey = (v['ai_api_key'] as String?) == _secretKept;
    _key = TextEditingController();
    _model = TextEditingController(
      text: (v['ai_model'] as String?) ?? 'claude-opus-4-8',
    );
    _budget = TextEditingController(
      text: (v['ai_monthly_budget_usd'] as num?)?.toStringAsFixed(0) ?? '10',
    );
    _guidance = TextEditingController(
      text: (v['ai_draft_guidance'] as String?) ?? '',
    );
    _enabled = (v['ai_enabled'] as bool?) ?? false;
  }

  @override
  void dispose() {
    _key.dispose();
    _model.dispose();
    _budget.dispose();
    _guidance.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return SettingsCard(
      title: 'Inteligência artificial',
      subtitle:
          'A IA lê o briefing e redige a proposta. É opcional: sem chave, o app '
          'usa o template. A assinatura Claude Pro NÃO cobre a API — a chave é '
          'criada no Console da Anthropic e cobrada por uso (≈ US\$ 3 / 100 propostas).',
      children: [
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: const Text('Usar IA', style: TextStyle(fontSize: 14)),
          subtitle: const Text(
            'Habilita "Analisar briefing" e "Redigir com IA" no envio.',
            style: TextStyle(fontSize: 12, color: AppColors.textMuted),
          ),
          value: _enabled,
          onChanged: (v) => setState(() => _enabled = v),
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _key,
          obscureText: _obscure,
          decoration: InputDecoration(
            labelText: 'Chave da API (ANTHROPIC_API_KEY)',
            hintText: _hadKey
                ? '•••••••• (uma chave já está salva)'
                : 'sk-ant-...',
            helperText: _hadKey
                ? 'Deixe em branco para manter a chave atual; digite para trocá-la.'
                : 'Fica só neste computador. O backend nunca a devolve pela API.',
            helperMaxLines: 2,
            suffixIcon: IconButton(
              icon: Icon(
                _obscure ? Icons.visibility : Icons.visibility_off,
                size: 18,
              ),
              onPressed: () => setState(() => _obscure = !_obscure),
            ),
          ),
        ),
        const SizedBox(height: 12),
        Row(
          children: [
            Expanded(
              child: TextField(
                controller: _model,
                decoration: const InputDecoration(labelText: 'Modelo'),
              ),
            ),
            const SizedBox(width: 12),
            SizedBox(
              width: 160,
              child: TextField(
                controller: _budget,
                keyboardType: TextInputType.number,
                inputFormatters: [
                  FilteringTextInputFormatter.allow(RegExp(r'[0-9.]')),
                ],
                decoration: const InputDecoration(
                  labelText: 'Teto do mês',
                  prefixText: 'US\$ ',
                  helperText: '0 = sem teto',
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 16),
        const Text(
          'Orientações para a redação',
          style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w700),
        ),
        const SizedBox(height: 4),
        const Text(
          'Instruções em texto que a IA segue ao escrever a proposta (tom, '
          'foco, o que mencionar). Separado do perfil — aqui é COMO escrever.',
          style: TextStyle(
            fontSize: 12,
            color: AppColors.textMuted,
            height: 1.4,
          ),
        ),
        const SizedBox(height: 8),
        TextField(
          controller: _guidance,
          maxLines: 6,
          minLines: 4,
          style: const TextStyle(fontSize: 13, height: 1.4),
          decoration: const InputDecoration(
            hintText: '- O texto deve ser curto e orientado a resultados...',
          ),
        ),
        const SizedBox(height: 12),
        const _CostMeter(),
        const SizedBox(height: 12),
        Align(
          alignment: Alignment.centerRight,
          child: FilledButton(
            onPressed: () async {
              final typed = _key.text.trim();
              // Vazio + já havia chave = manter (envia a sentinela). Vazio sem
              // chave = limpar. Preenchido = trocar.
              final keyValue = typed.isNotEmpty
                  ? typed
                  : (_hadKey ? _secretKept : '');
              await saveSettings(context, ref, {
                'ai_enabled': _enabled,
                'ai_api_key': keyValue,
                'ai_model': _model.text.trim().isEmpty
                    ? 'claude-opus-4-8'
                    : _model.text.trim(),
                'ai_monthly_budget_usd':
                    double.tryParse(_budget.text.replaceAll(',', '.')) ?? 10,
                'ai_draft_guidance': _guidance.text,
              });
              if (mounted) {
                setState(() {
                  _hadKey = keyValue.isNotEmpty;
                  _key.clear();
                });
              }
              ref.invalidate(aiUsageProvider);
            },
            child: const Text('Salvar'),
          ),
        ),
      ],
    );
  }
}

/// O medidor de gasto do mês. Sem surpresa na fatura.
class _CostMeter extends ConsumerWidget {
  const _CostMeter();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final usage = ref.watch(aiUsageProvider);
    return usage.when(
      loading: () => const SizedBox(
        height: 20,
        child: Center(
          child: SizedBox(
            width: 16,
            height: 16,
            child: CircularProgressIndicator(strokeWidth: 2),
          ),
        ),
      ),
      error: (e, _) => Text(
        'Não foi possível ler o uso: $e',
        style: const TextStyle(fontSize: 12, color: AppColors.danger),
      ),
      data: (u) {
        final teto = u.monthBudgetUsd;
        final frac = teto > 0 ? (u.monthCostUsd / teto).clamp(0.0, 1.0) : 0.0;
        final perto = teto > 0 && frac >= 0.8;
        return Container(
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(
            color: AppColors.secondaryContainer,
            borderRadius: BorderRadius.circular(10),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  const Text(
                    'Gasto do mês',
                    style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700),
                  ),
                  const Spacer(),
                  Text(
                    teto > 0
                        ? 'US\$ ${u.monthCostUsd.toStringAsFixed(2)} / ${teto.toStringAsFixed(0)}'
                        : 'US\$ ${u.monthCostUsd.toStringAsFixed(2)}',
                    style: TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w800,
                      color: perto ? AppColors.danger : AppColors.textPrimary,
                    ),
                  ),
                ],
              ),
              if (teto > 0) ...[
                const SizedBox(height: 8),
                ClipRRect(
                  borderRadius: BorderRadius.circular(4),
                  child: LinearProgressIndicator(
                    value: frac,
                    minHeight: 6,
                    backgroundColor: Colors.white,
                    color: perto ? AppColors.danger : AppColors.success,
                  ),
                ),
              ],
              const SizedBox(height: 8),
              Text(
                '${u.calls} chamada(s) · ${u.inputTokens} tokens de entrada · '
                '${u.outputTokens} de saída · ${u.cacheReadTokens} lidos do cache',
                style: const TextStyle(
                  fontSize: 11.5,
                  color: AppColors.textMuted,
                ),
              ),
              if (u.reason != null) ...[
                const SizedBox(height: 6),
                Text(
                  u.reason!,
                  style: const TextStyle(
                    fontSize: 11.5,
                    color: AppColors.warning,
                  ),
                ),
              ],
            ],
          ),
        );
      },
    );
  }
}
