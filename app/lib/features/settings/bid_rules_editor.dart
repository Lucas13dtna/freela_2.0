import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/money.dart';
import '../../core/providers.dart';
import '../../core/theme.dart';
import '../leads/platform_tabs.dart';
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
  'institucional': (
    'Institucional',
    'Apresentação de empresa, VSL, treinamento.',
  ),
  'edicao': ('Edição', 'Reels, cortes, legendas. Trabalho de volume.'),
  'indefinido': ('Indefinido', 'Quando o app não conseguiu classificar.'),
  'pessoal': ('Pessoal', 'Casamento, anime, TCC. Fundo do ranking.'),
};

/// Preços por tipo de serviço, POR PLATAFORMA.
///
/// As abas não são conveniência: a tabela do app está em REAIS, e sem elas a
/// Upwork herdava esses números e os exibia como dólar. Medido em 08/09/2026 —
/// um projeto anunciado a US$ 100 recebia sugestão de "US$ 1.500", que era o
/// R$ 1.500 do explicativo com o símbolo trocado. Não é um valor aproximado; é
/// cinco vezes o certo.
///
/// Como os valores são guardados, e por quê:
///
///   * **Workana** escreve nas chaves GLOBAIS. O global nunca foi "o valor da
///     Workana" — é o DEFAULT, e a Workana simplesmente não tem override. Foi
///     assim que introduzir os ajustes por plataforma não precisou tocar em
///     nenhuma linha do banco.
///   * **as demais** escrevem em `platform_settings[plataforma]`.
///
/// A tabela da Upwork nasce VAZIA de propósito. Um número inventado seria
/// plausível e errado, e plausível-e-errado é pior que ausente: com a tabela
/// vazia o backend manda para revisão dizendo o que configurar, em vez de
/// sugerir um valor que ninguém conferiu.
///
/// Este editor já foi uma lista de REGRAS, cada uma com o próprio conjunto de
/// termos, em que a primeira que casasse vencia. Isso deu duas classificações
/// independentes do mesmo texto — uma para o ranking, outra para o preço — e
/// elas divergiam em silêncio. Agora a classificação é uma só, e aqui se edita
/// apenas o VALOR de cada tipo; os termos vivem em `taxonomy_terms`.
class BidRulesEditor extends ConsumerStatefulWidget {
  const BidRulesEditor({super.key});

  @override
  ConsumerState<BidRulesEditor> createState() => _BidRulesEditorState();
}

class _BidRulesEditorState extends ConsumerState<BidRulesEditor> {
  String _plataforma = 'workana';
  String? _carregadaPara;

  final _defaultCtrl = TextEditingController();
  final Map<String, TextEditingController> _fechado = {};
  final Map<String, TextEditingController> _hora = {};

  @override
  void dispose() {
    _defaultCtrl.dispose();
    for (final c in [..._fechado.values, ..._hora.values]) {
      c.dispose();
    }
    super.dispose();
  }

  /// Os ajustes VIGENTES da plataforma escolhida.
  ///
  /// Espelha `get_platform_setting` do backend: override se houver, global se
  /// não. Ler diferente do backend faria a tela mostrar um número e o app usar
  /// outro — que é pior que não ter a tela.
  Map<String, dynamic> _vigentes(Map<String, dynamic> settings) {
    if (_plataforma == 'workana') return settings;
    final overrides =
        (settings['platform_settings'] as Map?)?.cast<String, dynamic>() ??
        const {};
    final daPlataforma =
        (overrides[_plataforma] as Map?)?.cast<String, dynamic>() ?? const {};
    return {...settings, ...daPlataforma};
  }

  void _load(Map<String, dynamic> settings) {
    if (_carregadaPara == _plataforma) return;
    _carregadaPara = _plataforma;

    final v = _vigentes(settings);
    final fechados =
        (v['bid_amounts_by_tier'] as Map?)?.cast<String, dynamic>() ?? const {};
    final horas =
        (v['hourly_rates_by_tier'] as Map?)?.cast<String, dynamic>() ?? const {};

    for (final tier in _kTiers.keys) {
      // Vazio, e não "0": um campo em branco diz "não configurado", e é assim
      // que o backend o lê. Um zero na tela pareceria uma decisão.
      _fechado.putIfAbsent(tier, TextEditingController.new).text =
          (fechados[tier] as num?)?.toStringAsFixed(0) ?? '';
      _hora.putIfAbsent(tier, TextEditingController.new).text =
          (horas[tier] as num?)?.toStringAsFixed(0) ?? '';
    }
    _defaultCtrl.text = (v['bid_default_amount'] as num?)?.toStringAsFixed(0) ?? '';
  }

  /// `null` quando o campo está vazio — e a diferença importa: ausente vira
  /// "não sei" no backend (revisão manual), zero viraria um preço de zero.
  double? _num(TextEditingController c) {
    final texto = c.text.trim().replaceAll(',', '.');
    return texto.isEmpty ? null : double.tryParse(texto);
  }

  Map<String, double> _tabela(Map<String, TextEditingController> ctrls) => {
    for (final tier in _kTiers.keys)
      if (_num(ctrls[tier]!) != null) tier: _num(ctrls[tier]!)!,
  };

  Future<void> _save(Map<String, dynamic> settings) async {
    final valores = {
      'bid_amounts_by_tier': _tabela(_fechado),
      'hourly_rates_by_tier': _tabela(_hora),
      'bid_default_amount': _num(_defaultCtrl) ?? 0,
    };

    if (_plataforma == 'workana') {
      await saveSettings(context, ref, valores);
      return;
    }

    // Mescla no dicionário INTEIRO: o backend valida `platform_settings` como um
    // todo, e mandar só a fatia desta plataforma apagaria as outras.
    final overrides = <String, dynamic>{
      ...((settings['platform_settings'] as Map?)?.cast<String, dynamic>() ??
          const {}),
    };
    overrides[_plataforma] = {
      ...((overrides[_plataforma] as Map?)?.cast<String, dynamic>() ?? const {}),
      ...valores,
    };
    await saveSettings(context, ref, {'platform_settings': overrides});
  }

  @override
  Widget build(BuildContext context) {
    final settings = ref.watch(settingsProvider).value;
    if (settings == null) return const SizedBox.shrink();
    _load(settings);

    final moeda = platformInfo(_plataforma).currency;
    final vazia = _tabela(_fechado).isEmpty;

    return SettingsCard(
      title: 'Preços por tipo de serviço',
      subtitle:
          'O valor sugerido ao enfileirar, pelo tipo de projeto detectado. É só '
          'sugestão — você sempre ajusta na hora. Campo em branco significa '
          '"não sei": o app manda para revisão em vez de chutar.',
      children: [
        SettingsPlatformTabs(
          comMoeda: true,
          atual: _plataforma,
          onChanged: (p) => setState(() {
            _plataforma = p;
            _carregadaPara = null;
          }),
        ),
        const SizedBox(height: 6),
        if (vazia)
          Padding(
            padding: const EdgeInsets.only(bottom: 10),
            child: Text(
              'Sem tabela em $moeda. Enquanto estiver assim, toda proposta '
              'da ${platformInfo(_plataforma).label} abre com o valor em branco '
              'para você decidir.',
              style: const TextStyle(fontSize: 12, color: AppColors.warning),
            ),
          ),
        Row(
          children: [
            const SizedBox(width: 210),
            Expanded(
              child: Text(
                'Projeto fechado',
                style: _cabecalho,
                textAlign: TextAlign.center,
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Text(
                'Por hora',
                style: _cabecalho,
                textAlign: TextAlign.center,
              ),
            ),
          ],
        ),
        const SizedBox(height: 8),
        for (final e in _kTiers.entries)
          _linha(tier: e.key, nome: e.value.$1, descricao: e.value.$2, moeda: moeda),
        const Divider(height: 28),
        Row(
          children: [
            SizedBox(
              width: 130,
              child: _campo(_defaultCtrl, moeda, dense: false),
            ),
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
            onPressed: () => _save(settings),
            child: Text('Salvar preços da ${platformInfo(_plataforma).label}'),
          ),
        ),
      ],
    );
  }

  static const _cabecalho = TextStyle(
    fontSize: 11.5,
    fontWeight: FontWeight.w700,
    color: AppColors.textMuted,
  );

  Widget _campo(
    TextEditingController c,
    String moeda, {
    bool dense = true,
  }) => TextField(
    controller: c,
    keyboardType: TextInputType.number,
    inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'[0-9.]'))],
    decoration: InputDecoration(
      prefixText: moneyPrefix(moeda),
      hintText: '—',
      isDense: dense,
    ),
  );

  Widget _linha({
    required String tier,
    required String nome,
    required String descricao,
    required String moeda,
  }) => Padding(
    padding: const EdgeInsets.only(bottom: 12),
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        SizedBox(
          width: 210,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                nome,
                style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
              ),
              Text(
                descricao,
                style: const TextStyle(fontSize: 11, color: AppColors.textMuted),
              ),
            ],
          ),
        ),
        Expanded(child: _campo(_fechado[tier]!, moeda)),
        const SizedBox(width: 12),
        Expanded(child: _campo(_hora[tier]!, moeda)),
      ],
    ),
  );
}
