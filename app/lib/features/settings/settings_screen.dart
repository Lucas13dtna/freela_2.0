import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/providers.dart';
import '../../core/theme.dart';
import '../leads/platform_tabs.dart';
import 'ai_settings.dart';
import 'bid_rules_editor.dart';
import 'portfolios_settings.dart';
import 'template_settings.dart';
import 'polling_settings.dart';
import 'telegram_settings.dart';

/// Ajustes. Tira do banco (onde só o dev mexia) e põe na sua mão: preços por
/// tipo de serviço, ritmo da fila, template, IA, portfólios e anexos.
///
/// A "meta de receita" citada aqui antes não existe mais — ela calibrava a
/// seletividade do scoring e foi embora com o financeiro, para a MoveSet
/// Metrics.
class SettingsScreen extends ConsumerWidget {
  const SettingsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final settings = ref.watch(settingsProvider);

    return settings.when(
      loading: () => const Center(child: CircularProgressIndicator()),
      error: (e, _) => Center(child: Text('Erro ao carregar ajustes: $e')),
      data: (values) => ListView(
        padding: const EdgeInsets.only(right: 12, bottom: 40),
        children: [
          _Metrics(values: values),
          const SizedBox(height: 16),
          const BidRulesEditor(),
          const SizedBox(height: 16),
          const TemplateSettings(),
          const SizedBox(height: 16),
          // Antes da fila de propósito: buscar vem antes de enviar, e é a
          // ordem em que o Lucas pensa sobre as duas coisas.
          PollingSettings(values: values),
          const SizedBox(height: 16),
          TelegramSettings(values: values),
          const SizedBox(height: 16),
          _FilaEnvio(values: values),
          const SizedBox(height: 16),
          _Navegador(values: values),
          const SizedBox(height: 16),
          _PerdaAutomatica(values: values),
          const SizedBox(height: 16),
          AiSettings(values: values),
          const SizedBox(height: 16),
          const PortfoliosSettings(),
          const SizedBox(height: 16),
          const AttachmentsSettings(),
        ],
      ),
    );
  }
}

/// Card base de uma seção de ajustes.
class SettingsCard extends StatelessWidget {
  final String title;
  final String? subtitle;
  final List<Widget> children;
  const SettingsCard({
    super.key,
    required this.title,
    this.subtitle,
    required this.children,
  });

  @override
  Widget build(BuildContext context) => AppCard(
    margin: const EdgeInsets.only(bottom: 4),
    padding: const EdgeInsets.all(20),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          title,
          style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
        ),
        if (subtitle != null) ...[
          const SizedBox(height: 4),
          Text(
            subtitle!,
            style: const TextStyle(
              fontSize: 12.5,
              color: AppColors.textMuted,
              height: 1.4,
            ),
          ),
        ],
        const SizedBox(height: 16),
        ...children,
      ],
    ),
  );
}

/// Salva um conjunto de settings e mostra confirmação.
Future<void> saveSettings(
  BuildContext context,
  WidgetRef ref,
  Map<String, dynamic> values,
) async {
  try {
    await ref.read(apiProvider).patchSettings(values);
    ref.invalidate(settingsProvider);
    ref.invalidate(statusProvider);
    ref.invalidate(leadsProvider); // repontua se mudou peso/meta
    if (context.mounted) {
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(const SnackBar(content: Text('Ajustes salvos.')));
    }
  } catch (e) {
    if (context.mounted) {
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text('Erro ao salvar: $e')));
    }
  }
}

// ---------------------------------------------------------------------------

/// A ponte com a MoveSet Metrics.
///
/// Aqui morava a meta de receita mensal, que calibrava a seletividade do
/// scoring. Saiu junto com o financeiro: a meta agora é assunto da Metrics, e
/// o score pontua pelo que este app enxerga sozinho.
///
/// A integração é OPCIONAL. Sem ela o app funciona igual — os contratos
/// fechados só ficam esperando na fila em vez de serem entregues.
class _Metrics extends ConsumerStatefulWidget {
  final Map<String, dynamic> values;
  const _Metrics({required this.values});
  @override
  ConsumerState<_Metrics> createState() => _MetricsState();
}

class _MetricsState extends ConsumerState<_Metrics> {
  late final TextEditingController _url;
  late final TextEditingController _chave;

  @override
  void initState() {
    super.initState();
    _url = TextEditingController(
      text:
          widget.values['metrics_base_url'] as String? ??
          'http://127.0.0.1:8766',
    );
    // A chave volta em branco de propósito (é segredo). Reenviamos a sentinela
    // para dizer "mantenha a que está lá" quando o campo não é tocado.
    _chave = TextEditingController();
  }

  @override
  void dispose() {
    _url.dispose();
    _chave.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final outbox = ref.watch(outboxProvider);

    return SettingsCard(
      title: 'MoveSet Metrics',
      subtitle:
          'Para onde vão os contratos fechados. O acompanhamento — produção, '
          'entrega, parcelas, financeiro — vive lá, não aqui.',
      children: [
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            SizedBox(
              width: 260,
              child: TextField(
                controller: _url,
                decoration: const InputDecoration(
                  labelText: 'Endereço',
                  helperText: 'porta 8766',
                ),
              ),
            ),
            const SizedBox(width: 12),
            SizedBox(
              width: 260,
              child: TextField(
                controller: _chave,
                obscureText: true,
                decoration: const InputDecoration(
                  labelText: 'Chave de API',
                  helperText: 'Metrics → Ajustes → Integração',
                ),
              ),
            ),
            const SizedBox(width: 12),
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: FilledButton(
                onPressed: () => saveSettings(context, ref, {
                  'metrics_base_url': _url.text.trim(),
                  // Campo vazio = não mexer no segredo já guardado.
                  if (_chave.text.trim().isNotEmpty)
                    'metrics_api_key': _chave.text.trim(),
                }),
                child: const Text('Salvar'),
              ),
            ),
          ],
        ),
        const SizedBox(height: 16),
        outbox.when(
          loading: () => const SizedBox.shrink(),
          error: (e, _) => Text(
            '$e',
            style: const TextStyle(fontSize: 12, color: AppColors.danger),
          ),
          data: (o) => Row(
            children: [
              Icon(
                !o.configured
                    ? Icons.link_off
                    : (o.pending > 0
                          ? Icons.cloud_upload_outlined
                          : Icons.cloud_done_outlined),
                size: 17,
                color: o.pending > 0 ? AppColors.primary : AppColors.textMuted,
              ),
              const SizedBox(width: 9),
              Expanded(
                child: Text(
                  !o.configured
                      ? 'Não configurada. Os contratos que você fechar ficam na fila até você preencher isto.'
                      : o.pending == 0
                      ? 'Tudo entregue.'
                      : '${o.pending} contrato${o.pending == 1 ? '' : 's'} aguardando entrega.',
                  style: const TextStyle(
                    fontSize: 12.5,
                    color: AppColors.textMuted,
                  ),
                ),
              ),
              if (o.pending > 0)
                TextButton.icon(
                  icon: const Icon(Icons.sync, size: 16),
                  label: const Text('Tentar entregar agora'),
                  onPressed: () async {
                    await ref.read(apiProvider).flushOutbox();
                    ref.invalidate(outboxProvider);
                    ref.invalidate(statusProvider);
                  },
                ),
            ],
          ),
        ),
        if (outbox.value?.lastError != null) ...[
          const SizedBox(height: 8),
          SelectableText(
            'Último erro: ${outbox.value!.lastError}',
            style: const TextStyle(fontSize: 11.5, color: AppColors.danger),
          ),
        ],
      ],
    );
  }
}

// ---------------------------------------------------------------------------

/// A janela do Chrome. Fica fora de "Fila e envio" porque o navegador é um só
/// para o app inteiro, e fora do botão Salvar porque é ferramenta de depuração:
/// vale no instante do toque, inclusive com uma busca ou um envio em andamento.
class _Navegador extends ConsumerWidget {
  final Map<String, dynamic> values;
  const _Navegador({required this.values});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return SettingsCard(
      title: 'Navegador',
      children: [
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: const Text(
            'Esconder a janela do Chrome',
            style: TextStyle(fontSize: 14),
          ),
          subtitle: const Text(
            'Ligado, o Chrome trabalha invisível, fora da tela e da barra de '
            'tarefas. Desligue para ver a automação acontecendo. Vale na hora, '
            'mesmo no meio de uma busca ou de um envio.',
            style: TextStyle(fontSize: 12, color: AppColors.textMuted),
          ),
          value: (values['browser_offscreen'] as bool?) ?? false,
          onChanged: (v) => saveSettings(context, ref, {'browser_offscreen': v}),
        ),
      ],
    );
  }
}

class _FilaEnvio extends ConsumerStatefulWidget {
  final Map<String, dynamic> values;
  const _FilaEnvio({required this.values});
  @override
  ConsumerState<_FilaEnvio> createState() => _FilaEnvioState();
}

class _FilaEnvioState extends ConsumerState<_FilaEnvio> {
  String _plataforma = 'workana';
  String? _carregadaPara;

  final _intervalMin = TextEditingController();
  final _intervalMax = TextEditingController();
  final _maxDay = TextEditingController();
  final _connects = TextEditingController();
  final _pages = TextEditingController();

  /// Espelha `get_platform_setting`: override se houver, global se não.
  Map<String, dynamic> _vigentes(Map<String, dynamic> s) {
    final over =
        (s['platform_settings'] as Map?)?.cast<String, dynamic>() ?? const {};
    final dela = (over[_plataforma] as Map?)?.cast<String, dynamic>() ?? const {};
    return {...s, ...dela};
  }

  void _load() {
    if (_carregadaPara == _plataforma) return;
    _carregadaPara = _plataforma;

    final v = _vigentes(widget.values);
    _intervalMin.text = '${(v['queue_interval_min_seconds'] as num?)?.toInt() ?? 180}';
    _intervalMax.text = '${(v['queue_interval_max_seconds'] as num?)?.toInt() ?? 480}';
    _maxDay.text = '${(v['queue_max_per_day'] as num?)?.toInt() ?? 15}';
    _connects.text = '${(v['connects_budget_per_day'] as num?)?.toInt() ?? 0}';
    _pages.text = '${(v['search_pages'] as num?)?.toInt() ?? 3}';
  }

  @override
  void dispose() {
    _intervalMin.dispose();
    _intervalMax.dispose();
    _maxDay.dispose();
    _connects.dispose();
    _pages.dispose();
    super.dispose();
  }

  Future<void> _salvar() async {
    // Estes são POR PLATAFORMA. O ritmo da Upwork não é o da Workana: lá a
    // proposta custa 9 connects, aqui a conexão é barata.
    final daPlataforma = <String, dynamic>{
      'queue_interval_min_seconds': int.tryParse(_intervalMin.text) ?? 180,
      'queue_interval_max_seconds': int.tryParse(_intervalMax.text) ?? 480,
      'queue_max_per_day': int.tryParse(_maxDay.text) ?? 15,
      'connects_budget_per_day': int.tryParse(_connects.text) ?? 0,
      'search_pages': int.tryParse(_pages.text) ?? 3,
    };
    final over = <String, dynamic>{
      ...((widget.values['platform_settings'] as Map?)
              ?.cast<String, dynamic>() ??
          const {}),
    };
    over[_plataforma] = {
      ...((over[_plataforma] as Map?)?.cast<String, dynamic>() ?? const {}),
      ...daPlataforma,
    };

    await saveSettings(context, ref, {'platform_settings': over});
  }

  @override
  Widget build(BuildContext context) {
    _load();
    final info = platformInfo(_plataforma);

    return SettingsCard(
      title: 'Fila e envio',
      children: [
        SettingsPlatformTabs(
          atual: _plataforma,
          onChanged: (p) => setState(() {
            _plataforma = p;
            _carregadaPara = null;
          }),
        ),
        const SizedBox(height: 8),
        const Text(
          'O intervalo entre envios é SORTEADO dentro desta faixa. Um envio a '
          'cada X segundos cravados é assinatura de robô — e foi o que a '
          'Workana passou a reconhecer.',
          style: TextStyle(fontSize: 12, color: AppColors.textMuted),
        ),
        const SizedBox(height: 12),
        Row(
          children: [
            Expanded(
              child: _NumField(
                label: 'Intervalo mínimo (s)',
                controller: _intervalMin,
                help: 'Piso do sorteio.',
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: _NumField(
                label: 'Intervalo máximo (s)',
                controller: _intervalMax,
                help: 'Teto do sorteio.',
              ),
            ),
          ],
        ),
        const SizedBox(height: 12),
        Row(
          children: [
            Expanded(
              child: _NumField(
                label: 'Teto diário de envios',
                controller: _maxDay,
                help: '0 = sem limite. Volume é sinal por si só.',
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: _NumField(
                label: 'Orçamento de connects/dia',
                controller: _connects,
                help: _plataforma == 'upwork'
                    ? 'O freio de CAIXA. Uma proposta custa de 2 a 16.'
                    : '0 — a ${info.label} não cobra por proposta.',
              ),
            ),
          ],
        ),
        // Por que DOIS tetos, e não um: o custo varia por vaga, então um limite
        // de propostas não limita o saldo. "3 por dia" pode ser 6 ou 48
        // connects.
        if (_plataforma == 'upwork')
          const Padding(
            padding: EdgeInsets.only(top: 6),
            child: Text(
              'Os dois valem ao mesmo tempo, e medem coisas diferentes: o '
              'primeiro freia volume, o segundo freia gasto. O que vier '
              'primeiro para a fila da Upwork por hoje.',
              style: TextStyle(fontSize: 11.5, color: AppColors.textMuted),
            ),
          ),
        const SizedBox(height: 12),
        _NumField(
          label: 'Páginas por busca',
          controller: _pages,
          help: 'Varridas em paralelo, uma aba por página. 3 ≈ 60 projetos.',
        ),
        const SizedBox(height: 8),
        Align(
          alignment: Alignment.centerRight,
          child: FilledButton(
            onPressed: _salvar,
            child: Text('Salvar (${info.label})'),
          ),
        ),
      ],
    );
  }
}

class _NumField extends StatelessWidget {
  final String label;
  final String help;
  final TextEditingController controller;
  const _NumField({
    required this.label,
    required this.controller,
    required this.help,
  });

  @override
  Widget build(BuildContext context) => Row(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      SizedBox(
        width: 120,
        child: TextField(
          controller: controller,
          keyboardType: TextInputType.number,
          inputFormatters: [FilteringTextInputFormatter.digitsOnly],
        ),
      ),
      const SizedBox(width: 14),
      Expanded(
        child: Padding(
          padding: const EdgeInsets.only(top: 14),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                label,
                style: const TextStyle(
                  fontSize: 13.5,
                  fontWeight: FontWeight.w600,
                ),
              ),
              Text(
                help,
                style: const TextStyle(
                  fontSize: 11.5,
                  color: AppColors.textMuted,
                ),
              ),
            ],
          ),
        ),
      ),
    ],
  );
}


/// Perda automática — quando o app assume que uma proposta morreu.
///
/// O desfecho era 100% manual, e ninguém volta para marcar "Perdi" numa
/// proposta de dois meses atrás. Elas ficavam sem desfecho para sempre, e como
/// a taxa de vitória divide pelas DECIDIDAS, o denominador nunca crescia — a
/// taxa era otimista por omissão, não por mérito.
class _PerdaAutomatica extends ConsumerStatefulWidget {
  final Map<String, dynamic> values;
  const _PerdaAutomatica({required this.values});

  @override
  ConsumerState<_PerdaAutomatica> createState() => _PerdaAutomaticaState();
}

class _PerdaAutomaticaState extends ConsumerState<_PerdaAutomatica> {
  late final TextEditingController _dias = TextEditingController(
    text: '${widget.values['auto_lost_after_days'] ?? 21}',
  );
  late final TextEditingController _diasRespondida = TextEditingController(
    text: '${widget.values['auto_lost_after_days_replied'] ?? 45}',
  );
  late bool _ligado = widget.values['auto_lost_enabled'] as bool? ?? true;

  @override
  void dispose() {
    _dias.dispose();
    _diasRespondida.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return SettingsCard(
      title: 'Perda automática',
      subtitle:
          'Propostas que passam do prazo sem notícia viram perdidas sozinhas. '
          'Continuam no Histórico, marcadas como "por tempo", e você reverte '
          'com "Na verdade, ganhei" se alguma fechar.',
      children: [
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: const Text(
            'Assumir a derrota depois do prazo',
            style: TextStyle(fontSize: 14),
          ),
          subtitle: const Text(
            'Desligado, a taxa de vitória volta a contar só o que você marcou '
            'à mão — e sobe artificialmente conforme as esquecidas se acumulam.',
            style: TextStyle(fontSize: 12, color: AppColors.textMuted),
          ),
          value: _ligado,
          onChanged: (v) => setState(() => _ligado = v),
        ),
        const SizedBox(height: 12),
        _NumField(
          label: 'Dias sem resposta',
          controller: _dias,
          help: 'Conta a partir do envio. Silêncio total é morte anunciada.',
        ),
        const SizedBox(height: 12),
        _NumField(
          label: 'Dias após a última resposta',
          controller: _diasRespondida,
          help:
              'Conta a partir da RESPOSTA, não do envio: uma negociação que '
              'respondeu ontem não pode morrer pela data em que saiu.',
        ),
        const SizedBox(height: 8),
        Align(
          alignment: Alignment.centerRight,
          child: FilledButton(
            onPressed: () => saveSettings(context, ref, {
              'auto_lost_enabled': _ligado,
              'auto_lost_after_days': int.tryParse(_dias.text) ?? 21,
              'auto_lost_after_days_replied':
                  int.tryParse(_diasRespondida.text) ?? 45,
            }),
            child: const Text('Salvar'),
          ),
        ),
      ],
    );
  }
}
