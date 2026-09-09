import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/providers.dart';
import '../../core/theme.dart';
import '../leads/platform_tabs.dart';
import 'settings_screen.dart';

/// O texto padrão da proposta — o que vem pré-preenchido no diálogo de
/// enfileirar. Era editável só no banco; agora é seu.
///
/// Continua sendo o FALLBACK quando a IA está desligada, e o ponto de partida
/// mesmo quando ela está ligada (você pode enfileirar sem redigir com IA).
class TemplateSettings extends ConsumerStatefulWidget {
  const TemplateSettings({super.key});

  @override
  ConsumerState<TemplateSettings> createState() => _TemplateSettingsState();
}

class _TemplateSettingsState extends ConsumerState<TemplateSettings> {
  String _plataforma = 'workana';
  String? _carregadaPara;

  TextEditingController? _body;
  String _original = '';
  bool _saving = false;
  String? _preview;
  bool _loadingPreview = false;

  @override
  void dispose() {
    _body?.dispose();
    super.dispose();
  }

  bool get _sujo => _body != null && _body!.text != _original;

  Future<void> _save() async {
    setState(() => _saving = true);
    try {
      await ref
          .read(apiProvider)
          .updateTemplate(body: _body!.text, platform: _plataforma);
      _original = _body!.text;
      ref.invalidate(templateProvider(_plataforma));
      ref.invalidate(leadsProvider); // a mensagem padrão dos leads muda junto
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(const SnackBar(content: Text('Texto padrão salvo.')));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text('Erro ao salvar: $e')));
      }
    }
    if (mounted) setState(() => _saving = false);
  }

  Future<void> _verPreview() async {
    setState(() => _loadingPreview = true);
    try {
      // O preview renderiza o que está SALVO — avisa se há mudança pendente.
      final texto = await ref
          .read(apiProvider)
          .templatePreview(platform: _plataforma);
      if (mounted) setState(() => _preview = texto);
    } catch (e) {
      if (mounted) setState(() => _preview = 'Não foi possível gerar: $e');
    }
    if (mounted) setState(() => _loadingPreview = false);
  }

  @override
  Widget build(BuildContext context) {
    final tpl = ref.watch(templateProvider(_plataforma));

    return SettingsCard(
      title: 'Texto padrão da proposta',
      subtitle:
          'O que vem pré-preenchido no diálogo de enfileirar. É o texto usado '
          'quando a IA está desligada — e o ponto de partida quando ela está '
          'ligada. Você sempre pode editar antes de enviar.',
      children: [
        // Um texto POR PLATAFORMA: a Upwork escreve em inglês e a Workana em
        // português. O template dela já existia no banco desde a migração dos
        // textos em inglês, e nenhuma tela o alcançava.
        SettingsPlatformTabs(
          atual: _plataforma,
          onChanged: (p) => setState(() {
            _plataforma = p;
            // Trocar de aba descarta o campo: ele guarda o texto da OUTRA
            // plataforma, e reaproveitá-lo salvaria o português no template em
            // inglês no primeiro clique em Salvar.
            _carregadaPara = null;
            _body?.dispose();
            _body = null;
            _original = '';
            _preview = null;
          }),
        ),
        const SizedBox(height: 10),
        tpl.when(
          loading: () => const Padding(
            padding: EdgeInsets.all(8),
            child: SizedBox(
              width: 16,
              height: 16,
              child: CircularProgressIndicator(strokeWidth: 2),
            ),
          ),
          error: (e, _) => Text(
            'Erro ao carregar: $e',
            style: const TextStyle(fontSize: 12, color: AppColors.danger),
          ),
          data: (t) {
            // Só ao trocar de plataforma: não sobrescreve o que você digita.
            if (_carregadaPara != _plataforma) {
              _carregadaPara = _plataforma;
              _body = TextEditingController(text: t.body);
              _original = t.body;
            }

            return Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                _Placeholders(placeholders: t.placeholders),
                const SizedBox(height: 12),
                TextField(
                  controller: _body,
                  maxLines: 16,
                  minLines: 10,
                  onChanged: (_) => setState(() {}),
                  style: const TextStyle(fontSize: 13, height: 1.45),
                  decoration: const InputDecoration(
                    hintText: 'Escreva o texto padrão da sua proposta...',
                  ),
                ),
                const SizedBox(height: 10),
                Row(
                  children: [
                    TextButton.icon(
                      onPressed: _loadingPreview ? null : _verPreview,
                      icon: _loadingPreview
                          ? const SizedBox(
                              width: 13,
                              height: 13,
                              child: CircularProgressIndicator(strokeWidth: 2),
                            )
                          : const Icon(Icons.visibility_outlined, size: 16),
                      label: const Text(
                        'Ver como o cliente recebe',
                        style: TextStyle(fontSize: 12),
                      ),
                    ),
                    const Spacer(),
                    if (_sujo)
                      TextButton(
                        onPressed: _saving
                            ? null
                            : () => setState(() => _body!.text = _original),
                        child: const Text(
                          'Descartar',
                          style: TextStyle(fontSize: 12),
                        ),
                      ),
                    const SizedBox(width: 8),
                    FilledButton(
                      onPressed: (!_sujo || _saving) ? null : _save,
                      child: Text(_saving ? 'Salvando...' : 'Salvar'),
                    ),
                  ],
                ),
                if (_preview != null) ...[
                  const SizedBox(height: 10),
                  Container(
                    width: double.infinity,
                    padding: const EdgeInsets.all(12),
                    decoration: BoxDecoration(
                      color: AppColors.secondaryContainer,
                      borderRadius: BorderRadius.circular(8),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            const Text(
                              'Prévia (num lead real)',
                              style: TextStyle(
                                fontSize: 11.5,
                                fontWeight: FontWeight.w700,
                                color: AppColors.textMuted,
                              ),
                            ),
                            const Spacer(),
                            IconButton(
                              icon: const Icon(Icons.close, size: 14),
                              visualDensity: VisualDensity.compact,
                              onPressed: () => setState(() => _preview = null),
                            ),
                          ],
                        ),
                        if (_sujo)
                          const Padding(
                            padding: EdgeInsets.only(bottom: 6),
                            child: Text(
                              'Mostrando o texto SALVO — salve para ver suas mudanças.',
                              style: TextStyle(
                                fontSize: 11,
                                color: AppColors.warning,
                              ),
                            ),
                          ),
                        SelectableText(
                          _preview!,
                          style: const TextStyle(fontSize: 12.5, height: 1.45),
                        ),
                      ],
                    ),
                  ),
                ],
              ],
            );
          },
        ),
      ],
    );
  }
}

/// Os marcadores disponíveis, explicados — vêm do backend para não divergirem.
class _Placeholders extends StatelessWidget {
  final Map<String, String> placeholders;
  const _Placeholders({required this.placeholders});

  @override
  Widget build(BuildContext context) {
    if (placeholders.isEmpty) return const SizedBox.shrink();
    return Container(
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: AppColors.secondaryContainer.withValues(alpha: 0.5),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text(
            'Marcadores (trocados automaticamente no envio)',
            style: TextStyle(
              fontSize: 11.5,
              fontWeight: FontWeight.w700,
              color: AppColors.textMuted,
            ),
          ),
          const SizedBox(height: 6),
          for (final e in placeholders.entries)
            Padding(
              padding: const EdgeInsets.only(bottom: 3),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 6,
                      vertical: 1,
                    ),
                    decoration: BoxDecoration(
                      color: AppColors.primary.withValues(alpha: 0.1),
                      borderRadius: BorderRadius.circular(4),
                    ),
                    child: Text(
                      e.key,
                      style: const TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.primary,
                        fontFamily: 'monospace',
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      e.value,
                      style: const TextStyle(
                        fontSize: 11.5,
                        color: AppColors.textMuted,
                      ),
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
