import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/providers.dart';
import '../../core/theme.dart';

/// O painel de atividade.
///
/// O `activityLogProvider` existe desde o começo e recebe cinco tipos de linha —
/// o log do backend subindo, o progresso da busca, os leads quentes, e as falhas
/// de `search`/`dismiss`/`rescore`. Só que NENHUMA tela o lia: as mensagens
/// entravam numa lista de 200 posições que ninguém abria. O painel foi desenhado
/// para "substituir os print() do v1, que só existiam no terminal" e acabou
/// sendo um terminal também, só que sem janela.
///
/// Isso não é cosmético. O jeito de um erro de API aparecer para você é o
/// `catch` escrever aqui — foi assim que "Repontuar não faz nada" ficou meses no
/// ar: a rota estourava 500, o notifier registrava a falha, e a falha ia para um
/// lugar sem leitor.
class ActivityButton extends ConsumerWidget {
  const ActivityButton({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final linhas = ref.watch(activityLogProvider);

    return IconButton(
      tooltip: linhas.isEmpty
          ? 'Atividade — nada registrado ainda.'
          : 'Atividade (${linhas.length} linha${linhas.length == 1 ? '' : 's'}).\n'
                'O que o app fez, e o motivo de cada falha.',
      icon: const Icon(Icons.receipt_long_outlined, size: 19),
      color: AppColors.textMuted,
      onPressed: () => showDialog<void>(
        context: context,
        builder: (_) => const _ActivityDialog(),
      ),
    );
  }
}

class _ActivityDialog extends ConsumerWidget {
  const _ActivityDialog();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final linhas = ref.watch(activityLogProvider);

    return AlertDialog(
      title: Row(
        children: [
          const Text('Atividade', style: TextStyle(fontSize: 17)),
          const SizedBox(width: 10),
          Text(
            '${linhas.length}/200',
            style: const TextStyle(fontSize: 12, color: AppColors.textMuted),
          ),
          const Spacer(),
          if (linhas.isNotEmpty)
            TextButton.icon(
              icon: const Icon(Icons.copy_all_outlined, size: 15),
              label: const Text('Copiar', style: TextStyle(fontSize: 12)),
              onPressed: () async {
                await Clipboard.setData(ClipboardData(text: linhas.join('\n')));
                if (!context.mounted) return;
                ScaffoldMessenger.of(context).showSnackBar(
                  const SnackBar(content: Text('Atividade copiada.')),
                );
              },
            ),
        ],
      ),
      content: SizedBox(
        width: 620,
        height: 380,
        child: linhas.isEmpty
            ? const Center(
                child: Text(
                  'Nada por aqui ainda.\n'
                  'Buscar leads, enfileirar e escoar a fila escrevem nesta lista.',
                  textAlign: TextAlign.center,
                  style: TextStyle(color: AppColors.textMuted, height: 1.5),
                ),
              )
            : Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 10,
                ),
                decoration: BoxDecoration(
                  color: AppColors.secondaryContainer,
                  borderRadius: BorderRadius.circular(10),
                ),
                child: ListView.builder(
                  // A linha mais recente em cima: numa lista de 200, o que
                  // acabou de acontecer é o que você veio ver.
                  reverse: true,
                  itemCount: linhas.length,
                  itemBuilder: (_, i) {
                    final linha = linhas[linhas.length - 1 - i];
                    return Padding(
                      padding: const EdgeInsets.symmetric(vertical: 2.5),
                      child: SelectableText(
                        linha,
                        style: TextStyle(
                          fontSize: 12,
                          height: 1.35,
                          fontFamily: 'Consolas',
                          fontFamilyFallback: const ['monospace'],
                          color: _falha(linha)
                              ? AppColors.danger
                              : AppColors.textPrimary,
                        ),
                      ),
                    );
                  },
                ),
              ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('Fechar'),
        ),
      ],
    );
  }

  /// As linhas de falha ficam em vermelho. É grosseiro de propósito: as
  /// mensagens vêm de `catch`es espalhados e do stdout do backend, sem nível de
  /// severidade — procurar "falha"/"erro" acerta as que importam sem obrigar
  /// cada chamador a classificar o que escreve.
  static bool _falha(String linha) {
    final l = linha.toLowerCase();
    return l.contains('falha') ||
        l.contains('erro') ||
        l.contains('error') ||
        l.contains('expirada');
  }
}
