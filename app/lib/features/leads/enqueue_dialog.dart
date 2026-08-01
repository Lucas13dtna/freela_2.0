import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api.dart';
import '../../core/providers.dart';
import '../../core/theme.dart';
import '../../models/ai.dart';
import '../../models/lead.dart';

/// Enfileirar uma proposta.
///
/// A tela inteira existe para uma decisão só: **o preço**. Tudo o mais é
/// contexto para você decidi-lo rápido. Não há passo de "revisar o navegador":
/// você define o valor, enfileira, e o app envia depois — em lote, no ritmo
/// configurado, enquanto você trabalha.
class EnqueueDialog extends ConsumerStatefulWidget {
  final Lead lead;
  const EnqueueDialog({super.key, required this.lead});

  @override
  ConsumerState<EnqueueDialog> createState() => _EnqueueDialogState();
}

class _EnqueueDialogState extends ConsumerState<EnqueueDialog> {
  late final TextEditingController _price;
  late final TextEditingController _message;
  final Set<String> _portfolios = {}; // refs escolhidos (por link)
  final Set<String> _attachments = {}; // nomes de arquivo escolhidos
  bool _sending = false;
  String? _error;

  // Descrição completa (o card traz só um trecho — buscada ao abrir).
  late String _description;
  bool _loadingDesc = false;
  String? _descError;

  // IA (opcional)
  AiAnalysis? _analysis;
  bool _analyzing = false;
  bool _drafting = false;
  String? _aiError;

  @override
  void initState() {
    super.initState();
    // Pré-preenchido pela tabela por tipo de serviço — mas é só sugestão.
    // O valor final é sempre seu.
    final s = widget.lead.suggestedBid;
    _price = TextEditingController(text: s > 0 ? s.toStringAsFixed(0) : '');
    // A mensagem já vem montada, mas TOTALMENTE editável. Você vê e ajusta as
    // palavras exatas antes de qualquer envio a um cliente real.
    _message = TextEditingController(text: widget.lead.defaultMessage);

    _description = widget.lead.description;
    _loadFullDescription();
  }

  /// Busca o briefing completo assim que o diálogo abre, para você lê-lo inteiro
  /// na hora de decidir o preço. Só a primeira abertura por lead abre a página;
  /// depois já está no banco e volta na hora.
  Future<void> _loadFullDescription() async {
    setState(() => _loadingDesc = true);
    try {
      final full = await ref.read(apiProvider).fullDescription(widget.lead.id);
      if (!mounted) return;
      setState(() {
        if (full.trim().isNotEmpty) _description = full;
      });
    } on NotLoggedInException {
      if (mounted) {
        setState(
          () => _descError =
              'Sessão expirada — mostrando só o trecho da listagem.',
        );
      }
    } catch (e) {
      if (mounted) {
        setState(
          () => _descError = 'Não foi possível carregar o briefing completo.',
        );
      }
    } finally {
      if (mounted) setState(() => _loadingDesc = false);
    }
  }

  @override
  void dispose() {
    _price.dispose();
    _message.dispose();
    super.dispose();
  }

  Future<void> _analyze() async {
    setState(() {
      _analyzing = true;
      _aiError = null;
    });
    try {
      final a = await ref.read(apiProvider).analyzeLead(widget.lead.id);
      if (!mounted) return;
      setState(() {
        _analysis = a;
        // A IA sugere; você confere. Pré-marca as peças que ela casou.
        _portfolios.addAll(a.suggestedPortfolioRefs);
        _attachments.addAll(a.suggestedAttachmentNames);
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _aiError = e.message);
    } catch (e) {
      if (mounted) setState(() => _aiError = '$e');
    } finally {
      if (mounted) setState(() => _analyzing = false);
      ref.invalidate(aiUsageProvider);
    }
  }

  Future<void> _draft() async {
    final valor =
        double.tryParse(_price.text.replaceAll(',', '.')) ??
        widget.lead.suggestedBid;
    setState(() {
      _drafting = true;
      _aiError = null;
      _message.text = '';
    });
    try {
      final stream = ref
          .read(apiProvider)
          .draftProposal(widget.lead.id, amount: valor > 0 ? valor : 600);
      await for (final chunk in stream) {
        if (!mounted) return;
        setState(() => _message.text += chunk);
      }
    } on ApiException catch (e) {
      if (mounted) setState(() => _aiError = e.message);
    } catch (e) {
      if (mounted) setState(() => _aiError = '$e');
    } finally {
      if (mounted) setState(() => _drafting = false);
      ref.invalidate(aiUsageProvider);
    }
  }

  Future<void> _enqueue() async {
    final valor = double.tryParse(_price.text.replaceAll(',', '.'));
    if (valor == null || valor <= 0) {
      setState(() => _error = 'Informe um valor válido.');
      return;
    }
    if (_message.text.trim().isEmpty) {
      setState(() => _error = 'A mensagem não pode ficar vazia.');
      return;
    }

    setState(() {
      _sending = true;
      _error = null;
    });

    final erro = await ref
        .read(queueProvider.notifier)
        .enqueue(
          leadId: widget.lead.id,
          bidAmount: valor,
          message: _message.text,
          portfolioRefs: _portfolios.toList(),
          attachmentNames: _attachments.toList(),
        );

    if (!mounted) return;

    if (erro != null) {
      setState(() {
        _sending = false;
        _error = erro;
      });
      return;
    }

    Navigator.of(context).pop();
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text('Enfileirado por R\$ ${valor.toStringAsFixed(0)}.'),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final lead = widget.lead;

    // Fundo e cantos vêm do `dialogTheme`.
    return AlertDialog(
      title: Text(
        lead.title,
        style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w700),
      ),
      content: SizedBox(
        width: 520,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              _Context(
                lead: lead,
                description: _description,
                loadingDescription: _loadingDesc,
                descriptionError: _descError,
              ),
              const SizedBox(height: 14),
              _AiPanel(
                usage: ref.watch(aiUsageProvider).value,
                analysis: _analysis,
                analyzing: _analyzing,
                error: _aiError,
                onAnalyze: _analyze,
              ),
              const SizedBox(height: 20),

              // Trabalho cotado POR HORA: um valor fechado não se aplica. O app
              // se recusa a sugerir e avisa, em vez de chutar um número.
              if (lead.budgetHourly) ...[
                _Warning(
                  icon: Icons.schedule,
                  color: AppColors.warning,
                  text:
                      lead.bidReviewReason ??
                      'Este projeto foi cotado POR HORA. Um valor fechado não se '
                          'aplica — decida o valor você mesmo.',
                ),
                const SizedBox(height: 16),
              ],

              const Text(
                'Valor da proposta',
                style: TextStyle(fontWeight: FontWeight.w700, fontSize: 13.5),
              ),
              const SizedBox(height: 8),
              TextField(
                controller: _price,
                autofocus: true,
                keyboardType: TextInputType.number,
                inputFormatters: [
                  FilteringTextInputFormatter.allow(RegExp(r'[0-9.,]')),
                ],
                onSubmitted: (_) => _enqueue(),
                decoration: InputDecoration(
                  prefixText: 'R\$ ',
                  prefixStyle: const TextStyle(
                    fontSize: 18,
                    fontWeight: FontWeight.w700,
                  ),
                  helperText: lead.bidRule.isEmpty || lead.budgetHourly
                      ? null
                      : 'Sugestão pela regra "${lead.bidRule}". Sobrescreva à vontade.',
                  errorText: _error,
                ),
                style: const TextStyle(
                  fontSize: 18,
                  fontWeight: FontWeight.w700,
                ),
              ),

              // Propor acima da faixa NÃO é um erro — é o posicionamento.
              if (lead.bidAboveAnnounced && !lead.budgetHourly) ...[
                const SizedBox(height: 12),
                _Warning(
                  icon: Icons.trending_up,
                  color: AppColors.highlight,
                  text:
                      'Acima da faixa anunciada (${lead.budgetRaw}). '
                      'É proposital em trabalho premium: quem não pode pagar se '
                      'auto-elimina.',
                ),
              ],

              const SizedBox(height: 20),
              Row(
                children: [
                  const Text(
                    'Mensagem da proposta',
                    style: TextStyle(
                      fontWeight: FontWeight.w700,
                      fontSize: 13.5,
                    ),
                  ),
                  const Spacer(),
                  if ((ref.watch(aiUsageProvider).value?.available ?? false))
                    TextButton.icon(
                      onPressed: _drafting ? null : _draft,
                      icon: _drafting
                          ? const SizedBox(
                              width: 13,
                              height: 13,
                              child: CircularProgressIndicator(strokeWidth: 2),
                            )
                          : const Icon(Icons.auto_awesome, size: 15),
                      label: Text(
                        _drafting ? 'Redigindo...' : 'Redigir com IA',
                        style: const TextStyle(fontSize: 12),
                      ),
                    ),
                  TextButton.icon(
                    onPressed: _drafting
                        ? null
                        : () => setState(
                            () => _message.text = widget.lead.defaultMessage,
                          ),
                    icon: const Icon(Icons.restart_alt, size: 15),
                    label: const Text(
                      'Restaurar padrão',
                      style: TextStyle(fontSize: 12),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 6),
              TextField(
                controller: _message,
                maxLines: 8,
                minLines: 5,
                style: const TextStyle(fontSize: 13, height: 1.4),
                decoration: const InputDecoration(
                  helperText:
                      'Esta é a mensagem exata que o cliente vai receber. Edite à vontade.',
                ),
              ),

              const SizedBox(height: 20),
              const Text(
                'Portfólios por link',
                style: TextStyle(fontWeight: FontWeight.w700, fontSize: 13.5),
              ),
              const SizedBox(height: 8),
              _PortfolioPicker(
                selected: _portfolios,
                onToggle: (ref, on) => setState(() {
                  if (on) {
                    _portfolios.add(ref);
                  } else {
                    _portfolios.remove(ref);
                  }
                }),
              ),

              const SizedBox(height: 20),
              // Anexos: arquivos que você subiu na Workana, entregues JUNTO com os
              // portfólios por link — o cliente vê seu trabalho das duas formas.
              // Selecionados por NOME (a gambiarra de índice do v1 morreu).
              _AttachmentPicker(
                selected: _attachments,
                onToggle: (name, on) => setState(() {
                  if (on) {
                    _attachments.add(name);
                  } else {
                    _attachments.remove(name);
                  }
                }),
              ),

              const SizedBox(height: 16),
              const Text(
                'A proposta entra na fila. Nada é enviado agora — você pode '
                'enfileirar vários leads e mandar todos de uma vez.',
                style: TextStyle(fontSize: 12, color: AppColors.textMuted),
              ),
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _sending ? null : () => Navigator.of(context).pop(),
          child: const Text('Cancelar'),
        ),
        FilledButton.icon(
          onPressed: _sending ? null : _enqueue,
          icon: _sending
              ? const SizedBox(
                  width: 14,
                  height: 14,
                  child: CircularProgressIndicator(
                    strokeWidth: 2,
                    color: Colors.white,
                  ),
                )
              : const Icon(Icons.playlist_add, size: 18),
          label: const Text('Enfileirar'),
        ),
      ],
    );
  }
}

/// O contexto de que você precisa para decidir o preço em segundos.
///
/// O briefing COMPLETO (não o trecho da listagem) é buscado ao abrir e mostrado
/// aqui, numa área rolável — projetos longos não estouram o diálogo.
class _Context extends StatelessWidget {
  final Lead lead;
  final String description;
  final bool loadingDescription;
  final String? descriptionError;
  const _Context({
    required this.lead,
    required this.description,
    required this.loadingDescription,
    required this.descriptionError,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: AppColors.secondaryContainer,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 18,
            runSpacing: 6,
            children: [
              _Fact(
                label: 'Score',
                value: '${lead.score}',
                color: AppColors.forScore(lead.score),
              ),
              _Fact(label: 'Anunciado', value: lead.budgetRaw),
              _Fact(
                label: 'Concorrência',
                value: lead.bidsCount == null
                    ? '—'
                    : '${lead.bidsCount} proposta${lead.bidsCount == 1 ? '' : 's'}',
              ),
              _Fact(label: 'Publicado', value: lead.age),
              if (lead.clientHasHistory)
                _Fact(
                  label: 'Cliente',
                  value:
                      '${lead.clientRating?.toStringAsFixed(1)}★ · pagou ${lead.clientPaidPercent?.toStringAsFixed(0)}%',
                ),
            ],
          ),
          const SizedBox(height: 12),
          Row(
            children: [
              const Text(
                'Briefing',
                style: TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w700,
                  color: AppColors.textMuted,
                ),
              ),
              const SizedBox(width: 8),
              if (loadingDescription) ...[
                const SizedBox(
                  width: 11,
                  height: 11,
                  child: CircularProgressIndicator(strokeWidth: 1.6),
                ),
                const SizedBox(width: 6),
                const Text(
                  'carregando completo...',
                  style: TextStyle(fontSize: 10.5, color: AppColors.textMuted),
                ),
              ] else if (descriptionError != null)
                Expanded(
                  child: Text(
                    descriptionError!,
                    style: const TextStyle(
                      fontSize: 10.5,
                      color: AppColors.warning,
                    ),
                  ),
                ),
            ],
          ),
          const SizedBox(height: 6),
          ConstrainedBox(
            constraints: const BoxConstraints(maxHeight: 180),
            child: SingleChildScrollView(
              child: SelectableText(
                description.isEmpty ? '(sem descrição)' : description,
                style: const TextStyle(
                  fontSize: 12.5,
                  height: 1.45,
                  color: AppColors.textPrimary,
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _Fact extends StatelessWidget {
  final String label;
  final String value;
  final Color? color;
  const _Fact({required this.label, required this.value, this.color});

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    mainAxisSize: MainAxisSize.min,
    children: [
      Text(
        label,
        style: const TextStyle(fontSize: 10.5, color: AppColors.textMuted),
      ),
      Text(
        value,
        style: TextStyle(
          fontSize: 13,
          fontWeight: FontWeight.w700,
          color: color ?? AppColors.textPrimary,
        ),
      ),
    ],
  );
}

/// Escolha dos portfólios a entregar. Você marca quais vão nesta proposta.
///
/// O v1 selecionava por índice num dropdown; aqui são checkboxes com o nome de
/// cada peça. O que vai para o formulário é o índice (`external_ref`) que a
/// Workana usa no DOM.
class _PortfolioPicker extends ConsumerWidget {
  final Set<String> selected;
  final void Function(String ref, bool on) onToggle;
  const _PortfolioPicker({required this.selected, required this.onToggle});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final portfolios = ref.watch(portfoliosProvider);
    return portfolios.when(
      loading: () => const SizedBox(
        height: 32,
        child: Center(
          child: SizedBox(
            width: 16,
            height: 16,
            child: CircularProgressIndicator(strokeWidth: 2),
          ),
        ),
      ),
      error: (e, _) => Text(
        'Não foi possível carregar os portfólios: $e',
        style: const TextStyle(fontSize: 12, color: AppColors.danger),
      ),
      data: (items) {
        if (items.isEmpty) {
          return const Text(
            'Nenhum portfólio cadastrado (veja os Ajustes).',
            style: TextStyle(fontSize: 12, color: AppColors.textMuted),
          );
        }
        return Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            for (final p in items)
              FilterChip(
                label: Text(p.label),
                selected: selected.contains(p.ref),
                onSelected: (on) => onToggle(p.ref, on),
                selectedColor: AppColors.primary.withValues(alpha: 0.15),
                checkmarkColor: AppColors.primary,
              ),
          ],
        );
      },
    );
  }
}

/// Escolha dos anexos (arquivos) a entregar.
///
/// São muitos (dezenas), então tem busca. Os nomes já dizem o tipo
/// (`..._SAAS_CAPTURAS.mp4`, `..._VIDEO.mp4`), então filtrar por "saas" ou
/// "video" acha rápido. O botão de sincronizar relê a lista real da Workana —
/// substitui o sistema de índices do v1, que quebrava a cada arquivo novo.
class _AttachmentPicker extends ConsumerStatefulWidget {
  final Set<String> selected;
  final void Function(String name, bool on) onToggle;
  const _AttachmentPicker({required this.selected, required this.onToggle});

  @override
  ConsumerState<_AttachmentPicker> createState() => _AttachmentPickerState();
}

class _AttachmentPickerState extends ConsumerState<_AttachmentPicker> {
  String _filter = '';
  bool _syncing = false;

  @override
  Widget build(BuildContext context) {
    final attachments = ref.watch(attachmentsProvider);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            const Text(
              'Anexos (arquivos)',
              style: TextStyle(fontWeight: FontWeight.w700, fontSize: 13.5),
            ),
            const SizedBox(width: 8),
            Text(
              '${widget.selected.length} selecionados',
              style: const TextStyle(
                fontSize: 11.5,
                color: AppColors.textMuted,
              ),
            ),
            const Spacer(),
            TextButton.icon(
              onPressed: _syncing
                  ? null
                  : () async {
                      setState(() => _syncing = true);
                      try {
                        await ref.read(apiProvider).syncAttachments();
                        ref.invalidate(attachmentsProvider);
                      } catch (_) {}
                      if (mounted) setState(() => _syncing = false);
                    },
              icon: _syncing
                  ? const SizedBox(
                      width: 13,
                      height: 13,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.sync, size: 15),
              label: Text(
                _syncing ? 'Sincronizando...' : 'Sincronizar da Workana',
                style: const TextStyle(fontSize: 12),
              ),
            ),
          ],
        ),
        const SizedBox(height: 6),
        attachments.when(
          loading: () => const Padding(
            padding: EdgeInsets.all(8),
            child: SizedBox(
              width: 16,
              height: 16,
              child: CircularProgressIndicator(strokeWidth: 2),
            ),
          ),
          error: (e, _) => Text(
            'Erro ao carregar anexos: $e',
            style: const TextStyle(fontSize: 12, color: AppColors.danger),
          ),
          data: (all) {
            if (all.isEmpty) {
              return const Text(
                'Nenhum anexo sincronizado. Clique em "Sincronizar da Workana".',
                style: TextStyle(fontSize: 12, color: AppColors.textMuted),
              );
            }
            final filtered = _filter.isEmpty
                ? all
                : all
                      .where(
                        (f) => f.toLowerCase().contains(_filter.toLowerCase()),
                      )
                      .toList();
            return Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                SizedBox(
                  height: 38,
                  child: TextField(
                    onChanged: (v) => setState(() => _filter = v),
                    decoration: const InputDecoration(
                      isDense: true,
                      prefixIcon: Icon(Icons.search, size: 18),
                      hintText: 'filtrar (ex.: saas, video, reels)',
                      hintStyle: TextStyle(fontSize: 12),
                    ),
                    style: const TextStyle(fontSize: 12.5),
                  ),
                ),
                const SizedBox(height: 8),
                ConstrainedBox(
                  constraints: const BoxConstraints(maxHeight: 150),
                  child: SingleChildScrollView(
                    child: Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      children: [
                        for (final f in filtered)
                          FilterChip(
                            label: Text(
                              f,
                              style: const TextStyle(fontSize: 11.5),
                            ),
                            selected: widget.selected.contains(f),
                            onSelected: (on) => widget.onToggle(f, on),
                            selectedColor: AppColors.success.withValues(
                              alpha: 0.15,
                            ),
                            checkmarkColor: AppColors.success,
                            materialTapTargetSize:
                                MaterialTapTargetSize.shrinkWrap,
                          ),
                      ],
                    ),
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

/// O painel da IA: um botão para analisar o briefing e, quando pronta, a leitura
/// (tipo de serviço, realismo do orçamento, red flags) + sugestões. Some quando
/// a IA está desligada, com uma dica discreta apontando para os Ajustes.
class _AiPanel extends StatelessWidget {
  final AiUsage? usage;
  final AiAnalysis? analysis;
  final bool analyzing;
  final String? error;
  final VoidCallback onAnalyze;
  const _AiPanel({
    required this.usage,
    required this.analysis,
    required this.analyzing,
    required this.error,
    required this.onAnalyze,
  });

  static const _realism = {
    'realista': ('Orçamento realista', AppColors.success),
    'inflado': ('Orçamento inflado', AppColors.warning),
    'baixo': ('Orçamento baixo', AppColors.danger),
    'por_hora': ('Cotado por hora', AppColors.warning),
    'desconhecido': ('Orçamento indefinido', AppColors.textMuted),
  };

  @override
  Widget build(BuildContext context) {
    // IA indisponível: dica discreta, sem ocupar espaço.
    if (usage == null || !usage!.available) {
      final motivo = usage?.reason ?? 'IA desligada';
      return Row(
        children: [
          const Icon(
            Icons.auto_awesome_outlined,
            size: 15,
            color: AppColors.textMuted,
          ),
          const SizedBox(width: 6),
          Expanded(
            child: Text(
              '$motivo — dá para escrever a proposta à mão normalmente.',
              style: const TextStyle(
                fontSize: 11.5,
                color: AppColors.textMuted,
              ),
            ),
          ),
        ],
      );
    }

    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: AppColors.highlight.withValues(alpha: 0.05),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AppColors.highlight.withValues(alpha: 0.25)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Icon(
                Icons.auto_awesome,
                size: 16,
                color: AppColors.highlight,
              ),
              const SizedBox(width: 8),
              const Text(
                'Leitura da IA',
                style: TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w700,
                  color: AppColors.highlight,
                ),
              ),
              const Spacer(),
              TextButton.icon(
                onPressed: analyzing ? null : onAnalyze,
                icon: analyzing
                    ? const SizedBox(
                        width: 13,
                        height: 13,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : Icon(
                        analysis == null ? Icons.psychology : Icons.refresh,
                        size: 15,
                      ),
                label: Text(
                  analyzing
                      ? 'Analisando...'
                      : (analysis == null
                            ? 'Analisar briefing'
                            : 'Analisar de novo'),
                  style: const TextStyle(fontSize: 12),
                ),
              ),
            ],
          ),
          if (error != null)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                error!,
                style: const TextStyle(fontSize: 12, color: AppColors.danger),
              ),
            ),
          if (analysis != null) ...[
            const SizedBox(height: 6),
            Text(
              analysis!.summary,
              style: const TextStyle(fontSize: 12.5, height: 1.4),
            ),
            const SizedBox(height: 10),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                _Pill(text: analysis!.serviceType, color: AppColors.primary),
                _Pill(
                  text:
                      _realism[analysis!.budgetRealism]?.$1 ??
                      analysis!.budgetRealism,
                  color:
                      _realism[analysis!.budgetRealism]?.$2 ??
                      AppColors.textMuted,
                ),
                for (final flag in analysis!.redFlags)
                  _Pill(text: '⚠ $flag', color: AppColors.danger),
              ],
            ),
            if (analysis!.suggestedPortfolioRefs.isNotEmpty ||
                analysis!.suggestedAttachmentNames.isNotEmpty) ...[
              const SizedBox(height: 8),
              Text(
                'Sugeriu ${analysis!.suggestedPortfolioRefs.length} portfólio(s) e '
                '${analysis!.suggestedAttachmentNames.length} anexo(s) — já pré-marcados abaixo.',
                style: const TextStyle(
                  fontSize: 11.5,
                  color: AppColors.textMuted,
                ),
              ),
            ],
          ],
        ],
      ),
    );
  }
}

class _Pill extends StatelessWidget {
  final String text;
  final Color color;
  const _Pill({required this.text, required this.color});
  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
    decoration: BoxDecoration(
      color: color.withValues(alpha: 0.1),
      borderRadius: BorderRadius.circular(6),
      border: Border.all(color: color.withValues(alpha: 0.35)),
    ),
    child: Text(
      text,
      style: TextStyle(
        fontSize: 11.5,
        fontWeight: FontWeight.w600,
        color: color,
      ),
    ),
  );
}

class _Warning extends StatelessWidget {
  final IconData icon;
  final Color color;
  final String text;
  const _Warning({required this.icon, required this.color, required this.text});

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.all(10),
    decoration: BoxDecoration(
      color: color.withValues(alpha: 0.08),
      borderRadius: BorderRadius.circular(8),
      border: Border.all(color: color.withValues(alpha: 0.35)),
    ),
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Icon(icon, size: 16, color: color),
        const SizedBox(width: 8),
        Expanded(
          child: Text(
            text,
            style: TextStyle(fontSize: 12, height: 1.35, color: color),
          ),
        ),
      ],
    ),
  );
}
