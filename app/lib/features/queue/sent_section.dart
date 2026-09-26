import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../core/providers.dart';
import '../../core/theme.dart';
import '../../models/sent.dart';
import '../../core/money.dart';
import '../leads/platform_tabs.dart';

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

  /// A plataforma do funil mostrado. `null` = todas somadas.
  String? _plataforma;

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
            if (d.funnelsByPlatform.length >= 2) ...[
              _EscolhaDePlataforma(
                plataformas: d.funnelsByPlatform.keys.toList(),
                atual: _plataforma,
                onEscolher: (p) => setState(() => _plataforma = p),
              ),
              const SizedBox(height: 8),
            ],
            _FaixaFunil(
              funnel: d.funnelsByPlatform[_plataforma] ?? d.funnel,
            ),
            if (d.connects != null) ...[
              const SizedBox(height: 8),
              _FaixaConnects(eco: d.connects!),
            ],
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
            const _Historico(),
          ],
        );
      },
    );
  }
}

/// Quanto custa GANHAR um contrato na Upwork, em connects.
///
/// Só ela: na Workana `connects_spent` é 1 fixo, e uma métrica sobre um número
/// fixo é ruído. O denominador são os contratos ganhos e o numerador é o gasto
/// INTEIRO, inclusive nas perdidas — é isso que faz dele um custo de aquisição.
class _FaixaConnects extends StatelessWidget {
  final ConnectsEconomics eco;
  const _FaixaConnects({required this.eco});

  @override
  Widget build(BuildContext context) {
    final semVitoria = eco.connectsPerWin == null;
    return AppCard(
      padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 12),
      radius: 10,
      child: Row(
        children: [
          Text(
            platformInfo(eco.platform).label.toUpperCase(),
            style: const TextStyle(
              fontSize: 10.5,
              fontWeight: FontWeight.w800,
              letterSpacing: 0.6,
              color: AppColors.textMuted,
            ),
          ),
          const SizedBox(width: 18),
          _Num('${eco.connects}', 'connects'),
          _Num('${eco.sent}', 'propostas'),
          _Num('${eco.won}', 'ganhas', cor: AppColors.success),
          const Spacer(),
          if (semVitoria)
            // NÃO mostrar "0" aqui. Zero leria como "não custa nada ganhar",
            // e o estado real é o oposto: connects gastos e nenhum contrato
            // ainda. Um número que mente é pior que a ausência dele.
            const Text(
              'sem contrato ainda — o custo por vitória aparece na primeira',
              style: TextStyle(fontSize: 11.5, color: AppColors.textMuted),
            )
          else
            Tooltip(
              message:
                  'Todos os connects gastos divididos pelos contratos ganhos.\n'
                  'Inclui os das propostas perdidas — é o custo de chegar lá.',
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Text(
                    eco.connectsPerWin!.toStringAsFixed(0),
                    style: const TextStyle(
                      fontSize: 22,
                      fontWeight: FontWeight.w800,
                      color: AppColors.primary,
                    ),
                  ),
                  const Text(
                    'connects por contrato',
                    style: TextStyle(fontSize: 11, color: AppColors.textMuted),
                  ),
                  if (eco.revenuePerWin != null)
                    Text(
                      '${formatMoney(eco.revenuePerWin!, eco.currency)} por contrato',
                      style: const TextStyle(
                        fontSize: 11,
                        color: AppColors.textMuted,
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

/// Qual funil mostrar: todas as plataformas somadas, ou uma delas.
///
/// Só aparece com envios em duas plataformas ou mais -- com uma só, "Todas"
/// e ela são o mesmo número.
class _EscolhaDePlataforma extends StatelessWidget {
  final List<String> plataformas;
  final String? atual;
  final ValueChanged<String?> onEscolher;
  const _EscolhaDePlataforma({
    required this.plataformas,
    required this.atual,
    required this.onEscolher,
  });

  @override
  Widget build(BuildContext context) => Wrap(
    spacing: 8,
    runSpacing: 6,
    children: [
      ChoiceChip(
        label: const Text('Todas'),
        selected: atual == null,
        onSelected: (_) => onEscolher(null),
      ),
      for (final p in plataformas)
        ChoiceChip(
          avatar: Icon(platformInfo(p).icon, size: 16),
          label: Text(platformInfo(p).label),
          selected: atual == p,
          onSelected: (_) => onEscolher(p),
        ),
    ],
  );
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
                'As ${funnel.pending} ainda no ar não entram na conta.'
                // Uma taxa que melhorou porque o app deduziu derrotas precisa
                // admitir isso — senão o número se explica sozinho errado.
                '${funnel.lostAuto > 0 ? '\n\n${funnel.lostAuto} das '
                          '${funnel.lost} derrotas foram assumidas pelo app, '
                          'por tempo sem notícia.' : ''}',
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
                                formatMoney(proposta.bidAmount, proposta.currency),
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
            onPressed: () => registrarGanho(
              context,
              ref,
              proposalId: proposta.id,
              leadTitle: proposta.leadTitle,
              valorInicial: proposta.bidAmount,
              currency: proposta.currency,
            ),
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
                decoration: InputDecoration(
                  labelText: 'Valor da proposta',
                  prefixText: moneyPrefix(proposta.currency),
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
}

/// O histórico: o que já foi decidido.
///
/// Faltava por inteiro. Marcar "Ganhei" fazia o card sumir da tela e virar um
/// número no funil — o app não tinha onde mostrar os projetos que você fechou,
/// e uma perda registrada por engano não tinha por onde voltar.
///
/// Fica logo abaixo de "No ar" porque é a mesma lista num terceiro momento: a
/// caminho, lá fora, resolvida.
class _Historico extends ConsumerStatefulWidget {
  const _Historico();

  @override
  ConsumerState<_Historico> createState() => _HistoricoState();
}

class _HistoricoState extends ConsumerState<_Historico> {
  String _aba = 'won';

  @override
  Widget build(BuildContext context) {
    final lista = ref.watch(decidedProvider(_aba));

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const SizedBox(height: 22),
        Row(
          children: [
            const Text(
              'Histórico',
              style: TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
            ),
            const SizedBox(width: 16),
            // Uma aba de cada vez, e não as duas listas empilhadas: o histórico
            // só cresce, e mostrar tudo faria a Fila carregar o passado inteiro
            // para exibir o presente.
            ChoiceChip(
              label: const Text('Ganhas'),
              selected: _aba == 'won',
              showCheckmark: false,
              visualDensity: VisualDensity.compact,
              onSelected: (_) => setState(() => _aba = 'won'),
            ),
            const SizedBox(width: 6),
            ChoiceChip(
              label: const Text('Perdidas'),
              selected: _aba == 'lost',
              showCheckmark: false,
              visualDensity: VisualDensity.compact,
              onSelected: (_) => setState(() => _aba = 'lost'),
            ),
          ],
        ),
        const SizedBox(height: 8),
        lista.when(
          loading: () => const Padding(
            padding: EdgeInsets.symmetric(vertical: 18),
            child: SizedBox(
              width: 18,
              height: 18,
              child: CircularProgressIndicator(strokeWidth: 2),
            ),
          ),
          // Aqui o erro APARECE, ao contrário da seção "No ar", que se esconde
          // quando falha. Uma lista vazia e uma lista quebrada são a mesma
          // imagem, e a diferença entre "você não ganhou nada" e "o app não
          // conseguiu ler" é grande demais para ficar em silêncio.
          error: (e, _) => Padding(
            padding: const EdgeInsets.symmetric(vertical: 12),
            child: Text(
              'Não foi possível carregar o histórico: $e',
              style: const TextStyle(fontSize: 12, color: AppColors.danger),
            ),
          ),
          data: (itens) {
            if (itens.isEmpty) {
              return Padding(
                padding: const EdgeInsets.symmetric(vertical: 18),
                child: Text(
                  _aba == 'won'
                      ? 'Nenhum projeto ganho registrado ainda.'
                      : 'Nenhuma proposta perdida registrada ainda.',
                  style: const TextStyle(
                    fontSize: 13,
                    color: AppColors.textMuted,
                  ),
                ),
              );
            }
            return Column(
              children: [for (final p in itens) _HistoricoCard(proposta: p)],
            );
          },
        ),
      ],
    );
  }
}

class _HistoricoCard extends ConsumerWidget {
  final DecidedProposal proposta;
  const _HistoricoCard({required this.proposta});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final ganha = proposta.isWon;
    final cor = ganha ? AppColors.success : AppColors.textMuted;

    return AppCard(
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.fromLTRB(16, 12, 12, 12),
      radius: 10,
      accent: cor,
      accentWidth: 4,
      child: Row(
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Icon(
                      ganha
                          ? Icons.check_circle_outline
                          : Icons.do_not_disturb_alt_outlined,
                      size: 14,
                      color: cor,
                    ),
                    const SizedBox(width: 6),
                    Text(
                      // No ganho o número é o que entrou, e é a informação
                      // principal do card. Na perda ele é só contexto.
                      ganha
                          ? formatMoney(proposta.amount, proposta.currency)
                          : 'Perdida',
                      style: TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w700,
                        color: cor,
                      ),
                    ),
                    if (proposta.outcomeAt != null) ...[
                      const SizedBox(width: 10),
                      Text(
                        _data(proposta.outcomeAt!),
                        style: const TextStyle(
                          fontSize: 11.5,
                          color: AppColors.textMuted,
                        ),
                      ),
                    ],
                    if (proposta.outcomeAuto) ...[
                      const SizedBox(width: 10),
                      const Tooltip(
                        message:
                            'Ninguém marcou esta como perdida: o app assumiu, '
                            'porque passou do prazo sem notícia.\n'
                            'Se ela fechou, use "Na verdade, ganhei".',
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Icon(
                              Icons.schedule,
                              size: 12,
                              color: AppColors.textMuted,
                            ),
                            SizedBox(width: 4),
                            Text(
                              'por tempo',
                              style: TextStyle(
                                fontSize: 11,
                                color: AppColors.textMuted,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ],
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
          // Só a perda reverte. Uma ganha não volta atrás: o contrato já saiu
          // para a MoveSet Metrics com chave de idempotência, e o contrato de
          // ingestão não tem evento de retratação.
          if (!ganha)
            TextButton(
              onPressed: () => registrarGanho(
                context,
                ref,
                proposalId: proposta.id,
                leadTitle: proposta.leadTitle,
                valorInicial: proposta.bidAmount,
                currency: proposta.currency,
                tituloDialogo: 'Na verdade, fechou!',
              ),
              child: const Text(
                'Na verdade, ganhei',
                style: TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w700,
                  color: AppColors.success,
                ),
              ),
            ),
        ],
      ),
    );
  }

  String _data(DateTime d) =>
      '${d.day.toString().padLeft(2, '0')}/${d.month.toString().padLeft(2, '0')}/${d.year}';
}

/// Registra um contrato fechado e empurra para a MoveSet Metrics.
///
/// Função de topo, e não método de um card, porque serve a dois chamadores: o
/// "Ganhei" de uma proposta no ar e o "Na verdade, ganhei" de uma perdida. São
/// a mesma operação — `mark_won` sobrescreve o desfecho anterior sem tratamento
/// especial —, e duplicar o diálogo faria as duas divergirem na primeira vez que
/// alguém mexesse em uma delas.
Future<void> registrarGanho(
  BuildContext context,
  WidgetRef ref, {
  required int proposalId,
  required String leadTitle,
  required double valorInicial,
  /// A moeda do contrato. Vem CONGELADA na proposta, nao da plataforma: um
  /// contrato fechado ha seis meses tem que continuar sendo lido na moeda em
  /// que foi fechado.
  String currency = 'BRL',
  String tituloDialogo = 'Fechou!',
}) async {
  // O valor da proposta é ponto de partida: o Lucas renegocia antes de fechar.
  // O que vale — e o que segue para a Metrics — é o valor fechado.
  final valor = TextEditingController(text: valorInicial.toStringAsFixed(0));
  DateTime? prazo;

  final ok = await showDialog<bool>(
    context: context,
    builder: (ctx) => StatefulBuilder(
      builder: (ctx, setState) => AlertDialog(
        title: Text(tituloDialogo, style: const TextStyle(fontSize: 17)),
        content: SizedBox(
          width: 380,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                leadTitle,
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
                decoration: InputDecoration(
                  labelText: 'Valor fechado',
                  prefixText: moneyPrefix(currency),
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
      .markWon(proposalId, budget: v, deadline: prazo);

  ref.invalidate(sentProvider);
  ref.invalidate(statusProvider);
  // As duas abas do histórico: a proposta entra numa e, quando é reversão,
  // sai da outra.
  ref.invalidate(decidedProvider('won'));
  ref.invalidate(decidedProvider('lost'));

  if (!context.mounted) return;
  // Diz a verdade sobre o que aconteceu com a entrega, em vez de um "salvo!"
  // que esconderia a Metrics estar fora do ar.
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
