using System.Diagnostics.CodeAnalysis;
using System.Globalization;
using OpenFinance.Gateway.Headers;

namespace OpenFinance.Gateway.Pagination;

/// <summary>
/// Os cabeçalhos x-pagination-* que o produto devolve nos endpoints paginados.
/// Rotas com totais: page-size, total-records e total-pages. Rotas sem totais (transações): page-size e has-next.
/// </summary>
public sealed record ProductPagination(int PageSize, int TotalRecords, int TotalPages)
{
    public const string MissingReason = "pagination_headers_missing";
    public const string InvalidReason = "pagination_headers_invalid";

    /// <summary>
    /// Lê os cabeçalhos. Faltou um, veio não numérico, negativo, page-size zero ou maior que o pedido:
    /// a leitura falha, com o motivo e o problema. Quem chama trata a resposta como página única
    /// e registra a violação de contrato.
    /// </summary>
    public static bool TryRead(
        IHeaderDictionary headers,
        int requestedPageSize,
        [NotNullWhen(true)] out ProductPagination? pagination,
        [NotNullWhen(false)] out string? reason,
        [NotNullWhen(false)] out string? problem)
    {
        pagination = null;
        reason = null;
        if (!TryReadInteger(headers, GatewayHeaders.PaginationPageSize, out var pageSize, out problem)
            || !TryReadInteger(headers, GatewayHeaders.PaginationTotalRecords, out var totalRecords, out problem)
            || !TryReadInteger(headers, GatewayHeaders.PaginationTotalPages, out var totalPages, out problem))
        {
            reason = problem.EndsWith(AbsentSuffix, StringComparison.Ordinal) ? MissingReason : InvalidReason;
            return false;
        }

        if (pageSize < 1 || pageSize > requestedPageSize)
        {
            reason = InvalidReason;
            problem = $"{GatewayHeaders.PaginationPageSize}={pageSize} fora do intervalo de 1 até o page-size pedido ({requestedPageSize}).";
            return false;
        }

        pagination = new ProductPagination(pageSize, totalRecords, totalPages);
        return true;
    }

    /// <summary>Lê só x-pagination-page-size (rotas sem totais), com as mesmas regras.</summary>
    public static bool TryReadPageSize(
        IHeaderDictionary headers,
        int requestedPageSize,
        out int pageSize,
        [NotNullWhen(false)] out string? reason,
        [NotNullWhen(false)] out string? problem)
    {
        reason = null;
        if (!TryReadInteger(headers, GatewayHeaders.PaginationPageSize, out pageSize, out problem))
        {
            reason = problem.EndsWith(AbsentSuffix, StringComparison.Ordinal) ? MissingReason : InvalidReason;
            return false;
        }

        if (pageSize < 1 || pageSize > requestedPageSize)
        {
            reason = InvalidReason;
            problem = $"{GatewayHeaders.PaginationPageSize}={pageSize} fora do intervalo de 1 até o page-size pedido ({requestedPageSize}).";
            return false;
        }

        return true;
    }

    /// <summary>Lê x-pagination-has-next: só "true" ou "false". Ausente ou outro valor falha, com motivo e problema.</summary>
    public static bool TryReadHasNext(
        IHeaderDictionary headers,
        out bool hasNext,
        [NotNullWhen(false)] out string? reason,
        [NotNullWhen(false)] out string? problem)
    {
        var text = headers[GatewayHeaders.PaginationHasNext].ToString();
        if (bool.TryParse(text, out hasNext))
        {
            reason = null;
            problem = null;
            return true;
        }

        reason = text.Length == 0 ? MissingReason : InvalidReason;
        problem = text.Length == 0
            ? $"Cabeçalho {GatewayHeaders.PaginationHasNext} {AbsentSuffix}"
            : $"Cabeçalho {GatewayHeaders.PaginationHasNext} não é true nem false: '{text}'.";
        return false;
    }

    private const string AbsentSuffix = "ausente em endpoint paginado.";

    private static bool TryReadInteger(IHeaderDictionary headers, string name, out int value, [NotNullWhen(false)] out string? problem)
    {
        var text = headers[name].ToString();
        if (int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out value))
        {
            problem = null;
            return true;
        }

        problem = text.Length == 0
            ? $"Cabeçalho {name} {AbsentSuffix}"
            : $"Cabeçalho {name} não é um inteiro não negativo: '{text}'.";
        return false;
    }
}
