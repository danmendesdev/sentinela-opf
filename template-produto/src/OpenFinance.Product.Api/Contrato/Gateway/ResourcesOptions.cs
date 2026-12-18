using OpenFinance.Product.Api.Contrato.Errors;

namespace OpenFinance.Product.Api.Contrato.Gateway;

/// <summary>
/// Recursos que a instituição oferta, por nome (seção "OpenFinance:Resources").
///
/// Decisão do contrato: quem sabe se um recurso é ofertado é o PRODUTO, não o gateway. Recurso
/// não ofertado responde 404 de negócio no formato errors[]. Sem configuração, o recurso é ofertado.
///
/// "OpenFinance": { "Resources": { "overdraft-limits": { "Offered": false } } }
///
/// Rota que a API não implementa (ex.: reserved-balances, que só existe a partir da versão 2.5
/// do YAML) também responde 404 no mesmo formato, pelo fallback do grupo da família.
/// </summary>
public sealed class ResourcesOptions : Dictionary<string, ResourceOptions>
{
    public const string SectionName = "OpenFinance:Resources";

    public ResourcesOptions()
        : base(StringComparer.OrdinalIgnoreCase)
    {
    }

    public bool IsOffered(string resource) => !TryGetValue(resource, out var options) || options.Offered;
}

public sealed class ResourceOptions
{
    public bool Offered { get; set; } = true;
}

/// <summary>Barra a rota de um recurso não ofertado com 404 de negócio.</summary>
public sealed class ResourceOfferedFilter(string resource, ResourcesOptions resources) : IEndpointFilter
{
    public ValueTask<object?> InvokeAsync(EndpointFilterInvocationContext context, EndpointFilterDelegate next) =>
        resources.IsOffered(resource) ? next(context) : throw ResourceNotOffered();

    public static OpenFinanceException ResourceNotOffered() =>
        OpenFinanceErrors.NotFound("Recurso não ofertado por esta instituição.");
}

public static class ResourceOfferedExtensions
{
    /// <summary>Liga a rota a um recurso configurável em "OpenFinance:Resources".</summary>
    public static RouteHandlerBuilder OfferedAs(this RouteHandlerBuilder builder, string resource) =>
        builder.AddEndpointFilterFactory((factoryContext, next) =>
        {
            var options = factoryContext.ApplicationServices
                .GetRequiredService<Microsoft.Extensions.Options.IOptions<ResourcesOptions>>().Value;
            var filter = new ResourceOfferedFilter(resource, options);
            return invocation => filter.InvokeAsync(invocation, next);
        });
}
