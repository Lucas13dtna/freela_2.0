/// Notificação nativa do Windows para lead quente.
///
/// O backend emitia `hot_lead` desde o começo e o `local_notifier` estava no
/// `pubspec.yaml`, mas nada os ligava: o evento só virava uma linha no painel
/// de atividade. Enquanto a busca era manual isso bastava — você estava olhando
/// a tela, foi você quem clicou. Com a busca automática o app passa a achar
/// coisa enquanto você faz outra coisa, e um aviso que exige olhar a tela não
/// avisa ninguém.
///
/// Clicar na notificação traz a janela para a frente. Não navega até o lead:
/// a lista já está ordenada por score, então o que acabou de chegar acima do
/// limiar está no topo — e um clique que rouba o foco e ainda muda a tela
/// debaixo de você é mais atrapalho que ajuda.
library;

import 'dart:io';

import 'package:local_notifier/local_notifier.dart';
import 'package:window_manager/window_manager.dart';

/// Só Windows tem o backend nativo aqui, e o app é Windows-only. Em qualquer
/// outra plataforma as funções viram no-op em vez de estourar.
bool get _suportado => Platform.isWindows;

bool _pronto = false;

/// Inicializa o notificador. Idempotente; chamada uma vez no boot.
///
/// Falhar aqui NÃO pode derrubar o app: notificação é conveniência, e um app
/// que não abre porque o serviço de notificação do Windows está indisponível
/// seria uma troca péssima.
Future<void> initNotifications() async {
  if (!_suportado || _pronto) return;
  try {
    await localNotifier.setup(appName: 'MoveSet Freelas');
    _pronto = true;
  } catch (_) {
    _pronto = false;
  }
}

/// Avisa que apareceu um projeto que vale a pena.
/// UMA notificacao por plataforma por ciclo, com o resumo do que apareceu.
///
/// Antes era uma por lead, com teto de cinco. Cinco notificacoes seguidas nao
/// sao cinco avisos: sao um aviso e quatro interrupcoes -- e a reacao a isso e
/// desligar a notificacao inteira, que custa justamente os leads que ela
/// existia para nao deixar passar.
///
/// O melhor lead vai no corpo porque e o que decide se voce larga o que esta
/// fazendo. "3 projetos novos" nao decide nada; "3 novos, o melhor com 88"
/// decide.
Future<void> notifyHotLeads({
  required String platform,
  required int count,
  required String bestTitle,
  required int bestScore,
}) async {
  if (!_pronto || count <= 0) return;

  final onde = platform.isEmpty ? '' : _rotulo(platform);
  final quantos = count == 1 ? '1 projeto novo' : '$count projetos novos';
  final notification = LocalNotification(
    title: onde.isEmpty ? quantos : '$onde: $quantos',
    body: count == 1 ? bestTitle : 'Melhor ($bestScore): $bestTitle',
  );

  // Trazer a janela para a frente é o único desfecho útil de um clique: o
  // motivo de você clicar é querer olhar.
  notification.onClick = () async {
    await windowManager.show();
    await windowManager.focus();
  };

  try {
    await notification.show();
  } catch (_) {
    // Uma notificação que não sai não é motivo para quebrar nada — a linha no
    // painel de atividade continua lá.
  }
}

String _rotulo(String platform) => switch (platform) {
  'workana' => 'Workana',
  'upwork' => 'Upwork',
  'contra' => 'Contra',
  _ => platform,
};
