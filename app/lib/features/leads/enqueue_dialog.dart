import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api.dart';
import '../../core/providers.dart';
import '../../core/theme.dart';
import '../../models/ai.dart';
import '../../models/lead.dart';
import '../../models/queue_item.dart';
import '../../core/money.dart';
import 'platform_tabs.dart';

/// Enfileirar uma proposta.
///
/// A tela inteira existe para uma decisão só: **o preço**. Tudo o mais é
/// contexto para você decidi-lo rápido. Não há passo de "revisar o navegador":
/// você define o valor, enfileira, e o app envia depois — em lote, no ritmo
/// configurado, enquanto você trabalha.
class EnqueueDialog extends ConsumerStatefulWidget {
  final Lead lead;

  /// Quando vem preenchido, o diálogo EDITA esta proposta em vez de criar uma.
  ///
  /// É o caminho do botão "Editar" no cartão da Fila: em vez de crescer aquele
  /// cartão com um segundo editor, reabre-se ESTE, que é onde todos os campos
  /// moram. Dois editores divergiriam na primeira vez que alguém mexesse em um
  /// deles — e os campos que só existem aqui (portfólios, anexos, e os da
  /// plataforma) ficariam inalcançáveis pelo cartão.
  final QueueItem? editando;

  const EnqueueDialog({super.key, required this.lead, this.editando});

  @override
  ConsumerState<EnqueueDialog> createState() => _EnqueueDialogState();
}

class _EnqueueDialogState extends ConsumerState<EnqueueDialog> {
  late final TextEditingController _price;
  late final TextEditingController _message;
  final Set<String> _portfolios = {}; // refs escolhidos (por link)
  final Set<String> _attachments = {}; // nomes de arquivo escolhidos

  // --- Campos do formulário da UPWORK ---
  //
  // "By project" e não "By milestone": o formulário da Upwork abre em marcos,
  // com um Milestone 1 já montado, e o default do app não pode ser o default
  // do site — seria entregar ao cliente uma estrutura que ninguém revisou.
  String _paymentMode = 'project';
  String? _duration;
  final _boost = TextEditingController(text: '0');
  // "Schedule a rate increase" — so nas vagas POR HORA. Nulos = nao encostar,
  // e e o default: a propria Upwork avisa que o termo nao pode ser mudado
  // depois de aceitar a oferta, entao e da mesma classe do valor.
  //
  // DROPDOWN, nao texto livre: no site sao dois `<select>`, e digitar diferente
  // deixaria o campo em branco no formulario. Mesmo caso da duracao — que ja
  // tinha sido corrigido, e estes dois nasceram errados por eu nao ter
  // generalizado na hora.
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
    //
    // Editando: o que JÁ está gravado na proposta. Novo: a sugestão da tabela.
    // A ordem importa — abrir uma proposta enfileirada e ver a sugestão da
    // tabela em vez do preço que você decidiu seria desfazer a sua escolha.
    final edit = widget.editando;
    final s = edit?.bidAmount ?? widget.lead.suggestedBid;
    _price = TextEditingController(text: s > 0 ? s.toStringAsFixed(0) : '');
    // A mensagem já vem montada, mas TOTALMENTE editável. Você vê e ajusta as
    // palavras exatas antes de qualquer envio a um cliente real.
    _message = TextEditingController(
      text: edit?.message.isNotEmpty == true
          ? edit!.message
          : widget.lead.defaultMessage,
    );

    if (edit != null) {
      _paymentMode = edit.paymentMode;
      _duration = edit.projectDuration.isEmpty ? null : edit.projectDuration;
      _boost.text = '${edit.boostConnects}';
    }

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
    _boost.dispose();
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

  bool get _editando => widget.editando != null;

  Future<void> _enqueue() async {
    // No Contra a candidatura não tem campo de valor, e o diálogo não o pede:
    // vai 0 (ou o que já estava gravado, ao editar uma antiga).
    final valor = _semValorNoEnvio
        ? (widget.editando?.bidAmount ?? 0)
        : double.tryParse(_price.text.replaceAll(',', '.'));
    // Exigido nos dois casos. A isenção que havia aqui era para o "aguardando
    // seu valor", que saiu com o preparo automático: uma proposta na fila é uma
    // proposta que VAI SAIR, e salvar uma edição sem valor a deixaria sair por
    // zero.
    if (valor == null || (valor <= 0 && !_semValorNoEnvio)) {
      setState(() => _error = 'Informe um valor válido.');
      return;
    }
    final limite = _limiteDaMensagem;
    if (limite != null && _message.text.length > limite) {
      setState(
        () => _error =
            'A mensagem tem ${_message.text.length} caracteres; o limite '
            'aqui é $limite.',
      );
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

    String? erro;
    if (_editando) {
      try {
        await ref
            .read(queueProvider.notifier)
            .updateDraft(
              widget.editando!.id,
              bidAmount: valor,
              message: _message.text,
              portfolioRefs: _portfolios.toList(),
              attachmentNames: _attachments.toList(),
              paymentMode: _paymentMode,
              projectDuration: _duration ?? '',
              boostConnects: int.tryParse(_boost.text.trim()) ?? 0,
            );
      } on ApiException catch (e) {
        erro = e.message;
      }
    } else {
      erro = await ref
          .read(queueProvider.notifier)
          .enqueue(
            leadId: widget.lead.id,
            bidAmount: valor,
            message: _message.text,
            portfolioRefs: _portfolios.toList(),
            attachmentNames: _attachments.toList(),
            paymentMode: _paymentMode,
            projectDuration: _duration ?? '',
            boostConnects: int.tryParse(_boost.text.trim()) ?? 0,
          );
    }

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
        content: Text(
          _editando
              ? 'Proposta atualizada. Ela continua na fila.'
              : _semValorNoEnvio
              ? 'Candidatura enfileirada.'
              : 'Enfileirado por ${formatMoney(valor, widget.lead.currency)}.',
        ),
      ),
    );
  }

  /// Esta plataforma entrega ANEXOS (arquivos) junto com a proposta?
  ///
  /// So a Workana. Na Upwork o formulario sobe arquivo do disco, e nao ha
  /// biblioteca de anexos para escolher. Lista de quem TEM, e nao um
  /// `!= upwork`: o padrao deve ser a ausencia, para uma plataforma nova nao
  /// herdar a mecanica da Workana so por ninguem ter se lembrado de exclui-la.
  bool get _temAnexos => const {'workana'}.contains(widget.lead.platform);

  /// Esta plataforma escolhe PORTFOLIOS por proposta?
  ///
  /// As duas, por mecanismos diferentes: na Workana sao cartoes no proprio
  /// formulario, identificados por indice; na Upwork sao os "Profile
  /// highlights", identificados pelo TITULO e limitados a quatro.
  ///
  /// No Contra sao os "example projects" da candidatura, tambem pelo TITULO,
  /// limitados a tres.
  bool get _temPortfolios =>
      const {'workana', 'upwork', 'contra'}.contains(widget.lead.platform);

  /// O teto da plataforma. A Upwork diz "select up to four highlights"; a
  /// Workana nao limita.
  int? get _tetoDePortfolios => switch (widget.lead.platform) {
    'upwork' => 4,
    'contra' => 3,
    _ => null,
  };

  /// A candidatura desta plataforma NAO leva valor (o Contra: so mensagem,
  /// calendario e projetos). O diálogo nem mostra o campo — pedido do Lucas
  /// em 02/10/2026: um valor que o cliente não vê é um campo a mais para
  /// preencher à toa. O valor real entra depois, no "Ganhei".
  bool get _semValorNoEnvio => widget.lead.platform == 'contra';

  /// O limite do editor da plataforma. O Contra corta em 1500 caracteres, e
  /// uma candidatura truncada no meio da frase e pior que uma recusada aqui.
  int? get _limiteDaMensagem => widget.lead.platform == 'contra' ? 1500 : null;

  /// O tamanho que a IA tem ordem de respeitar — o MESMO número de
  /// `ai.draft_max_chars` no backend: o ajuste da plataforma, senão o global,
  /// e no Contra nunca acima do editor (1500 - 200 de margem). Não bloqueia o
  /// envio: é a meta, e o contador mostra quando a redação passou dela.
  int? get _tamanhoAlvo {
    final s = ref.watch(settingsProvider).value;
    if (s == null) return null;
    final over =
        ((s['platform_settings'] as Map?)?[widget.lead.platform] as Map?) ??
        const {};
    final bruto = over.containsKey('ai_draft_max_chars')
        ? over['ai_draft_max_chars']
        : s['ai_draft_max_chars'];
    final escolhido = (bruto as num?)?.toInt() ?? 0;
    final editor = _limiteDaMensagem;
    final tetos = [
      if (escolhido > 0) escolhido,
      if (editor != null) editor - 200,
    ];
    if (tetos.isEmpty) return null;
    return tetos.reduce((a, b) => a < b ? a : b);
  }

  /// Esta plataforma tem os campos extras de formulário da Upwork?
  ///
  /// Mesma disciplina dos entregáveis: lista de quem TEM. Um campo mostrado na
  /// plataforma errada é uma caixa que você preenche e que o adapter ignora.
  bool get _temCamposUpwork => widget.lead.platform == 'upwork';

  /// As durações que o app VIU no site, gravadas pela última conferência.
  ///
  /// Começam nos quatro rótulos padrão da Upwork e são sobrescritas pelo que o
  /// app ler de lá — no "Conferir no site" ou no primeiro envio. É a diferença
  /// entre um campo que se corrige sozinho e uma lista minha que envelhece em
  /// silêncio.
  List<String> get _duracoes => _opcoesAprendidas('upwork_duration_options');

  /// As opções que o app VIU no site, gravadas pela última conferência.
  ///
  /// Os três dropdowns da Upwork são componentes Vue: as opções não existem no
  /// DOM até alguém abrir. Em vez de uma lista escrita aqui — que envelhece em
  /// silêncio —, o app abre o dropdown no site e grava o que leu. Toda passagem
  /// pelo formulário aprende: a conferência E o envio. Enquanto só a
  /// conferência aprendia, quem escoasse a fila direto ficava com os campos
  /// vazios para sempre.
  List<String> _opcoesAprendidas(String chave) {
    final s = ref.watch(settingsProvider).value;
    return ((s?[chave] as List?) ?? const []).map((e) => '$e').toList();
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

              if (!_semValorNoEnvio) ...[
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
                    prefixText: moneyPrefix(widget.lead.currency),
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
              ],

              if (_error != null && _semValorNoEnvio) ...[
                Text(
                  _error!,
                  style: const TextStyle(fontSize: 12, color: AppColors.danger),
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
              _ContadorDeCaracteres(
                controller: _message,
                alvo: _tamanhoAlvo,
                drafting: _drafting,
              ),

              // Portfólios e anexos são conceitos da WORKANA, não do app.
              //
              // O `external_ref` de um portfólio é o índice que a Workana usa
              // no DOM DELA; os anexos são a biblioteca de arquivos DELA. Nada
              // disso existe na Upwork: lá o formulário sobe arquivo do disco,
              // e o portfólio vive no perfil, sem seleção por proposta.
              //
              // Esconder não é cosmético: são caixas que você marca achando que
              // serão entregues, e que o adapter da outra plataforma ignora.
              if (_temCamposUpwork) ...[
                const SizedBox(height: 20),
                const Text(
                  'Formulário da Upwork',
                  style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700),
                ),
                const SizedBox(height: 2),
                const Text(
                  'Campos que só existem lá. O app preenche; você confere.',
                  style: TextStyle(fontSize: 11.5, color: AppColors.textMuted),
                ),
                const SizedBox(height: 10),
                Row(
                  children: [
                    Expanded(
                      child: DropdownButtonFormField<String>(
                        initialValue: _paymentMode,
                        isDense: true,
                        decoration: const InputDecoration(
                          labelText: 'Como receber',
                          helperText:
                              'O site abre em marcos; o app usa projeto.',
                          helperMaxLines: 2,
                        ),
                        items: const [
                          DropdownMenuItem(
                            value: 'project',
                            child: Text(
                              'Por projeto',
                              style: TextStyle(fontSize: 13),
                            ),
                          ),
                          DropdownMenuItem(
                            value: 'milestone',
                            child: Text(
                              'Por marcos',
                              style: TextStyle(fontSize: 13),
                            ),
                          ),
                        ],
                        onChanged: (v) =>
                            setState(() => _paymentMode = v ?? 'project'),
                      ),
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: DropdownButtonFormField<String>(
                        // As opções vêm do PRÓPRIO site: o app abre o dropdown
                        // da Upwork, lê os rótulos e os grava — na conferência
                        // e no envio.
                        // Era um campo de texto livre, e digitar diferente do
                        // site deixava o campo em branco no formulário.
                        initialValue: _duracoes.contains(_duration)
                            ? _duration
                            : null,
                        isDense: true,
                        isExpanded: true,
                        decoration: const InputDecoration(
                          labelText: 'Duração',
                          helperText: 'Em branco = o app não mexe no campo.',
                          helperMaxLines: 2,
                        ),
                        items: [
                          const DropdownMenuItem(
                            value: null,
                            child: Text(
                              '— não preencher',
                              style: TextStyle(fontSize: 13),
                            ),
                          ),
                          for (final d in _duracoes)
                            DropdownMenuItem(
                              value: d,
                              child: Text(
                                d,
                                style: const TextStyle(fontSize: 13),
                              ),
                            ),
                        ],
                        onChanged: (v) => setState(() => _duration = v),
                      ),
                    ),
                    const SizedBox(width: 12),
                    SizedBox(
                      width: 110,
                      child: TextField(
                        controller: _boost,
                        keyboardType: TextInputType.number,
                        decoration: const InputDecoration(
                          labelText: 'Boost',
                          helperText: '0 = sem lance.',
                          helperMaxLines: 2,
                          isDense: true,
                        ),
                      ),
                    ),
                  ],
                ),
                // O "Schedule a rate increase" NÃO tem campo aqui de
                // propósito: o app sempre recusa o aumento, escolhendo "Never"
                // no formulário.
                //
                // Decidido em 09/09/2026, depois de envios reais travarem. Não
                // encostar no campo não era o mesmo que recusar — a Upwork
                // valida a frequência —, e recusar é a escolha certa por si só:
                // ela avisa que o termo não pode ser mudado depois que você
                // aceita a oferta. Um compromisso irreversível é da mesma
                // classe do valor, e valor não sai daqui sem você digitar.
                //
                // Os dois dropdowns que existiam aqui saíram junto: com o
                // adapter sempre escolhendo "Never", eles seriam dois campos
                // preenchidos em vão.
              ],

              if (_temPortfolios) ...[
                const SizedBox(height: 20),
                Row(
                  children: [
                    Text(
                      widget.lead.platform == 'upwork'
                          ? 'Portfólios (Profile highlights)'
                          : 'Portfólios por link',
                      style: const TextStyle(
                        fontWeight: FontWeight.w700,
                        fontSize: 13.5,
                      ),
                    ),
                    if (_tetoDePortfolios != null) ...[
                      const SizedBox(width: 8),
                      Text(
                        '${_portfolios.length}/$_tetoDePortfolios',
                        style: TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w700,
                          color: _portfolios.length > _tetoDePortfolios!
                              ? AppColors.danger
                              : AppColors.textMuted,
                        ),
                      ),
                    ],
                  ],
                ),
                if (_tetoDePortfolios != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 2),
                    child: Text(
                      '${platformInfo(widget.lead.platform).label} aceita no '
                      'máximo $_tetoDePortfolios por proposta.',
                      style: TextStyle(
                        fontSize: 11.5,
                        color: AppColors.textMuted,
                      ),
                    ),
                  ),
                const SizedBox(height: 8),
                _PortfolioPicker(
                  platform: widget.lead.platform,
                  selected: _portfolios,
                  onToggle: (ref, on) => setState(() {
                    if (on) {
                      _portfolios.add(ref);
                    } else {
                      _portfolios.remove(ref);
                    }
                  }),
                ),
              ],

              if (_temAnexos) ...[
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
              ],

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
              : Icon(_editando ? Icons.check : Icons.playlist_add, size: 18),
          label: Text(_editando ? 'Salvar' : 'Enfileirar'),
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
  /// A plataforma DESTE lead. Filtra a lista.
  ///
  /// Sem o filtro, as duas listas apareceriam misturadas e escolher uma peça
  /// da Workana numa proposta da Upwork mandaria uma referência que não existe
  /// lá — o adapter procuraria por um título inexistente e a proposta sairia
  /// sem portfólio nenhum, sem erro visível.
  final String platform;
  final Set<String> selected;
  final void Function(String ref, bool on) onToggle;
  const _PortfolioPicker({
    required this.platform,
    required this.selected,
    required this.onToggle,
  });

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
      data: (todos) {
        final items = todos.where((p) => p.platform == platform).toList();
        if (items.isEmpty) {
          return Text(
            'Nenhum portfólio da $platform cadastrado. Sincronize nos Ajustes.',
            style: const TextStyle(fontSize: 12, color: AppColors.textMuted),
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
                      } catch (e) {
                        // Engolido, o erro sumia: o botão só parava de girar.
                        ref
                            .read(activityLogProvider.notifier)
                            .add('Falha ao sincronizar anexos: $e');
                      }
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
            final nomes = [for (final a in all) a.name];
            final filtered = _filter.isEmpty
                ? nomes
                : nomes
                      .where(
                        (f) => f.toLowerCase().contains(_filter.toLowerCase()),
                      )
                      .toList();
            // Os GRUPOS, na ordem em que aparecem: um clique marca todos os
            // arquivos do sufixo. Os chips de arquivo abaixo ficam para o
            // ajuste fino (desmarcar um do grupo, somar um de fora).
            final grupos = <String, List<String>>{};
            for (final a in all) {
              grupos.putIfAbsent(a.suffix, () => []).add(a.name);
            }
            return Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Wrap(
                  spacing: 6,
                  runSpacing: 6,
                  children: [
                    for (final g in grupos.entries)
                      FilterChip(
                        avatar: const Icon(Icons.folder_outlined, size: 15),
                        label: Text(
                          '${g.key.isEmpty ? 'sem sufixo' : g.key} '
                          '(${g.value.length})',
                          style: const TextStyle(
                            fontSize: 11.5,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                        selected: g.value.every(widget.selected.contains),
                        onSelected: (on) {
                          for (final nome in g.value) {
                            widget.onToggle(nome, on);
                          }
                        },
                        selectedColor: AppColors.primary.withValues(
                          alpha: 0.15,
                        ),
                        materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
                      ),
                  ],
                ),
                const SizedBox(height: 8),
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
            // Os portfólios PRIMEIRO: escolhê-los é a função principal da
            // análise. O resto é leitura de apoio, curta.
            const SizedBox(height: 6),
            Text(
              analysis!.suggestedPortfolioRefs.isEmpty &&
                      analysis!.suggestedAttachmentNames.isEmpty
                  ? 'Nenhum portfólio do catálogo casa com esta vaga.'
                  : 'Sugeriu ${analysis!.suggestedPortfolioRefs.length} portfólio(s)'
                        '${analysis!.suggestedAttachmentSuffix.isEmpty ? '' : ' e o grupo '
                                  '${analysis!.suggestedAttachmentSuffix} '
                                  '(${analysis!.suggestedAttachmentNames.length} anexo(s))'}'
                        ' — já pré-marcados abaixo.',
              style: const TextStyle(
                fontSize: 12.5,
                fontWeight: FontWeight.w600,
              ),
            ),
            const SizedBox(height: 8),
            Text.rich(
              TextSpan(
                children: [
                  const TextSpan(
                    text: 'Entrega: ',
                    style: TextStyle(fontWeight: FontWeight.w700),
                  ),
                  TextSpan(text: analysis!.summary),
                ],
              ),
              style: const TextStyle(fontSize: 12.5, height: 1.4),
            ),
            const SizedBox(height: 8),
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
              ],
            ),
            // Pontos de atenção em lista, não em pílulas: são frases, e uma
            // frase numa pílula quebra em pedaços ilegíveis.
            for (final flag in analysis!.redFlags)
              Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Icon(
                      Icons.warning_amber_rounded,
                      size: 15,
                      color: AppColors.danger,
                    ),
                    const SizedBox(width: 6),
                    Expanded(
                      child: Text(
                        flag,
                        style: const TextStyle(
                          fontSize: 12,
                          height: 1.35,
                          color: AppColors.danger,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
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

/// "640 / 700 caracteres" sob a mensagem, em vermelho quando passa da meta.
///
/// Existe porque a IA desobedecia o tamanho em silêncio (750 a 1.150
/// caracteres contra 700 pedidos, medido em 02/10/2026) e nada na tela
/// mostrava. Escuta o controller: reconstrói só esta linha a cada pedaço do
/// streaming, não o diálogo.
class _ContadorDeCaracteres extends StatelessWidget {
  final TextEditingController controller;
  final int? alvo;
  final bool drafting;
  const _ContadorDeCaracteres({
    required this.controller,
    required this.alvo,
    required this.drafting,
  });

  @override
  Widget build(BuildContext context) =>
      ValueListenableBuilder<TextEditingValue>(
        valueListenable: controller,
        builder: (context, valor, _) {
          final n = valor.text.length;
          final passou = alvo != null && n > alvo! && !drafting;
          return Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Row(
              children: [
                if (passou)
                  Expanded(
                    child: Text(
                      'Passou do tamanho definido nos Ajustes em ${n - alvo!} '
                      'caracteres. Encurte, ou redija de novo.',
                      style: const TextStyle(
                        fontSize: 11.5,
                        color: AppColors.danger,
                      ),
                    ),
                  )
                else
                  const Spacer(),
                Text(
                  alvo == null ? '$n caracteres' : '$n / $alvo caracteres',
                  style: TextStyle(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w700,
                    color: passou ? AppColors.danger : AppColors.textMuted,
                  ),
                ),
              ],
            ),
          );
        },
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
