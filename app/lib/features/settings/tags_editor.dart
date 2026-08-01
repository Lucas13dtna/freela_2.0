import 'package:flutter/material.dart';

import '../../core/theme.dart';

/// Editor de tags: quantas você quiser por item.
///
/// As tags são o que a IA usa para casar uma peça com o briefing. Sem elas, ela
/// só tem o rótulo (portfólios) ou o nome do arquivo (anexos) para adivinhar.
/// Enter ou vírgula confirmam a tag; o backend normaliza (minúsculas, sem
/// duplicatas, sem espaços nas pontas).
class TagsEditor extends StatefulWidget {
  final List<String> initial;
  final ValueChanged<List<String>> onChanged;
  const TagsEditor({super.key, required this.initial, required this.onChanged});

  @override
  State<TagsEditor> createState() => _TagsEditorState();
}

class _TagsEditorState extends State<TagsEditor> {
  late List<String> _tags;
  final _ctrl = TextEditingController();
  final _focus = FocusNode();

  @override
  void initState() {
    super.initState();
    _tags = [...widget.initial];
  }

  @override
  void dispose() {
    _ctrl.dispose();
    _focus.dispose();
    super.dispose();
  }

  void _add(String raw) {
    // Aceita colar "saas, b2b, explicativo" de uma vez.
    final novas = raw
        .split(',')
        .map((t) => t.trim().toLowerCase())
        .where((t) => t.isNotEmpty && !_tags.contains(t));
    if (novas.isEmpty) {
      _ctrl.clear();
      return;
    }
    setState(() => _tags.addAll(novas));
    _ctrl.clear();
    widget.onChanged(_tags);
    _focus.requestFocus();
  }

  void _remove(String tag) {
    setState(() => _tags.remove(tag));
    widget.onChanged(_tags);
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (_tags.isNotEmpty) ...[
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: [
              for (final t in _tags)
                Chip(
                  label: Text(t, style: const TextStyle(fontSize: 12)),
                  onDeleted: () => _remove(t),
                  deleteIcon: const Icon(Icons.close, size: 14),
                  backgroundColor: AppColors.primary.withValues(alpha: 0.08),
                  side: BorderSide(
                    color: AppColors.primary.withValues(alpha: 0.3),
                  ),
                  materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
                  visualDensity: VisualDensity.compact,
                ),
            ],
          ),
          const SizedBox(height: 8),
        ],
        TextField(
          controller: _ctrl,
          focusNode: _focus,
          onSubmitted: _add,
          // Vírgula fecha a tag na hora, sem precisar de Enter.
          onChanged: (v) {
            if (v.endsWith(',')) _add(v);
          },
          decoration: InputDecoration(
            isDense: true,
            hintText: _tags.isEmpty
                ? 'ex.: saas, b2b, explicativo (Enter ou vírgula)'
                : 'adicionar outra...',
            hintStyle: const TextStyle(fontSize: 12),
            prefixIcon: const Icon(Icons.local_offer_outlined, size: 16),
            suffixIcon: IconButton(
              tooltip: 'Adicionar',
              icon: const Icon(Icons.add, size: 18),
              onPressed: () => _add(_ctrl.text),
            ),
          ),
          style: const TextStyle(fontSize: 12.5),
        ),
      ],
    );
  }
}
