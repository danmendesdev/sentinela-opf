using OpenFinance.Product.Api.Contrato.Errors;

namespace OpenFinance.Product.Api.Contrato.Gateway;

/// <summary>O que o gateway informou sobre a requisição: cliente, marca e interaction id.</summary>
public sealed record GatewayContext(string CustomerId, string? Brand, string? InteractionId)
{
    public const string ItemKey = "openfinance.gateway.context";

    /// <summary>
    /// Lê os cabeçalhos internos. Sem customerCode não há como atender: é falha do caminho
    /// interno (500), não erro de quem chamou a API pública.
    /// </summary>
    public static GatewayContext Read(HttpRequest request)
    {
        var customerId = request.Headers[GatewayHeaders.CustomerCode].ToString().Trim();
        if (customerId.Length == 0)
        {
            throw new GatewayContractException($"O gateway não informou o cliente (cabeçalho '{GatewayHeaders.CustomerCode}').");
        }

        return new GatewayContext(
            customerId,
            NullIfEmpty(request.Headers[GatewayHeaders.Brand].ToString()),
            NullIfEmpty(request.Headers[GatewayHeaders.InteractionId].ToString()));
    }

    /// <summary>404 de negócio: a conta pedida não existe para o cliente no sistema do produto.</summary>
    public static OpenFinanceException AccountNotFound() =>
        OpenFinanceErrors.NotFound("Conta não encontrada para o cliente.");

    private static string? NullIfEmpty(string value)
    {
        var trimmed = value.Trim();
        return trimmed.Length == 0 ? null : trimmed;
    }
}

public static class GatewayContextHttpContextExtensions
{
    /// <summary>
    /// O contexto do gateway desta requisição, lido dos cabeçalhos internos na primeira chamada.
    /// Sem customerCode, lança <see cref="GatewayContractException"/> (500 no formato errors[]).
    /// </summary>
    public static GatewayContext GetGatewayContext(this HttpContext http)
    {
        if (http.Items[GatewayContext.ItemKey] is GatewayContext cached)
        {
            return cached;
        }

        var context = GatewayContext.Read(http.Request);
        http.Items[GatewayContext.ItemKey] = context;
        return context;
    }
}
