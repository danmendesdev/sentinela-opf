using System.Globalization;

namespace OpenFinance.Product.Api.Contrato.Pagination;

/// <summary>
/// Cabeçalhos internos de paginação que o produto devolve ao gateway (docs/CONTRATO-GATEWAY.md).
/// Com eles o gateway monta "links" e "meta". Há dois formatos, conforme o YAML da rota:
/// - rota COM totais no meta (ex.: lista de contas): page-size, total-records e total-pages;
/// - rota SEM totais no meta (transações): page-size e has-next. O produto não conta os registros.
/// Rota de lista sem os cabeçalhos do seu formato é reprovada pelo teste de contrato.
/// </summary>
public static class PaginationHeaders
{
    /// <summary>O page-size efetivamente usado (pode ser menor que o pedido).</summary>
    public const string PageSize = "x-pagination-page-size";
    public const string TotalRecords = "x-pagination-total-records";
    public const string TotalPages = "x-pagination-total-pages";

    /// <summary>"true" ou "false": existe página seguinte? Só nas rotas sem totais.</summary>
    public const string HasNext = "x-pagination-has-next";

    /// <summary>Rota com totais: page-size, total-records e total-pages.</summary>
    public static void Write(HttpResponse response, int pageSize, int totalRecords)
    {
        response.Headers[PageSize] = pageSize.ToString(CultureInfo.InvariantCulture);
        response.Headers[TotalRecords] = totalRecords.ToString(CultureInfo.InvariantCulture);
        response.Headers[TotalPages] = PageMath.TotalPages(totalRecords, pageSize).ToString(CultureInfo.InvariantCulture);
    }

    /// <summary>Rota sem totais: page-size e has-next.</summary>
    public static void WriteWithoutTotals(HttpResponse response, int pageSize, bool hasNext)
    {
        response.Headers[PageSize] = pageSize.ToString(CultureInfo.InvariantCulture);
        response.Headers[HasNext] = hasNext ? "true" : "false";
    }
}

/// <summary>Contas de paginação.</summary>
public static class PageMath
{
    /// <summary>Total de páginas. Lista vazia tem 0 páginas.</summary>
    public static int TotalPages(int totalRecords, int pageSize) =>
        totalRecords <= 0 ? 0 : (int)(((long)totalRecords + pageSize - 1) / pageSize);

    /// <summary>Recorta a página pedida de uma lista já carregada em memória. Página além do fim: lista vazia.</summary>
    public static IReadOnlyList<T> Slice<T>(IReadOnlyList<T> items, PageRequest request) =>
        request.Offset >= items.Count
            ? []
            : items.Skip((int)request.Offset).Take(request.PageSize).ToList();
}
