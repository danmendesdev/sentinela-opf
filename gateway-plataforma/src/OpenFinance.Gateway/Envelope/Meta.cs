using System.Globalization;

namespace OpenFinance.Gateway.Envelope;

/// <summary>Bloco meta do envelope. Os totais só existem nas rotas cujo YAML os pede.</summary>
public sealed record Meta(DateTimeOffset RequestDateTime, int? TotalRecords = null, int? TotalPages = null)
{
    /// <summary>requestDateTime em UTC, no formato do YAML (ex.: 2021-05-21T08:30:00Z).</summary>
    public string RequestDateTimeText =>
        RequestDateTime.UtcDateTime.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", CultureInfo.InvariantCulture);

    /// <summary>Meta de um recurso único (não paginado): um registro, uma página, quando o YAML pede totais.</summary>
    public static Meta Single(DateTimeOffset now, bool includeTotals) =>
        includeTotals ? new Meta(now, 1, 1) : new Meta(now);

    /// <summary>
    /// Meta de erro. O contrato interno fala só em requestDateTime, mas o YAML de accounts usa, nos erros das
    /// rotas com totais, o schema Meta, que exige totalRecords e totalPages. Nesses casos vai 1 e 1, como no
    /// exemplo oficial. [validar]
    /// </summary>
    public static Meta ForError(DateTimeOffset now, bool includeTotals) => Single(now, includeTotals);
}
