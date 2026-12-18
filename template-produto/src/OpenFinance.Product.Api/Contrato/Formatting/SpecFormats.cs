using System.Text.RegularExpressions;

namespace OpenFinance.Product.Api.Contrato.Formatting;

/// <summary>
/// Validações de formato tiradas dos padrões (pattern) da especificação.
/// </summary>
public static class SpecFormats
{
    // \z em vez de $: no .NET, $ aceita uma quebra de linha no final; na especificação (ECMAScript), não.
    private static readonly Regex ResourceIdRegex =
        new("^[a-zA-Z0-9][a-zA-Z0-9-]{0,99}\\z", RegexOptions.CultureInvariant);

    /// <summary>accountId, transactionId: ^[a-zA-Z0-9][a-zA-Z0-9-]{0,99}$.</summary>
    public static bool IsResourceId(string? value) => value is not null && ResourceIdRegex.IsMatch(value);

    /// <summary>Só dígitos, com tamanho entre os limites (compeCode, branchCode, number, CNPJ, CPF).</summary>
    public static bool IsDigits(string? value, int minLength, int maxLength) =>
        value is not null
        && value.Length >= minLength
        && value.Length <= maxLength
        && value.All(char.IsAsciiDigit);

    /// <summary>Moeda ISO-4217: ^[A-Z]{3}$.</summary>
    public static bool IsCurrency(string? value) => value is { Length: 3 } && value.All(char.IsAsciiLetterUpper);
}
