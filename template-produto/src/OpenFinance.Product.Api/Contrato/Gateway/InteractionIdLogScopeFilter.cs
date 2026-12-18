namespace OpenFinance.Product.Api.Contrato.Gateway;

/// <summary>
/// Abre um escopo de log com o x-fapi-interaction-id que o gateway mandou, para que todo log da
/// requisição (inclusive os de erro e os da fonte de dados do Produto) saia com ele.
/// É o filtro mais externo do grupo da família e nunca falha: requisição sem o cabeçalho segue
/// com o campo vazio. O produto não devolve esse cabeçalho nem é obrigado a guardá-lo: isso é do gateway.
/// </summary>
public sealed class InteractionIdLogScopeFilter(ILogger<InteractionIdLogScopeFilter> logger) : IEndpointFilter
{
    /// <summary>Nome do campo no escopo de log.</summary>
    public const string LogScopeKey = "FapiInteractionId";

    public async ValueTask<object?> InvokeAsync(EndpointFilterInvocationContext context, EndpointFilterDelegate next)
    {
        var interactionId = context.HttpContext.Request.Headers[GatewayHeaders.InteractionId].ToString();

        using (logger.BeginScope(new Dictionary<string, object?> { [LogScopeKey] = interactionId }))
        {
            return await next(context);
        }
    }
}
