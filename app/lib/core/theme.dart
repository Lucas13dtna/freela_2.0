import 'package:flutter/material.dart';

/// A identidade visual sai da MARCA, não do código.
///
/// O azul-marinho `#1A3153` é a cor que o degradê do logo atravessa no centro:
/// a lâmina vai de `#0E1B2D` (esquerda) a `#27487A` (direita) e passa
/// exatamente por ele. Todo o resto do azul do app é derivado desse matiz
/// (~214°), só mais claro — container, fundo e bordas são tons do MESMO azul em
/// vez de um cinza neutro. É isso que faz a tela inteira parecer da marca, e não
/// só os botões.
///
/// É a mesma paleta do app irmão, a MoveSet Metrics: os dois são o mesmo
/// produto em dois momentos (conseguir trabalho / acompanhar trabalho), e abrir
/// um depois do outro não pode parecer trocar de empresa.
///
/// Um marinho tão escuro é acento fraco por natureza: contra o branco ele tem
/// contraste de TEXTO (13:1), não de destaque. Por isso o que precisa gritar
/// (erro, risco, sucesso) continua vindo das cores de status abaixo, nunca da
/// primária.
abstract class AppColors {
  static const primary = Color(0xFF1A3153);
  static const primaryContainer = Color(0xFFB3C4DA);
  static const secondaryContainer = Color(0xFFEDF1F7);

  static const success = Color(0xFF2DCC9A);
  static const danger = Color(0xFFE21C64);

  /// O mesmo verde do `success` (matiz ~162°), porém mais escuro e mais denso.
  ///
  /// Existe porque a escala do score precisa de DOIS verdes: o topo (82+, o
  /// trabalho ideal) e o degrau logo abaixo (50+, empresa em animado ou
  /// institucional). Um lead bom não pode ser pintado com o marinho da marca —
  /// contra o branco ele tem contraste de texto, não de destaque, e o card
  /// ficava apagado justamente na faixa que o Lucas mais olha.
  ///
  /// A diferença entre os dois é de LUMINOSIDADE, não de matiz: lado a lado na
  /// lista eles se distinguem na hora, e a escala continua lendo como uma só
  /// rampa (verde escuro → verde claro conforme sobe).
  static const successDeep = Color(0xFF1B9E78);

  /// Âmbar de atenção: teto diário batido, orçamento inflado, sessão a expirar.
  ///
  /// Este valor vivia copiado como `Color(0xFFF0A93B)` em seis telas. Um alerta
  /// cuja cor é literal em seis arquivos é um alerta que sai de sincronia na
  /// primeira vez que alguém ajusta um deles.
  static const warning = Color(0xFFF0A93B);

  /// Roxo de "a máquina está agindo agora": IA redigindo, navegador na sua mão,
  /// proposta saindo. Deliberadamente fora da família azul — é o que o separa do
  /// cromo da interface.
  static const highlight = Color(0xFF8F00BB);

  static const surface = Colors.white;
  static const shadow = Color(0xFFA3B9CE);

  static const textPrimary = Color(0xFF1F2A37);
  static const textMuted = Color(0xFF6B7A8C);

  /// Cor do score: verde claro no topo, cinza no fundo.
  ///
  /// Os cortes espelham os PISOS das bandas do backend (`score_bands`), então a
  /// cor conta a mesma história que o número:
  ///
  ///   - **82+** `success` — só `explicativo:empresa` chega aqui. O trabalho
  ///     ideal, e o único que alcança essa faixa.
  ///   - **50+** `successDeep` — animado e institucional para empresa. Também
  ///     verde: é trabalho que ele quer, e pintar de marinho o deixava apagado
  ///     justamente na faixa que ele mais olha.
  ///   - **28+** `warning` — o meio da tabela.
  ///   - abaixo disso, cinza: edição e, no fundo, o pessoal.
  static Color forScore(int score) {
    if (score >= 82) return success;
    if (score >= 50) return successDeep;
    if (score >= 28) return warning;
    return textMuted;
  }
}

/// Sombra suave dos cards — a mesma do v1 (`ft.BoxShadow(1, 2, '#a3b9ce')`).
const kCardShadow = BoxShadow(
  color: Color(0x33A3B9CE),
  blurRadius: 6,
  offset: Offset(0, 2),
);

ThemeData buildTheme() {
  final base = ThemeData(
    useMaterial3: true,
    colorScheme: ColorScheme.fromSeed(
      seedColor: AppColors.primary,
      primary: AppColors.primary,
      primaryContainer: AppColors.primaryContainer,
      secondaryContainer: AppColors.secondaryContainer,
      surface: AppColors.surface,
      error: AppColors.danger,
    ),
    scaffoldBackgroundColor: AppColors.secondaryContainer,
  );

  return base.copyWith(
    // Sem `fontFamily`. Aqui havia `'Montserrat'`, que NUNCA foi carregada: a
    // fonte não está declarada em `pubspec.yaml` nem existe no repositório, e o
    // Flutter, diante de uma família desconhecida, cai calado no padrão do
    // sistema. O app já vinha desenhando em Segoe UI enquanto o código afirmava
    // o contrário. Para valer, os `.ttf` precisam entrar em `assets/fonts/`.
    textTheme: base.textTheme.apply(
      bodyColor: AppColors.textPrimary,
      displayColor: AppColors.textPrimary,
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        backgroundColor: AppColors.primary,
        padding: const EdgeInsets.symmetric(horizontal: 22, vertical: 14),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        foregroundColor: AppColors.primary,
        padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 14),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
        side: const BorderSide(color: AppColors.primaryContainer, width: 1.5),
      ),
    ),
    textButtonTheme: TextButtonThemeData(
      style: TextButton.styleFrom(foregroundColor: AppColors.primary),
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: Colors.white,
      border: OutlineInputBorder(
        borderRadius: BorderRadius.circular(10),
        borderSide: const BorderSide(color: AppColors.primaryContainer),
      ),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(10),
        borderSide: const BorderSide(color: AppColors.primaryContainer),
      ),
      focusedBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(10),
        borderSide: const BorderSide(color: AppColors.primary, width: 1.5),
      ),
    ),
    // Os diálogos vinham repetindo `backgroundColor` e `shape` um a um, e já
    // divergiam: o de enfileirar arredondava em 14, o de "fechou!" não
    // arredondava nada. Aqui é uma regra só.
    dialogTheme: DialogThemeData(
      backgroundColor: AppColors.surface,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
    ),
    snackBarTheme: SnackBarThemeData(
      behavior: SnackBarBehavior.floating,
      backgroundColor: AppColors.textPrimary,
      contentTextStyle: const TextStyle(color: Colors.white, fontSize: 13.5),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
    ),
    // Vários tooltips do app são explicações de duas ou três linhas (o dossiê do
    // cliente, a conta do win-rate). No padrão do Material eles saem apertados e
    // cinza-escuro; aqui ganham respiro e a cor da marca.
    tooltipTheme: TooltipThemeData(
      decoration: BoxDecoration(
        color: AppColors.textPrimary,
        borderRadius: BorderRadius.circular(8),
      ),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
      textStyle: const TextStyle(
        color: Colors.white,
        fontSize: 12,
        height: 1.45,
      ),
      waitDuration: const Duration(milliseconds: 400),
    ),
    chipTheme: ChipThemeData(
      backgroundColor: AppColors.surface,
      side: const BorderSide(color: AppColors.primaryContainer),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
      labelStyle: const TextStyle(fontSize: 12.5, color: AppColors.textPrimary),
    ),
    navigationRailTheme: NavigationRailThemeData(
      backgroundColor: AppColors.surface,
      indicatorColor: AppColors.primary.withValues(alpha: 0.12),
      selectedIconTheme: const IconThemeData(color: AppColors.primary),
      unselectedIconTheme: const IconThemeData(color: AppColors.textMuted),
      selectedLabelTextStyle: const TextStyle(
        fontSize: 12,
        fontWeight: FontWeight.w700,
        color: AppColors.primary,
      ),
      unselectedLabelTextStyle: const TextStyle(
        fontSize: 12,
        color: AppColors.textMuted,
      ),
    ),
    progressIndicatorTheme: const ProgressIndicatorThemeData(
      color: AppColors.primary,
    ),
    dividerTheme: const DividerThemeData(
      color: AppColors.primaryContainer,
      thickness: 1,
      space: 1,
    ),
  );
}

/// A marca, no tamanho pedido.
///
/// Existe para que o caminho do arquivo apareça UMA vez no app: trocar a arte é
/// trocar `assets/logo.png`, não caçar `Image.asset` espalhado por tela. O mesmo
/// arquivo alimenta o ícone do Windows, via `tools\gerar-icone.ps1`.
///
/// O logo não é tingido com a cor do tema — ele já traz o marinho da marca e o
/// degradê. Pintar por cima o achataria justamente onde ele tem forma.
class AppLogo extends StatelessWidget {
  final double size;

  const AppLogo({super.key, this.size = 28});

  @override
  Widget build(BuildContext context) => Image.asset(
    'assets/logo.png',
    width: size,
    height: size,
    filterQuality: FilterQuality.medium,
  );
}

/// O contêiner branco com sombra que todo bloco do app usa.
///
/// A mesma `BoxDecoration` de nove linhas estava copiada em oito telas, e as
/// cópias já tinham derivado entre si (raio 10 aqui, 12 ali). `accent` cobre a
/// variante com faixa colorida à esquerda — o card de lead, o item da fila e a
/// proposta no ar —, que era a mesma decoração mais um `Border(left:)`.
class AppCard extends StatelessWidget {
  final Widget child;
  final EdgeInsetsGeometry padding;
  final EdgeInsetsGeometry? margin;
  final double radius;

  /// Faixa colorida na borda esquerda. Nula, o card não tem borda.
  final Color? accent;
  final double accentWidth;

  const AppCard({
    super.key,
    required this.child,
    this.padding = const EdgeInsets.all(18),
    this.margin,
    this.radius = 12,
    this.accent,
    this.accentWidth = 5,
  });

  @override
  Widget build(BuildContext context) => Container(
    margin: margin,
    padding: padding,
    decoration: BoxDecoration(
      color: AppColors.surface,
      borderRadius: BorderRadius.circular(radius),
      boxShadow: const [kCardShadow],
      border: accent == null
          ? null
          : Border(
              left: BorderSide(color: accent!, width: accentWidth),
            ),
    ),
    child: child,
  );
}
