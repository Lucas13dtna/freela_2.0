import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../core/providers.dart';
import '../../core/theme.dart';
import '../../models/sent.dart';

/// As propostas no ar, dentro da tela da Fila.
///
/// Isto já foi uma tela inteira — um kanban de quatro colunas. As duas últimas
/// (contrato em andamento, concluído) viraram outro app, a MoveSet Metrics; e o
/// que sobrou não justificava aba própria: são as propostas que saíram e ainda
/// esperam desfecho, que é assunto da mesma fila que as enviou.
///
/// Registrar "ganhei" aqui é o que empurra o contrato para a Metrics.
class SentSection extends ConsumerStatefulWidget {
  const SentSection({super.key});

  @override
  ConsumerState<SentSection> createState() => _SentSectionState();
}

/// A partir de quantas propostas no ar a busca aparece.
///
/// Com três propostas na tela, um campo de busca é ruído: você acha no olho. O
/// campo continua visível enquanto há texto digitado, senão ele sumiria no meio
/// da digitação assim que o filtro derrubasse a lista abaixo do limite.
const _minimoParaBuscar = 5;

/// Minúsculo e sem acento, dos dois lados da comparação.
///
/// Sem isto, procurar "video" não acha "Vídeo explicativo" — e os títulos da
/// Workana são quase todos acentuados ("Animação", "Narração", "Edição"), que é
/// justamente o que ninguém digita numa busca apressada.
String _dobrar(String s) {
  const de = 'áàâãäéèêëíìîïóòôõöúùûüçñ';
  const para = 'aaaaaeeeeiiiiooooouuuucn';
  var r = s.toLowerCase();
  for (var i = 0; i < de.length; i++) {
    r = r.replaceAll(de[i], para[i]);
  }
  return r;
}

class _SentSectionState extends ConsumerState<SentSection> {
  final _busca = TextEditingController();

  @override
  void dispose() {
    _busca.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final enviadas = ref.watch(sentProvider);

    return enviadas.when(
      loading: () => const SizedBox.shrink(),
      error: (e, _) => const SizedBox.shrink(),
      data: (d) {
        if (d.proposals.isEmpty && d.funnel.sent == 0) {
          return const SizedBox.shrink();
        }

        final termo = _dobrar(_busca.text.trim());
        final visiveis = termo.isEmpty
            ? d.proposals
            : d.proposals
                  .where(
                    (p) =>
                        _dobrar(p.leadTitle).contains(termo) ||
                        _dobrar(p.author).contains(termo),
                  )
                  .toList();

        final mostrarBusca =
            d.proposals.length >= _minimoParaBuscar || termo.isNotEmpty;

        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            _FaixaFunil(funnel: d.funnel),
            if (d.proposals.isNotEmpty) ...[
              const SizedBox(height: 14),
              Row(
                children: [
                  Text(
                    termo.isEmpty
                        ? 'No ar (${d.proposals.length})'
                        : 'No ar (${visiveis.length} de ${d.proposals.length})',
                    style: const TextStyle(
                      fontSize: 14,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  if (mostrarBusca) ...[
                    const SizedBox(width: 16),
                    Expanded(
                      child: SizedBox(
                        height: 38,
                        child: TextField(
                          controller: _busca,
                          onChanged: (_) => setState(() {}),
                          decoration: InputDecoration(
                            isDense: true,
                            prefixIcon: const Icon(Icons.search, size: 18),
                            hintText: 'buscar por projeto ou cliente',
                            hintStyle: const TextStyle(fontSize: 12),
                            suffixIcon: termo.isEmpty
                                ? null
                                : IconButton(
                                    icon: const Icon(Icons.close, size: 16),
                                    tooltip: 'Limpar busca',
                                    onPressed: () {
                                      _busca.clear();
                                      setState(() {});
                                    },
                                  ),
                          ),
                          style: const TextStyle(fontSize: 12.5),
                        ),
                      ),
                    ),
                  ],
                ],
              ),
              const SizedBox(height: 8),
              if (visiveis.isEmpty)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 18),
                  child: Text(
                    'Nenhuma proposta no ar casa com "${_busca.text.trim()}".',
                    style: const TextStyle(
                      fontSize: 13,
                      color: AppColors.textMuted,
                    ),
                  ),
                ),
              for (final p in visiveis) _Card(proposta: p),
            ],
          ],
        );
      },
    );
  }
}

/// O funil de conversão.
///
/// Ficou neste app porque mede a MÁQUINA DE PROPOSTAS, não o negócio. Com o
/// dashboard removido, esta faixa é o lugar dele.
class _FaixaFunil extends StatelessWidget {
  final Funnel funnel;
  const _FaixaFunil({required this.funnel});

  @override
  Widget build(BuildContext context) {
    return AppCard(
      padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 14),
      radius: 10,
      child: Row(
        children: [
          _Num('${funnel.sent}', 'enviadas'),
          _Num(
            '${funnel.replied}',
            'responderam',
            nota: '${funnel.replyRate.toStringAsFixed(0)}%',
          ),
          _Num('${funnel.won}', 'ganhas', cor: AppColors.success),
          _Num('${funnel.lost}', 'perdidas', cor: AppColors.textMuted),
          _Num('${funnel.pending}', 'sem desfecho'),
          const Spacer(),
          Tooltip(
            // O win-rate cru mente enquanto muitas propostas estão no ar: elas
            // contam como "não ganhas" sem terem sido decididas.
            message:
                'Entre as propostas que JÁ tiveram desfecho.\n'
                'As ${funnel.pending} ainda no ar não entram na conta.',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Text(
                  '${funnel.winRateDecided.toStringAsFixed(0)}%',
                  style: const TextStyle(
                    fontSize: 22,
                    fontWeight: FontWeight.w800,
                    color: AppColors.primary,
                  ),
                ),
                const Text(
                  'taxa de vitória',
                  style: TextStyle(fontSize: 11, color: AppColors.textMuted),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _Num extends StatelessWidget {
  final String valor;
  final String rotulo;
  final String? nota;
  final Color? cor;
  const _Num(this.valor, this.rotulo, {this.nota, this.cor});

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(right: 26),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          crossAxisAlignment: CrossAxisAlignment.baseline,
          textBaseline: TextBaseline.alphabetic,
          children: [
            Text(
              valor,
              style: TextStyle(
                fontSize: 17,
                fontWeight: FontWeight.w700,
                color: cor ?? AppColors.textPrimary,
              ),
            ),
            if (nota != null) ...[
              const SizedBox(width: 5),
              Text(
                nota!,
                style: const TextStyle(
                  fontSize: 11,
                  color: AppColors.textMuted,
                ),
              ),
            ],
          ],
        ),
        Text(
          rotulo,
          style: const TextStyle(fontSize: 11, color: AppColors.textMuted),
        ),
      ],
    ),
  );
}

class _Card extends ConsumerWidget {
  final SentProposal proposta;
  const _Card({required this.proposta});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final respondeu = proposta.repliedAt != null;

    return AppCard(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.fromLTRB(16, 12, 12, 12),
      radius: 10,
      accent: respondeu ? AppColors.success : AppColors.primaryContainer,
      accentWidth: 4,
      child: Row(
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    if (respondeu) ...[
                      const Icon(
                        Icons.mark_chat_read_outlined,
                        size: 14,
                        color: AppColors.success,
                      ),
                      const SizedBox(width: 6),
                      const Text(
                        'Respondeu',
                        style: TextStyle(
                          fontSize: 11.5,
                          fontWeight: FontWeight.w700,
                          color: AppColors.success,
                        ),
                      ),
                      const SizedBox(width: 12),
                    ],
                    // O valor é clicável: dá para corrigi-lo sem ter que
                    // decidir o desfecho. Antes o único jeito de mexer no
                    // número era pelo diálogo do "Ganhei" — o que obrigava a
                    // fechar o negócio para arrumar um valor errado.
                    Tooltip(
                      message: 'Corrigir o valor desta proposta',
                      child: InkWell(
                        onTap: () => _corrigirValor(context, ref),
                        borderRadius: BorderRadius.circular(4),
                        child: Padding(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 3,
                            vertical: 2,
                          ),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Text(
                                'R\$ ${proposta.bidAmount.toStringAsFixed(0)}',
                                style: const TextStyle(
                                  fontSize: 12.5,
                                  fontWeight: FontWeight.w700,
                                ),
                              ),
                              const SizedBox(width: 4),
                              const Icon(
                                Icons.edit_outlined,
                                size: 11,
                                color: AppColors.textMuted,
                              ),
                            ],
                          ),
                        ),
                      ),
                    ),
                    const SizedBox(width: 10),
                    if (proposta.author.isNotEmpty)
                      Text(
                        proposta.author,
                        style: const TextStyle(
                          fontSize: 11.5,
                          color: AppColors.textMuted,
                        ),
                      ),
                  ],
                ),
                const SizedBox(height: 5),
                InkWell(
                  onTap: proposta.leadUrl.isEmpty
                      ? null
                      : () => launchUrl(Uri.parse(proposta.leadUrl)),
                  child: Text(
                    proposta.leadTitle,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 14,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(width: 12),
          if (!respondeu)
            TextButton(
              onPressed: () async {
                await ref.read(apiProvider).markReplied(proposta.id);
                ref.invalidate(sentProvider);
              },
              child: const Text('Respondeu', style: TextStyle(fontSize: 12.5)),
            ),
          TextButton(
            onPressed: () => _ganhei(context, ref),
            child: const Text(
              'Ganhei',
              style: TextStyle(
                fontSize: 12.5,
                fontWeight: FontWeight.w700,
                color: AppColors.success,
              ),
            ),
          ),
          TextButton(
            onPressed: () async {
              await ref.read(apiProvider).markLost(proposta.id);
              ref.invalidate(sentProvider);
            },
            child: const Text(
              'Perdi',
              style: TextStyle(fontSize: 12.5, color: AppColors.textMuted),
            ),
          ),
        ],
      ),
    );
  }

  /// Corrige o valor de uma proposta JÁ ENVIADA.
  ///
  /// É só registro: nada é reenviado para a Workana — o cliente continua vendo
  /// o número que saiu. Existe porque o valor muda na conversa antes de fechar,
  /// e uma proposta guardada com o número errado contamina duas coisas que
  /// dependem dele: o ticket médio do funil e o preço que a IA aprende das
  /// propostas ganhas (ver `services/ai.py`).
  ///
  /// Separado do "Ganhei" de propósito: antes, o único campo de valor editável
  /// vivia dentro daquele diálogo, então arrumar um valor errado exigia
  /// declarar o negócio fechado.
  Future<void> _corrigirValor(BuildContext context, WidgetRef ref) async {
    final valor = TextEditingController(
      text: proposta.bidAmount.toStringAsFixed(0),
    );

    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Corrigir valor', style: TextStyle(fontSize: 17)),
        content: SizedBox(
          width: 380,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                proposta.leadTitle,
                style: const TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w600,
                ),
              ),
              const SizedBox(height: 16),
              TextField(
                controller: valor,
                autofocus: true,
                keyboardType: TextInputType.number,
                onSubmitted: (_) => Navigator.pop(ctx, true),
                decoration: const InputDecoration(
                  labelText: 'Valor da proposta',
                  prefixText: 'R\$ ',
                ),
              ),
              const SizedBox(height: 14),
              const Text(
                'Corrige só o registro aqui. A proposta que o cliente '
                'recebeu não muda.',
                style: TextStyle(
                  fontSize: 11.5,
                  color: AppColors.textMuted,
                  height: 1.45,
                ),
              ),
            ],
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Cancelar'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Salvar'),
          ),
        ],
      ),
    );

    final v = double.tryParse(valor.text.replaceAll(',', '.'));
    valor.dispose();
    // `v == null` cobre o campo apagado: salvar "nada" apagaria o valor de uma
    // proposta que existe. Melhor não fazer nada.
    if (ok != true || v == null) return;

    await ref.read(apiProvider).updateProposal(proposta.id, bidAmount: v);
    ref.invalidate(sentProvider);
  }

  Future<void> _ganhei(BuildContext context, WidgetRef ref) async {
    // O valor da proposta é ponto de partida: o Lucas renegocia antes de
    // fechar. O que vale — e o que segue para a Metrics — é o valor fechado.
    final valor = TextEditingController(
      text: proposta.bidAmount.toStringAsFixed(0),
    );
    DateTime? prazo;

    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setState) => AlertDialog(
          title: const Text('Fechou!', style: TextStyle(fontSize: 17)),
          content: SizedBox(
            width: 380,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  proposta.leadTitle,
                  style: const TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const SizedBox(height: 16),
                TextField(
                  controller: valor,
                  autofocus: true,
                  keyboardType: TextInputType.number,
                  decoration: const InputDecoration(
                    labelText: 'Valor fechado',
                    prefixText: 'R\$ ',
                    helperText: 'o renegociado, não o da proposta',
                  ),
                ),
                const SizedBox(height: 12),
                OutlinedButton.icon(
                  icon: const Icon(Icons.event_outlined, size: 16),
                  label: Text(
                    prazo == null
                        ? 'Sem prazo definido'
                        : 'Entrega ${prazo!.day}/${prazo!.month}',
                  ),
                  onPressed: () async {
                    final hoje = DateTime.now();
                    final d = await showDatePicker(
                      context: ctx,
                      initialDate: hoje.add(const Duration(days: 14)),
                      firstDate: hoje,
                      lastDate: DateTime(hoje.year + 2),
                    );
                    if (d != null) setState(() => prazo = d);
                  },
                ),
                const SizedBox(height: 14),
                const Text(
                  'O contrato vai para a MoveSet Metrics. Se ela estiver '
                  'fechada, espera na fila e é entregue quando você abrir.',
                  style: TextStyle(
                    fontSize: 11.5,
                    color: AppColors.textMuted,
                    height: 1.45,
                  ),
                ),
              ],
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Cancelar'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Registrar'),
            ),
          ],
        ),
      ),
    );

    final v = double.tryParse(valor.text.replaceAll(',', '.'));
    valor.dispose();
    if (ok != true) return;

    final status = await ref
        .read(apiProvider)
        .markWon(proposta.id, budget: v, deadline: prazo);
    ref.invalidate(sentProvider);
    ref.invalidate(statusProvider);

    if (!context.mounted) return;
    // Diz a verdade sobre o que aconteceu com a entrega, em vez de um
    // "salvo!" que esconderia a Metrics estar fora do ar.
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(
          !status.configured
              ? 'Registrado. A integração com a Metrics não está configurada '
                    '(veja os Ajustes) — o contrato ficou na fila.'
              : status.pending > 0
              ? 'Registrado. A Metrics não respondeu: '
                    '${status.pending} na fila, entregues quando ela abrir.'
              : 'Registrado e enviado para a MoveSet Metrics.',
        ),
      ),
    );
  }
}
