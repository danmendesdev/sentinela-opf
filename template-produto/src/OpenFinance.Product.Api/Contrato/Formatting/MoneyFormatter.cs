using System.Diagnostics.CodeAnalysis;
using System.Globalization;

namespace OpenFinance.Product.Api.Contrato.Formatting;

/// <summary>
/// Valores monetários como string, com no mínimo 2 e no máximo 4 casas decimais
/// e até 15 dígitos inteiros (padrão da especificação: ^-?\d{1,15}\.\d{2,4}$).
/// </summary>
public static class MoneyFormatter
{
    private const decimal MaxAbsolute = 999_999_999_999_999.9999m;

    /// <summary>
    /// Formata o valor. Devolve false, sem expor o valor, quando ele não cabe no formato:
    /// negativo em campo que não aceita sinal, ou mais de 15 dígitos inteiros.
    /// </summary>
    public static bool TryFormat(decimal amount, bool allowNegative, [NotNullWhen(true)] out string? formatted)
    {
        var rounded = decimal.Round(amount, 4, MidpointRounding.AwayFromZero);
        if (rounded == 0m)
        {
            rounded = 0m; // normaliza -0,0000 para 0
        }

        if ((!allowNegative && rounded < 0m) || Math.Abs(rounded) > MaxAbsolute)
        {
            formatted = null;
            return false;
        }

        formatted = rounded.ToString("0.00##", CultureInfo.InvariantCulture);
        return true;
    }
}
