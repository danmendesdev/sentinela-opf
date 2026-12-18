namespace OpenFinance.Gateway.Headers;

/// <summary>Nomes dos cabeçalhos do ecossistema e do contrato interno.</summary>
public static class GatewayHeaders
{
    public const string InteractionId = "x-fapi-interaction-id";
    public const string Version = "x-v";

    /// <summary>Nome com que o produto recebe o código do cliente.</summary>
    public const string CustomerId = "customerCode";

    /// <summary>Nome com que o produto recebe o slug da marca.</summary>
    public const string Brand = "x-brand";
    public const string PaginationPrefix = "x-pagination-";
    public const string PaginationPageSize = "x-pagination-page-size";
    public const string PaginationTotalRecords = "x-pagination-total-records";
    public const string PaginationTotalPages = "x-pagination-total-pages";

    /// <summary>Nas rotas sem totais (transações): true se há próxima página.</summary>
    public const string PaginationHasNext = "x-pagination-has-next";

    /// <summary>Devolve o interaction id recebido ou, se não veio, gera um UUID.</summary>
    public static string ResolveInteractionId(IHeaderDictionary headers)
    {
        var received = headers[InteractionId].ToString().Trim();
        return received.Length > 0 ? received : Guid.NewGuid().ToString();
    }
}
