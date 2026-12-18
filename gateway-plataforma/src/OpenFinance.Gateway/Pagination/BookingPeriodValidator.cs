using System.Globalization;

namespace OpenFinance.Gateway.Pagination;

/// <summary>
/// Regra padrão do Open para transactions-current: o período consultado não pode começar antes de D-6
/// (7 dias, contando hoje). Datas futuras passam (o motor v2.5.1 consulta D+50 a D+150 e espera 200).
/// O gateway barra cedo, com 422; o produto valida de novo, como programação defensiva.
/// Data malformada ou intervalo invertido não são julgados aqui: seguem para o produto.
/// </summary>
public static class BookingPeriodValidator
{
    public const string FromParameter = "fromBookingDate";
    public const string ToParameter = "toBookingDate";

    /// <summary>"Hoje" é a data de Brasília (UTC-3, sem horário de verão). [validar]</summary>
    public static readonly TimeSpan BrasiliaOffset = TimeSpan.FromHours(-3);

    /// <summary>Devolve o detalhe do erro, ou null se o período é aceito.</summary>
    public static string? Validate(IQueryCollection query, int maxPastDays, DateTimeOffset now)
    {
        var oldest = DateOnly.FromDateTime(now.ToOffset(BrasiliaOffset).DateTime).AddDays(-maxPastDays);
        foreach (var name in (string[])[FromParameter, ToParameter])
        {
            if (DateOnly.TryParseExact(query[name].ToString(), "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var date)
                && date < oldest)
            {
                return $"O parâmetro {name} não pode ser anterior a {oldest:yyyy-MM-dd} (D-{maxPastDays}).";
            }
        }

        return null;
    }
}
