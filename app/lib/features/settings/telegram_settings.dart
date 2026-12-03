/// Aviso no celular, pelo Telegram.
///
/// O mesmo aviso de "projetos novos" da notificação do Windows, com o mesmo
/// critério ("Avisar acima de", na Busca automática), só que chega no
/// telefone. Quem manda é o backend (`services/telegram.py`).
///
/// O token do bot é segredo, como a chave da API: o backend devolve só o
/// marcador `__KEEP__`, e o campo volta em branco. Campo vazio ao salvar =
/// não mexer no token guardado.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/providers.dart';
import '../../core/theme.dart';
import 'settings_screen.dart';

const _secretKept = '__KEEP__';

class TelegramSettings extends ConsumerStatefulWidget {
  final Map<String, dynamic> values;
  const TelegramSettings({super.key, required this.values});

  @override
  ConsumerState<TelegramSettings> createState() => _TelegramSettingsState();
}

class _TelegramSettingsState extends ConsumerState<TelegramSettings> {
  final _token = TextEditingController();
  late bool _ligado;
  bool _testando = false;

  @override
  void initState() {
    super.initState();
    _ligado = (widget.values['telegram_enabled'] as bool?) ?? false;
  }

  @override
  void dispose() {
    _token.dispose();
    super.dispose();
  }

  bool get _temToken =>
      _token.text.trim().isNotEmpty ||
      widget.values['telegram_bot_token'] == _secretKept;

  bool get _conectado =>
      ((widget.values['telegram_chat_id'] as String?) ?? '').isNotEmpty;

  Map<String, dynamic> _valores() => {
    'telegram_enabled': _ligado,
    if (_token.text.trim().isNotEmpty)
      'telegram_bot_token': _token.text.trim(),
  };

  Future<void> _conectarETestar() async {
    setState(() => _testando = true);
    final api = ref.read(apiProvider);
    final aviso = ScaffoldMessenger.of(context);
    try {
      // Salva antes: o teste lê o token do banco, e quem acabou de colar o
      // token espera que o botão de testar já use ele. Testar também liga o
      // aviso — testar e deixar desligado não é o que ninguém quer.
      await api.patchSettings({..._valores(), 'telegram_enabled': true});
      await api.testTelegram();
      _token.clear();
      setState(() => _ligado = true);
      ref.invalidate(settingsProvider);
      aviso.showSnackBar(
        const SnackBar(
          content: Text('Conectado. Confira a mensagem de teste no Telegram.'),
        ),
      );
    } catch (e) {
      ref.invalidate(settingsProvider);
      aviso.showSnackBar(SnackBar(content: Text('$e')));
    } finally {
      if (mounted) setState(() => _testando = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return SettingsCard(
      title: 'Aviso no celular (Telegram)',
      subtitle:
          'Os projetos novos que passam do "Avisar acima de" da Busca '
          'automática chegam também no seu Telegram. Tocando num projeto, '
          'você analisa, redige com a IA, escolhe portfólios e envia pelo '
          'celular (sempre com confirmação). Mande /novos ao bot para ver os '
          'melhores abertos. O app precisa estar aberto no PC.',
      children: [
        const _Passos(),
        const SizedBox(height: 14),
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            SizedBox(
              width: 360,
              child: TextField(
                controller: _token,
                obscureText: true,
                onChanged: (_) => setState(() {}),
                decoration: InputDecoration(
                  labelText: 'Token do bot',
                  helperText:
                      widget.values['telegram_bot_token'] == _secretKept
                      ? 'Já configurado. Cole outro só para trocar.'
                      : 'O @BotFather manda algo como 123456:ABC-xyz…',
                ),
              ),
            ),
            const SizedBox(width: 12),
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: FilledButton.icon(
                icon: _testando
                    ? const SizedBox(
                        width: 14,
                        height: 14,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.send_outlined, size: 16),
                label: const Text('Conectar e testar'),
                onPressed: _testando || !_temToken ? null : _conectarETestar,
              ),
            ),
          ],
        ),
        const SizedBox(height: 4),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          title: const Text(
            'Mandar os avisos para o celular',
            style: TextStyle(fontSize: 14),
          ),
          subtitle: Text(
            !_conectado
                ? 'Ainda não conectado.'
                : (_ligado
                      ? 'Conectado e ligado.'
                      : 'Conectado, mas desligado.'),
            style: TextStyle(
              fontSize: 12,
              color: _conectado && _ligado
                  ? AppColors.success
                  : AppColors.textMuted,
            ),
          ),
          value: _ligado,
          onChanged: _conectado
              ? (v) {
                  setState(() => _ligado = v);
                  saveSettings(context, ref, {'telegram_enabled': v});
                }
              : null,
        ),
      ],
    );
  }
}

class _Passos extends StatelessWidget {
  const _Passos();

  @override
  Widget build(BuildContext context) {
    const estilo = TextStyle(fontSize: 12.5, height: 1.5);
    return const Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          '1. No Telegram, abra o @BotFather, mande /newbot e escolha um nome.',
          style: estilo,
        ),
        Text('2. Copie o token que ele devolve e cole aqui embaixo.', style: estilo),
        Text(
          '3. Abra o bot que você criou e toque em Iniciar (ou mande /start).',
          style: estilo,
        ),
        Text('4. Toque em "Conectar e testar".', style: estilo),
      ],
    );
  }
}
