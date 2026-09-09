/// Formatação de dinheiro por moeda.
///
/// Existe porque o app deixou de ter uma moeda só. Enquanto era tudo Workana,
/// um `'R\$ ${valor.toStringAsFixed(0)}'` espalhado pelas telas estava certo;
/// com a Upwork cobrando em dólar, cada um desses lugares vira uma mentira
/// silenciosa — um valor em USD escrito com "R$" na frente não quebra nada,
/// só engana quem lê.
///
/// O separador de milhar segue a MOEDA, não a locale da máquina. Espelha
/// `services/money.py` no backend de propósito: o mesmo número precisa aparecer
/// igual na tela e na proposta que o cliente recebe.
library;

const _symbols = <String, String>{'BRL': r'R$', 'USD': r'US$', 'EUR': '€'};

/// Milhar e decimal, por moeda. Em real o ponto é milhar e a vírgula é decimal;
/// em dólar é exatamente o contrário.
const _separators = <String, (String, String)>{
  'BRL': ('.', ','),
  'EUR': ('.', ','),
  'USD': (',', '.'),
};

/// `moneySymbol('USD')` → `US$`. Uma moeda desconhecida devolve o próprio
/// código ("JPY"), que é feio mas honesto — melhor que assumir o símbolo errado.
String moneySymbol(String currency) => _symbols[currency] ?? currency;

/// O prefixo de um campo de entrada: `'US\$ '`.
String moneyPrefix(String currency) => '${moneySymbol(currency)} ';

/// `formatMoney(2500, 'BRL')` → `R$ 2.500`.
/// `formatMoney(1200, 'USD')` → `US$ 1,200`.
String formatMoney(double value, String currency, {int decimals = 0}) {
  return '${moneySymbol(currency)} ${formatAmount(value, currency, decimals: decimals)}';
}

/// O número sem o símbolo — para campos que já mostram o prefixo à parte.
String formatAmount(double value, String currency, {int decimals = 0}) {
  final (milhar, decimal) = _separators[currency] ?? (',', '.');

  final fixo = value.toStringAsFixed(decimals);
  final partes = fixo.split('.');
  final inteiro = partes[0];
  final negativo = inteiro.startsWith('-');
  final digitos = negativo ? inteiro.substring(1) : inteiro;

  // Agrupa de trás para frente, de três em três.
  final buffer = StringBuffer();
  for (var i = 0; i < digitos.length; i++) {
    if (i > 0 && (digitos.length - i) % 3 == 0) buffer.write(milhar);
    buffer.write(digitos[i]);
  }

  final corpo = '${negativo ? '-' : ''}$buffer';
  return partes.length > 1 ? '$corpo$decimal${partes[1]}' : corpo;
}
