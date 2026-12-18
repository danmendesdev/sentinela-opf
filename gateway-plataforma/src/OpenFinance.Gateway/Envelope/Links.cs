using Microsoft.AspNetCore.Http.Extensions;
using OpenFinance.Gateway.Pagination;

namespace OpenFinance.Gateway.Envelope;

/// <summary>Bloco links do envelope. Só self é obrigatório.</summary>
public sealed record Links(string Self, string? First = null, string? Prev = null, string? Next = null, string? Last = null);

/// <summary>Monta os links com a URL pública da marca.</summary>
public static class LinksBuilder
{
    /// <summary>Recurso não paginado: só o self, com a query string como chegou.</summary>
    public static Links Single(string publicBaseUrl, string path, QueryString query) =>
        new(publicBaseUrl + path + query.ToUriComponent());

    /// <summary>
    /// Recurso paginado com totais. Todos os links, inclusive o self, levam o page-size efetivo do produto
    /// (o motor de conformidade compara o número de registros com o page-size do self).
    /// first e prev existem fora da primeira página; next e last, fora da última.
    /// </summary>
    public static Links Paginated(string publicBaseUrl, string path, IQueryCollection query, PageRequest effective, int totalPages)
    {
        string Url(int page) => publicBaseUrl + path + QueryFor(query, new PageRequest(page, effective.PageSize));

        var notFirst = effective.Page > 1;
        var notLast = effective.Page < totalPages;
        return new Links(
            Self: Url(effective.Page),
            First: notFirst ? Url(1) : null,
            Prev: notFirst ? Url(effective.Page - 1) : null,
            Next: notLast ? Url(effective.Page + 1) : null,
            Last: notLast ? Url(totalPages) : null);
    }

    /// <summary>
    /// Recurso paginado sem totais (transações): self, first e prev fora da primeira página, e next só
    /// quando o produto disse que há próxima página. Não existe last.
    /// </summary>
    public static Links WithoutTotals(string publicBaseUrl, string path, IQueryCollection query, PageRequest effective, bool hasNext)
    {
        string Url(int page) => publicBaseUrl + path + QueryFor(query, new PageRequest(page, effective.PageSize));

        var notFirst = effective.Page > 1;
        return new Links(
            Self: Url(effective.Page),
            First: notFirst ? Url(1) : null,
            Prev: notFirst ? Url(effective.Page - 1) : null,
            Next: hasNext ? Url(effective.Page + 1) : null);
    }

    /// <summary>Query string com os demais parâmetros na ordem recebida e, no fim, page e page-size.</summary>
    public static string QueryFor(IQueryCollection query, PageRequest page)
    {
        var builder = new QueryBuilder();
        foreach (var (name, values) in query)
        {
            var isPagination = string.Equals(name, PaginationValidator.PageParameter, StringComparison.OrdinalIgnoreCase)
                || string.Equals(name, PaginationValidator.PageSizeParameter, StringComparison.OrdinalIgnoreCase);
            if (!isPagination)
            {
                builder.Add(name, values.Select(value => value ?? string.Empty));
            }
        }

        builder.Add(PaginationValidator.PageParameter, page.Page.ToString(System.Globalization.CultureInfo.InvariantCulture));
        builder.Add(PaginationValidator.PageSizeParameter, page.PageSize.ToString(System.Globalization.CultureInfo.InvariantCulture));
        return builder.ToQueryString().ToUriComponent();
    }
}
