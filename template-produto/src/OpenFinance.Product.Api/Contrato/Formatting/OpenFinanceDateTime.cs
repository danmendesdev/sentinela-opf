using System.Globalization;

namespace OpenFinance.Product.Api.Contrato.Formatting;

/// <summary>
/// Datas no formato da especificação: ISO 8601, sempre em UTC, com o sufixo Z.
/// </summary>
public static class OpenFinanceDateTime
{
    /// <summary>Ex.: 2021-05-21T08:30:00Z (requestDateTime, updateDateTime).</summary>
    public static string Format(DateTimeOffset value) =>
        value.UtcDateTime.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", CultureInfo.InvariantCulture);

    /// <summary>Ex.: 2016-01-29T12:29:03.374Z (transactionDateTime exige milissegundos).</summary>
    public static string FormatWithMilliseconds(DateTimeOffset value) =>
        value.UtcDateTime.ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'", CultureInfo.InvariantCulture);

    /// <summary>Lê datas de filtro no formato yyyy-MM-dd (fromBookingDate, toBookingDate).</summary>
    public static bool TryParseDate(string? value, out DateOnly date) =>
        DateOnly.TryParseExact(value, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out date);
}
