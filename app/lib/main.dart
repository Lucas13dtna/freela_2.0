import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:window_manager/window_manager.dart';

import 'core/notifications.dart';
import 'core/providers.dart';
import 'core/theme.dart';
import 'features/shell/app_shell.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await windowManager.ensureInitialized();
  // Falhar aqui nao derruba o app: a funcao engole o erro e as notificacoes
  // viram no-op. Notificacao e conveniencia; nao abrir o app nao e.
  await initNotifications();

  // O v1 travava a janela em 1000x792 e usava alturas fixas de 595px — por isso
  // nada podia ser redimensionado. Aqui a janela é redimensionável de verdade.
  //
  // Dimensões em pixels LÓGICOS: o Windows multiplica pela escala do monitor.
  // Numa tela 1920x1080 a 125% sobram ~1229x653 lógicos, então os antigos
  // 1360x880 (mínimo 1024x700) nasciam maiores que a tela — o mínimo de 700 de
  // altura sozinho já não cabia. Estes valores cabem, e a janela continua
  // redimensionável e maximizável para quem tiver mais espaço.
  await windowManager.waitUntilReadyToShow(
    const WindowOptions(
      size: Size(1180, 640),
      minimumSize: Size(900, 560),
      center: true,
      title: 'MoveSet Freelas',
    ),
    () async {
      await windowManager.show();
      await windowManager.focus();
    },
  );

  runApp(const ProviderScope(child: FreelaApp()));
}

class FreelaApp extends StatelessWidget {
  const FreelaApp({super.key});

  @override
  Widget build(BuildContext context) => MaterialApp(
    title: 'MoveSet Freelas',
    debugShowCheckedModeBanner: false,
    theme: buildTheme(),
    home: const _Boot(),
  );
}

/// Sobe o backend antes de mostrar a interface.
///
/// Se ele não subir, a tela DIZ o que houve — em vez de abrir uma UI quebrada
/// que falha em silêncio, como o v1 fazia quando o Selenium não iniciava.
class _Boot extends ConsumerStatefulWidget {
  const _Boot();

  @override
  ConsumerState<_Boot> createState() => _BootState();
}

class _BootState extends ConsumerState<_Boot> with WindowListener {
  Future<void>? _boot;

  @override
  void initState() {
    super.initState();
    windowManager.addListener(this);
    windowManager.setPreventClose(true);
    _boot = _start();
  }

  Future<void> _start() async {
    await ref
        .read(backendProvider)
        .start(
          onLog: (l) {
            if (l.isNotEmpty) {
              ref.read(activityLogProvider.notifier).add(l);
            }
          },
        );
  }

  /// Mata o backend ao fechar a janela — e o backend, no seu lifespan, fecha o
  /// Chrome. O v1 deixava processos órfãos.
  @override
  void onWindowClose() async {
    await ref.read(backendProvider).stop();
    await windowManager.destroy();
  }

  @override
  void dispose() {
    windowManager.removeListener(this);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<void>(
      future: _boot,
      builder: (context, snap) {
        if (snap.connectionState != ConnectionState.done) {
          return const Scaffold(
            body: Center(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  AppLogo(size: 56),
                  SizedBox(height: 26),
                  Text(
                    'MoveSet Freelas',
                    style: TextStyle(fontSize: 17, fontWeight: FontWeight.w800),
                  ),
                  SizedBox(height: 22),
                  CircularProgressIndicator(),
                  SizedBox(height: 20),
                  Text(
                    'Iniciando o backend...',
                    style: TextStyle(color: AppColors.textMuted),
                  ),
                ],
              ),
            ),
          );
        }

        if (snap.hasError) {
          return Scaffold(
            body: Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 560),
                child: AppCard(
                  padding: const EdgeInsets.all(28),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      const Icon(
                        Icons.power_off,
                        size: 44,
                        color: AppColors.danger,
                      ),
                      const SizedBox(height: 14),
                      const Text(
                        'O backend não subiu',
                        style: TextStyle(
                          fontSize: 18,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      const SizedBox(height: 12),
                      SelectableText(
                        '${snap.error}',
                        textAlign: TextAlign.center,
                        style: const TextStyle(
                          color: AppColors.textMuted,
                          height: 1.5,
                        ),
                      ),
                      const SizedBox(height: 20),
                      FilledButton(
                        onPressed: () => setState(() => _boot = _start()),
                        child: const Text('Tentar de novo'),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          );
        }

        return const AppShell();
      },
    );
  }
}
