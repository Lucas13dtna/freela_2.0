/// Busca automática: o app varre a listagem sozinho e avisa o que vale a pena.
///
/// É o interruptor de `polling_enabled`, que existia nos Ajustes do backend
/// desde o começo e não tinha onde ser ligado — o poller nasceu sem tela, e um
/// recurso que não se liga não está entregue.
///
/// Três coisas que o card precisa deixar claras, porque não são óbvias:
///
///   * o intervalo é **sorteado** em torno do configurado, pelo mesmo motivo da
///     fila de envio — um poll a cada 15,00 minutos cravados é um relógio;
///   * a busca automática **não envia nada, e não enfileira nada**. Ela acha e
///     avisa; quem decide o que vira proposta é você. Já houve aqui um preparo
///     automático que enfileirava sozinho — saiu em 08/09/2026, e o que ficou é
///     a metade de valor comprovado: saber do projeto cedo;
///   * o interruptor é **de uma plataforma**, não do app. Sem as abas, este
///     card gravava `polling_enabled` no global — e o global valia para todas:
///     ligar a busca da Workana subia um poller na Upwork junto, com uma janela
///     do Chrome que ninguém tinha pedido.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/notifications.dart';
import '../../core/providers.dart';
import '../../core/theme.dart';
import '../leads/platform_tabs.dart';
import 'settings_screen.dart';

class PollingSettings extends ConsumerStatefulWidget {
  final Map<String, dynamic> values;
  const PollingSettings({super.key, required this.values});

  @override
  ConsumerState<PollingSettings> createState() => _PollingSettingsState();
}

class _PollingSettingsState extends ConsumerState<PollingSettings> {
  String _plataforma = 'workana';
  String? _carregadaPara;

  final _intervalo = TextEditingController();
  final _minScore = TextEditingController();
  final _paginas = TextEditingController();
  final _ttl = TextEditingController();
  late bool _ligado;
  late bool _comJanela;
  late int _inicio;
  late int _fim;

  /// Espelha `get_platform_setting`: override se houver, global se não.
  ///
  /// `polling_enabled` é a exceção, e é a razão destas abas existirem. Ele
  /// está em `PLATFORM_EXCLUSIVE` no backend: não tem global, e ausência de
  /// override significa desligado. Enquanto este card gravava no global,
  /// "Buscar sozinho" ligava a busca em TODAS as plataformas de uma vez —
  /// ligar a da Workana abria o navegador na Upwork junto.
  Map<String, dynamic> _vigentes(Map<String, dynamic> s) {
    final over =
        (s['platform_settings'] as Map?)?.cast<String, dynamic>() ?? const {};
    final dela = (over[_plataforma] as Map?)?.cast<String, dynamic>() ?? const {};
    return {...s, 'polling_enabled': false, ...dela};
  }

  void _load(Map<String, dynamic> settings) {
    if (_carregadaPara == _plataforma) return;
    _carregadaPara = _plataforma;

    final v = _vigentes(settings);
    _ligado = (v['polling_enabled'] as bool?) ?? false;
    _intervalo.text = '${(v['polling_interval_minutes'] as num?)?.toInt() ?? 15}';
    _minScore.text = '${(v['notify_min_score'] as num?)?.toInt() ?? 75}';
    _paginas.text = '${(v['poll_pages'] as num?)?.toInt() ?? 1}';
    _ttl.text = '${(v['lead_ttl_hours'] as num?)?.toInt() ?? 6}';
    _inicio = (v['poll_hour_start'] as num?)?.toInt() ?? 8;
    _fim = (v['poll_hour_end'] as num?)?.toInt() ?? 20;
    _comJanela = v['poll_hour_start'] != null && v['poll_hour_end'] != null;
  }

  Future<void> _save() async {
    final valores = <String, dynamic>{
      'polling_enabled': _ligado,
      'polling_interval_minutes': int.tryParse(_intervalo.text) ?? 15,
      'notify_min_score': int.tryParse(_minScore.text) ?? 75,
      'poll_pages': int.tryParse(_paginas.text) ?? 1,
      'lead_ttl_hours': int.tryParse(_ttl.text) ?? 6,
      // `null` nos dois desliga a janela — é assim que o backend lê
      // "roda o dia todo".
      'poll_hour_start': _comJanela ? _inicio : null,
      'poll_hour_end': _comJanela ? _fim : null,
    };

    // Mescla no dicionário INTEIRO: o backend valida `platform_settings` como
    // um todo, e mandar só a fatia desta plataforma apagaria as outras.
    final over = <String, dynamic>{
      ...((widget.values['platform_settings'] as Map?)
              ?.cast<String, dynamic>() ??
          const {}),
    };
    over[_plataforma] = {
      ...((over[_plataforma] as Map?)?.cast<String, dynamic>() ?? const {}),
      ...valores,
    };
    await saveSettings(context, ref, {'platform_settings': over});
  }

  @override
  void dispose() {
    _intervalo.dispose();
    _minScore.dispose();
    _paginas.dispose();
    _ttl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    _load(widget.values);
    final status = ref.watch(statusProvider).value;
    final rodando = status?.pollingRunning[_plataforma] ?? false;
    final info = platformInfo(_plataforma);

    return SettingsCard(
      title: 'Busca automática',
      children: [
        SettingsPlatformTabs(
          atual: _plataforma,
          onChanged: (p) => setState(() {
            _plataforma = p;
            _carregadaPara = null;
          }),
        ),
        const SizedBox(height: 6),
        const Text(
          'O app varre a listagem de tempos em tempos e avisa quando aparece '
          'projeto bom. Ele não enfileira nem envia nada — só acha e avisa.',
          style: TextStyle(fontSize: 12, color: AppColors.textMuted),
        ),
        const SizedBox(height: 4),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: Text(
            'Buscar sozinho na ${info.label}',
            style: const TextStyle(fontSize: 14),
          ),
          subtitle: Text(
            _ligado
                ? (rodando
                      ? 'Ligado e rodando.'
                      : 'Ligado. Começa no próximo salvamento ou reinício.')
                : 'Desligado: só busca quando você clica em "Buscar".',
            style: TextStyle(
              fontSize: 12,
              color: _ligado && rodando
                  ? AppColors.success
                  : AppColors.textMuted,
            ),
          ),
          value: _ligado,
          onChanged: (v) => setState(() => _ligado = v),
        ),
        const SizedBox(height: 8),
        Row(
          children: [
            Expanded(
              child: _NumFieldLocal(
                label: 'Intervalo (min)',
                controller: _intervalo,
                help: 'SORTEADO entre 70% e 130% disto.',
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: _NumFieldLocal(
                label: 'Avisar acima de',
                controller: _minScore,
                help: 'Score mínimo para notificar.',
              ),
            ),
          ],
        ),
        const SizedBox(height: 12),
        Row(
          children: [
            Expanded(
              child: _NumFieldLocal(
                label: 'Páginas por ciclo',
                controller: _paginas,
                help: 'Poll é frescor, não cobertura. 1 basta.',
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: _NumFieldLocal(
                label: 'Manter leads por (h)',
                controller: _ttl,
                help: 'Some da lista se não reaparecer neste prazo.',
              ),
            ),
          ],
        ),
        const SizedBox(height: 4),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: const Text('Pausa noturna', style: TextStyle(fontSize: 14)),
          subtitle: const Text(
            'Buscar de madrugada, todo dia, sem intervalo, é um dos padrões '
            'que as plataformas usam para separar conta de robô.',
            style: TextStyle(fontSize: 12, color: AppColors.textMuted),
          ),
          value: _comJanela,
          onChanged: (v) => setState(() => _comJanela = v),
        ),
        if (_comJanela)
          Padding(
            padding: const EdgeInsets.only(top: 4, bottom: 4),
            child: Row(
              children: [
                const Text('Das', style: TextStyle(fontSize: 13)),
                const SizedBox(width: 8),
                _HoraDropdown(
                  valor: _inicio,
                  onChanged: (h) => setState(() => _inicio = h),
                ),
                const SizedBox(width: 12),
                const Text('às', style: TextStyle(fontSize: 13)),
                const SizedBox(width: 8),
                _HoraDropdown(
                  valor: _fim,
                  onChanged: (h) => setState(() => _fim = h),
                ),
              ],
            ),
          ),
        const SizedBox(height: 8),
        Row(
          children: [
            // Sem isto, so da para saber se a notificacao funciona quando
            // aparecer um lead de verdade — que pode levar horas, e que e
            // exatamente o momento em que voce nao quer descobrir que nao
            // funciona.
            OutlinedButton.icon(
              icon: const Icon(Icons.notifications_active_outlined, size: 16),
              label: const Text('Testar notificação'),
              onPressed: () => notifyHotLeads(
                platform: _plataforma,
                count: 3,
                bestTitle: 'Se você está vendo isto, as notificações funcionam.',
                bestScore: 99,
              ),
            ),
            const Spacer(),
            FilledButton(
              onPressed: _save,
              child: Text('Salvar (${info.label})'),
            ),
          ],
        ),
      ],
    );
  }
}

class _HoraDropdown extends StatelessWidget {
  const _HoraDropdown({required this.valor, required this.onChanged});

  final int valor;
  final ValueChanged<int> onChanged;

  @override
  Widget build(BuildContext context) => DropdownButton<int>(
    value: valor,
    isDense: true,
    items: [
      for (var h = 0; h < 24; h++)
        DropdownMenuItem(
          value: h,
          child: Text(
            '${h.toString().padLeft(2, '0')}h',
            style: const TextStyle(fontSize: 13),
          ),
        ),
    ],
    onChanged: (h) => h == null ? null : onChanged(h),
  );
}

/// Cópia local do campo numérico dos Ajustes — o original é privado do arquivo.
class _NumFieldLocal extends StatelessWidget {
  const _NumFieldLocal({
    required this.label,
    required this.controller,
    required this.help,
  });

  final String label;
  final String help;
  final TextEditingController controller;

  @override
  Widget build(BuildContext context) => TextField(
    controller: controller,
    keyboardType: TextInputType.number,
    decoration: InputDecoration(
      labelText: label,
      helperText: help,
      helperMaxLines: 2,
      isDense: true,
    ),
  );
}
