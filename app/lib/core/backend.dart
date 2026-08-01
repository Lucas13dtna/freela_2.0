import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

/// Sobe o backend Python como processo filho e espera ele responder.
///
/// Em desenvolvimento, procura o `.venv` do backend na árvore do projeto.
/// Empacotado, procura o executável do PyInstaller ao lado do .exe.
///
/// O v1 morria mal: `sys.exit(0)` era enfileirado numa worker thread e nem
/// sempre matava o Chrome. Aqui o processo filho é morto explicitamente no
/// shutdown, e o backend fecha o navegador no seu próprio lifespan.
class BackendSupervisor {
  Process? _process;
  final int _port = 8765;

  int get port => _port;
  String get baseUrl => 'http://127.0.0.1:$_port';
  String get wsUrl => 'ws://127.0.0.1:$_port/ws';

  /// True quando o backend já estava rodando (dev: `uvicorn --reload` à parte).
  bool _adopted = false;

  /// Onde procuramos o backend. Guardado para a mensagem de erro poder dizer
  /// exatamente onde olhou — em vez de um "falhou" genérico como o v1 fazia.
  final List<String> _searched = [];

  Future<void> start({void Function(String)? onLog}) async {
    if (await _ping()) {
      _adopted = true;
      onLog?.call('Backend já estava no ar em $baseUrl — reaproveitando.');
      return;
    }

    _searched.clear();
    final exe = _findBackendExecutable();
    if (exe == null) {
      throw StateError(
        'Não encontrei o backend Python.\n\n'
        'Procurei em:\n${_searched.map((p) => '  • $p').join('\n')}\n\n'
        'Se as dependências ainda não foram instaladas:\n'
        '  cd backend\n'
        '  python -m venv .venv\n'
        '  .venv\\Scripts\\pip install -e .\n\n'
        'A automação usa o Google Chrome instalado na máquina — não há\n'
        'navegador para baixar, mas o Chrome precisa existir.',
      );
    }

    onLog?.call('Iniciando backend: ${exe.executable}');
    _process = await Process.start(
      exe.executable,
      exe.args,
      workingDirectory: exe.workingDirectory,
    );

    _process!.stdout
        .transform(utf8.decoder)
        .listen((l) => onLog?.call(l.trim()));
    _process!.stderr
        .transform(utf8.decoder)
        .listen((l) => onLog?.call(l.trim()));

    // Espera o /health responder. Sem isso, a UI abriria numa tela quebrada.
    final deadline = DateTime.now().add(const Duration(seconds: 40));
    while (DateTime.now().isBefore(deadline)) {
      if (await _ping()) {
        onLog?.call('Backend pronto.');
        return;
      }
      await Future<void>.delayed(const Duration(milliseconds: 400));
    }
    throw StateError('O backend não respondeu em 40s.');
  }

  Future<bool> _ping() async {
    try {
      final r = await http
          .get(Uri.parse('$baseUrl/health'))
          .timeout(const Duration(milliseconds: 800));
      return r.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  /// Encerra o backend — fechando o NAVEGADOR com graça antes.
  ///
  /// Isto é o que preserva o login da Workana entre execuções. O Chromium só
  /// grava os cookies no disco quando fecha direito, e no Windows não existe
  /// SIGTERM: `Process.kill()` é um TerminateProcess, então o lifespan de
  /// shutdown do uvicorn NUNCA roda. Antes, o Chromium sobrevivia como órfão
  /// segurando o lock do perfil — e a Workana pedia login toda vez, mesmo com a
  /// sessão salva e válida no disco.
  ///
  /// Com o `/shutdown` fechando o navegador primeiro, matar o Python depois é
  /// inofensivo. Mesmo em modo dev (backend adotado) vale a pena pedir: o
  /// navegador é do backend, não nosso.
  Future<void> stop() async {
    try {
      await http
          .post(Uri.parse('$baseUrl/shutdown'))
          .timeout(const Duration(seconds: 15));
    } catch (_) {
      // Backend já caiu, ou não respondeu: seguimos para o kill de qualquer
      // forma. A limpeza de órfãos no próximo start é a rede de segurança.
    }
    // Não matamos um backend que não fomos nós que subimos.
    if (_adopted) {
      return;
    }
    _process?.kill();
    _process = null;
  }

  _BackendExe? _findBackendExecutable() {
    final exeDir = File(Platform.resolvedExecutable).parent;

    // 1) Empacotado: freela-backend.exe ao lado do app.
    final packaged = File('${exeDir.path}\\backend\\freela-backend.exe');
    _searched.add(packaged.path);
    if (packaged.existsSync()) {
      return _BackendExe(packaged.path, const [], exeDir.path);
    }

    // 2) Desenvolvimento: procura `backend/.venv` subindo a árvore.
    //
    // Precisa partir do EXECUTÁVEL, não do diretório atual. Ao clicar no .exe
    // pelo Explorer, o diretório atual vira a pasta do binário
    // (app/build/windows/x64/runner/Debug) — seis níveis abaixo da raiz do
    // projeto. Uma versão anterior subia a partir de `Directory.current` e por
    // apenas 5 níveis: funcionava quando rodado do terminal e quebrava no
    // duplo-clique.
    for (final origem in {exeDir.path, Directory.current.path}) {
      var dir = Directory(origem);
      for (var i = 0; i < 8; i++) {
        final venv = File('${dir.path}\\backend\\.venv\\Scripts\\python.exe');
        _searched.add(venv.path);
        if (venv.existsSync()) {
          return _BackendExe(venv.path, [
            '-m',
            'uvicorn',
            'freela.main:app',
            '--port',
            '$_port',
            '--host',
            '127.0.0.1',
          ], '${dir.path}\\backend');
        }
        final parent = dir.parent;
        if (parent.path == dir.path) break;
        dir = parent;
      }
    }
    return null;
  }
}

class _BackendExe {
  final String executable;
  final List<String> args;
  final String workingDirectory;
  const _BackendExe(this.executable, this.args, this.workingDirectory);
}
