import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/providers.dart';
import '../../core/theme.dart';
import '../leads/platform_tabs.dart';
import 'settings_screen.dart';
import 'tags_editor.dart';

/// Portfólios por link (as peças do perfil) + as TAGS de cada um.
///
/// As tags são o que a IA usa para casar a peça com o briefing: os rótulos
/// sozinhos ("Vídeos", "SaaS") são genéricos demais para ela decidir bem.
class PortfoliosSettings extends ConsumerStatefulWidget {
  const PortfoliosSettings({super.key});

  @override
  ConsumerState<PortfoliosSettings> createState() => _PortfoliosSettingsState();
}

class _PortfoliosSettingsState extends ConsumerState<PortfoliosSettings> {
  /// Qual plataforma está sincronizando agora. `null` = nenhuma.
  ///
  /// Guardado como NOME e não como booleano: com dois botões, um booleano
  /// travaria os dois e você não saberia qual está rodando.
  String? _sincronizando;

  Future<void> _sync(String plataforma) async {
    setState(() => _sincronizando = plataforma);
    try {
      await ref.read(apiProvider).syncPortfolios(platform: plataforma);
      ref.invalidate(portfoliosProvider);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Falha ao sincronizar da $plataforma: $e')),
        );
      }
    }
    if (mounted) setState(() => _sincronizando = null);
  }

  @override
  Widget build(BuildContext context) {
    final portfolios = ref.watch(portfoliosProvider);

    return SettingsCard(
      title: 'Portfólios',
      subtitle:
          'As peças do seu perfil que você entrega nas propostas. As tags são o '
          'que a IA usa para escolher quais mandar — quantas quiser por item.',
      children: [
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            for (final plat in const ['workana', 'upwork'])
              OutlinedButton.icon(
                onPressed: _sincronizando != null ? null : () => _sync(plat),
                icon: _sincronizando == plat
                    ? const SizedBox(
                        width: 14,
                        height: 14,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.sync, size: 16),
                label: Text(
                  _sincronizando == plat
                      ? 'Sincronizando...'
                      : 'Sincronizar da ${platformInfo(plat).label}',
                ),
              ),
          ],
        ),
        const SizedBox(height: 4),
        const Text(
          'Sincronizar atualiza os títulos e preserva suas tags.',
          style: TextStyle(fontSize: 11.5, color: AppColors.textMuted),
        ),
        const SizedBox(height: 12),
        portfolios.when(
          loading: () => const Padding(
            padding: EdgeInsets.all(8),
            child: SizedBox(
              width: 16,
              height: 16,
              child: CircularProgressIndicator(strokeWidth: 2),
            ),
          ),
          error: (e, _) => Text(
            'Erro: $e',
            style: const TextStyle(fontSize: 12, color: AppColors.danger),
          ),
          data: (items) => Column(
            children: [
              for (final p in items)
                _PortfolioRow(
                  id: p.id,
                  refIndex: p.ref,
                  label: p.label,
                  tags: p.tags,
                  onRename: () => _rename(p.id, p.label),
                  onTags: (tags) async {
                    await ref
                        .read(apiProvider)
                        .updatePortfolio(p.id, tags: tags);
                    ref.invalidate(portfoliosProvider);
                  },
                ),
            ],
          ),
        ),
      ],
    );
  }

  Future<void> _rename(int id, String atual) async {
    final ctrl = TextEditingController(text: atual);
    final novo = await showDialog<String>(
      context: context,
      builder: (_) => AlertDialog(
        title: const Text('Renomear portfólio'),
        content: TextField(controller: ctrl, autofocus: true),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context),
            child: const Text('Cancelar'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, ctrl.text),
            child: const Text('Salvar'),
          ),
        ],
      ),
    );
    if (novo != null && novo.trim().isNotEmpty && novo != atual) {
      await ref.read(apiProvider).updatePortfolio(id, label: novo);
      ref.invalidate(portfoliosProvider);
    }
  }
}

class _PortfolioRow extends StatelessWidget {
  final int id;
  final String refIndex;
  final String label;
  final List<String> tags;
  final VoidCallback onRename;
  final ValueChanged<List<String>> onTags;
  const _PortfolioRow({
    required this.id,
    required this.refIndex,
    required this.label,
    required this.tags,
    required this.onRename,
    required this.onTags,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: AppColors.secondaryContainer.withValues(alpha: 0.45),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Text(
                '#$refIndex',
                style: const TextStyle(
                  fontSize: 12,
                  color: AppColors.textMuted,
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Text(
                  label,
                  style: const TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              if (tags.isEmpty)
                const Padding(
                  padding: EdgeInsets.only(right: 4),
                  child: Text(
                    'sem tags',
                    style: TextStyle(fontSize: 11, color: AppColors.warning),
                  ),
                ),
              IconButton(
                tooltip: 'Renomear',
                icon: const Icon(Icons.edit_outlined, size: 17),
                onPressed: onRename,
                visualDensity: VisualDensity.compact,
              ),
            ],
          ),
          const SizedBox(height: 8),
          TagsEditor(
            key: ValueKey('port-$id'),
            initial: tags,
            onChanged: onTags,
          ),
        ],
      ),
    );
  }
}

// ---------------------------------------------------------------------------

/// Anexos (arquivos) + suas tags.
///
/// O NOME do arquivo não é editável aqui de propósito: é a chave que a
/// automação usa para achar o arquivo na Workana. Para renomear, renomeie lá e
/// sincronize. Hoje o nome é o ÚNICO sinal que a IA tem — as tags mudam isso.
class AttachmentsSettings extends ConsumerStatefulWidget {
  const AttachmentsSettings({super.key});

  @override
  ConsumerState<AttachmentsSettings> createState() =>
      _AttachmentsSettingsState();
}

class _AttachmentsSettingsState extends ConsumerState<AttachmentsSettings> {
  bool _syncing = false;
  String _filter = '';
  bool _soSemTags = false;

  @override
  Widget build(BuildContext context) {
    final anexos = ref.watch(attachmentItemsProvider);

    return SettingsCard(
      title: 'Anexos (arquivos)',
      subtitle:
          'Os arquivos que você entrega junto com os portfólios. O nome não se '
          'edita aqui (é a chave da automação) — renomeie na Workana e '
          'sincronize. As tags ajudam a IA a escolher o arquivo certo.',
      children: [
        Row(
          children: [
            OutlinedButton.icon(
              onPressed: _syncing
                  ? null
                  : () async {
                      setState(() => _syncing = true);
                      try {
                        await ref.read(apiProvider).syncAttachments();
                        ref.invalidate(attachmentItemsProvider);
                        ref.invalidate(attachmentsProvider);
                      } catch (e) {
                        if (context.mounted) {
                          ScaffoldMessenger.of(context).showSnackBar(
                            SnackBar(content: Text('Falha ao sincronizar: $e')),
                          );
                        }
                      }
                      if (mounted) setState(() => _syncing = false);
                    },
              icon: _syncing
                  ? const SizedBox(
                      width: 14,
                      height: 14,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.sync, size: 16),
              label: Text(
                _syncing ? 'Sincronizando...' : 'Sincronizar da Workana',
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: SizedBox(
                height: 38,
                child: TextField(
                  onChanged: (v) => setState(() => _filter = v),
                  decoration: const InputDecoration(
                    isDense: true,
                    prefixIcon: Icon(Icons.search, size: 18),
                    hintText: 'filtrar por nome ou tag',
                    hintStyle: TextStyle(fontSize: 12),
                  ),
                  style: const TextStyle(fontSize: 12.5),
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 4),
        const Text(
          'Sincronizar preserva as tags dos arquivos que continuam lá.',
          style: TextStyle(fontSize: 11.5, color: AppColors.textMuted),
        ),
        const SizedBox(height: 8),
        anexos.when(
          loading: () => const Padding(
            padding: EdgeInsets.all(8),
            child: SizedBox(
              width: 16,
              height: 16,
              child: CircularProgressIndicator(strokeWidth: 2),
            ),
          ),
          error: (e, _) => Text(
            'Erro: $e',
            style: const TextStyle(fontSize: 12, color: AppColors.danger),
          ),
          data: (items) {
            final semTags = items.where((a) => a.tags.isEmpty).length;
            final f = _filter.toLowerCase();
            final vis = items.where((a) {
              if (_soSemTags && a.tags.isNotEmpty) return false;
              if (f.isEmpty) return true;
              return a.filename.toLowerCase().contains(f) ||
                  a.tags.any((t) => t.contains(f));
            }).toList();

            return Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Text(
                      '${items.length} arquivos · $semTags sem tags',
                      style: const TextStyle(
                        fontSize: 12,
                        color: AppColors.textMuted,
                      ),
                    ),
                    const Spacer(),
                    if (semTags > 0)
                      FilterChip(
                        label: const Text(
                          'só os sem tags',
                          style: TextStyle(fontSize: 11.5),
                        ),
                        selected: _soSemTags,
                        onSelected: (v) => setState(() => _soSemTags = v),
                        materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
                        visualDensity: VisualDensity.compact,
                      ),
                  ],
                ),
                const SizedBox(height: 8),
                if (vis.isEmpty)
                  const Padding(
                    padding: EdgeInsets.symmetric(vertical: 12),
                    child: Text(
                      'Nada aqui com esse filtro.',
                      style: TextStyle(
                        fontSize: 12,
                        color: AppColors.textMuted,
                      ),
                    ),
                  )
                else
                  ConstrainedBox(
                    constraints: const BoxConstraints(maxHeight: 420),
                    child: ListView.builder(
                      shrinkWrap: true,
                      itemCount: vis.length,
                      itemBuilder: (_, i) {
                        final a = vis[i];
                        return _AttachmentRow(
                          id: a.id,
                          filename: a.filename,
                          tags: a.tags,
                          onTags: (tags) async {
                            await ref
                                .read(apiProvider)
                                .updateAttachmentTags(a.id, tags);
                            ref.invalidate(attachmentItemsProvider);
                          },
                        );
                      },
                    ),
                  ),
              ],
            );
          },
        ),
      ],
    );
  }
}

class _AttachmentRow extends StatelessWidget {
  final int id;
  final String filename;
  final List<String> tags;
  final ValueChanged<List<String>> onTags;
  const _AttachmentRow({
    required this.id,
    required this.filename,
    required this.tags,
    required this.onTags,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: AppColors.secondaryContainer.withValues(alpha: 0.45),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Icon(
                Icons.attach_file,
                size: 14,
                color: AppColors.textMuted,
              ),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  filename,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              if (tags.isEmpty)
                const Text(
                  'sem tags',
                  style: TextStyle(fontSize: 11, color: AppColors.warning),
                ),
            ],
          ),
          const SizedBox(height: 8),
          TagsEditor(
            key: ValueKey('att-$id'),
            initial: tags,
            onChanged: onTags,
          ),
        ],
      ),
    );
  }
}
