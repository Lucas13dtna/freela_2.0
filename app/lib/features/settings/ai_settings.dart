import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/providers.dart';
import '../../core/theme.dart';
import '../../models/ai.dart';
import '../leads/platform_tabs.dart';
import 'settings_screen.dart';

/// IA — opcional. Liga/desliga, plano Claude primeiro, chave da API de
/// fallback e modelo. Sem plano nem chave, o app funciona no template
/// estático. Não há teto nem medidor de gasto: quando o plano bate no limite ou
/// falta crédito na API, a chamada falha com o motivo.
class AiSettings extends ConsumerStatefulWidget {
  final Map<String, dynamic> values;
  const AiSettings({super.key, required this.values});
  @override
  ConsumerState<AiSettings> createState() => _AiSettingsState();
}


class _AiSettingsState extends ConsumerState<AiSettings> {
  late final TextEditingController _model;
  final _guidance = TextEditingController();
  final _maxChars = TextEditingController();

  /// As orientações e o tamanho são POR PLATAFORMA. Até 02/10/2026 este card
  /// editava só o global, enquanto a Upwork e o Contra tinham o próprio texto
  /// (semeado pelas migrações) e era ESSE que chegava à IA: o que se salvava
  /// aqui não valia para elas, e nada na tela dizia isso.
  String _plataforma = 'workana';
  String? _carregadaPara;
  late bool _enabled;

  @override
  void initState() {
    super.initState();
    final v = widget.values;
    _model = TextEditingController(
      text: (v['ai_model'] as String?) ?? 'claude-sonnet-5-5',
    );
    _enabled = (v['ai_enabled'] as bool?) ?? false;
  }

  /// Por onde a IA está saindo agora, segundo o backend.
  String _origem(AiUsage? u) {
    if (u == null) return '';
    if (u.reason != null) return u.reason!;
    if (u.source == 'plan') {
      return 'Saindo pelo plano Claude (assinatura). Nunca usa a API paga.';
    }
    return '';
  }

  @override
  void dispose() {
    _model.dispose();
    _guidance.dispose();
    _maxChars.dispose();
    super.dispose();
  }

  /// Espelha `get_platform_setting`: override se houver, global se não.
  Map<String, dynamic> _vigentes(Map<String, dynamic> s) {
    final over =
        (s['platform_settings'] as Map?)?.cast<String, dynamic>() ?? const {};
    final dela = (over[_plataforma] as Map?)?.cast<String, dynamic>() ?? const {};
    return {...s, ...dela};
  }

  /// Mescla no dicionário INTEIRO: o backend grava `platform_settings` como um
  /// valor só, e mandar só esta aba apagaria os ajustes das outras.
  Map<String, dynamic> _overridesComEstaAba() {
    final over = <String, dynamic>{
      ...((widget.values['platform_settings'] as Map?)
              ?.cast<String, dynamic>() ??
          const {}),
    };
    over[_plataforma] = {
      ...((over[_plataforma] as Map?)?.cast<String, dynamic>() ?? const {}),
      'ai_draft_guidance': _guidance.text,
      'ai_draft_max_chars': int.tryParse(_maxChars.text.trim()) ?? 0,
    };
    return over;
  }

  void _loadPlataforma() {
    if (_carregadaPara == _plataforma) return;
    _carregadaPara = _plataforma;
    final v = _vigentes(widget.values);
    _guidance.text = (v['ai_draft_guidance'] as String?) ?? '';
    _maxChars.text = '${(v['ai_draft_max_chars'] as num?)?.toInt() ?? 0}';
  }

  @override
  Widget build(BuildContext context) {
    _loadPlataforma();
    return SettingsCard(
      title: 'Inteligência artificial',
      subtitle:
          'A IA lê o briefing e redige a proposta. Usa primeiro o seu plano '
          'Claude (o login do Claude Code neste computador); a chave da API, '
          'cobrada por uso, fica de reserva para quando o plano falhar.',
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
        if (_origem(ref.watch(aiUsageProvider).value).isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text(
              _origem(ref.watch(aiUsageProvider).value),
              style: const TextStyle(fontSize: 12, color: AppColors.textMuted),
            ),
          ),
        const SizedBox(height: 12),
        TextField(
          controller: _model,
          decoration: const InputDecoration(labelText: 'Modelo'),
        ),
        const SizedBox(height: 16),
        const Text(
          'Orientações para a redação',
          style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w700),
        ),
        const SizedBox(height: 4),
        const Text(
          'Instruções em texto que a IA segue ao escrever a proposta (tom, '
          'foco, o que mencionar). Separado do perfil — aqui é COMO escrever. '
          'Cada plataforma tem as suas: a Upwork e o Contra escrevem em inglês.',
          style: TextStyle(
            fontSize: 12,
            color: AppColors.textMuted,
            height: 1.4,
          ),
        ),
        const SizedBox(height: 8),
        SettingsPlatformTabs(
          atual: _plataforma,
          onChanged: (p) => setState(() {
            _plataforma = p;
            _carregadaPara = null;
          }),
        ),
        const SizedBox(height: 10),
        TextField(
          controller: _guidance,
          maxLines: 8,
          minLines: 4,
          style: const TextStyle(fontSize: 13, height: 1.4),
          decoration: const InputDecoration(
            hintText: '- O texto deve ser curto e orientado a resultados...',
          ),
        ),
        const SizedBox(height: 12),
        SizedBox(
          width: 260,
          child: TextField(
            controller: _maxChars,
            keyboardType: TextInputType.number,
            inputFormatters: [FilteringTextInputFormatter.digitsOnly],
            decoration: InputDecoration(
              labelText: 'Tamanho máximo da proposta',
              suffixText: 'caracteres',
              helperText: _plataforma == 'contra'
                  ? '0 = sem limite. O Contra corta em 1500; a IA mira até 1300.'
                  : '0 = sem limite. É a última ordem que a IA recebe.',
              helperMaxLines: 2,
            ),
          ),
        ),
        const SizedBox(height: 12),
        Align(
          alignment: Alignment.centerRight,
          child: FilledButton(
            onPressed: () async {
              await saveSettings(context, ref, {
                'ai_enabled': _enabled,
                'ai_model': _model.text.trim().isEmpty
                    ? 'claude-sonnet-5-5'
                    : _model.text.trim(),
                'platform_settings': _overridesComEstaAba(),
              });
              ref.invalidate(aiUsageProvider);
            },
            child: const Text('Salvar'),
          ),
        ),
      ],
    );
  }
}
