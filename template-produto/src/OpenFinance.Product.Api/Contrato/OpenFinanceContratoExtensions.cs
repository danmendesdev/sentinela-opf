using Microsoft.Extensions.DependencyInjection.Extensions;
using OpenFinance.Product.Api.Contrato.Errors;
using OpenFinance.Product.Api.Contrato.Gateway;
using OpenFinance.Product.Api.Contrato.Pagination;

namespace OpenFinance.Product.Api.Contrato;

/// <summary>
/// Peças comuns a qualquer família (Contas, Cartões, Crédito...). A extensão de cada família
/// (ex.: AddOpenFinanceAccounts / MapOpenFinanceAccounts) chama estas duas. Chamar mais de uma
/// vez é seguro: uma API que expõe duas famílias registra o núcleo uma vez só.
/// </summary>
public static class OpenFinanceContratoExtensions
{
    public static IServiceCollection AddOpenFinanceContrato(this IServiceCollection services, IConfiguration configuration)
    {
        if (services.Any(descriptor => descriptor.ServiceType == typeof(ContratoMarker)))
        {
            return services;
        }

        services.AddSingleton<ContratoMarker>();
        services.TryAddSingleton(TimeProvider.System);

        services.AddOptions<PaginationOptions>()
            .Bind(configuration.GetSection(PaginationOptions.SectionName))
            .Validate(options => options.IsValid(),
                $"{PaginationOptions.SectionName}:OperationalLimits: cada limite deve estar entre {PaginationOptions.Minimum} e {PaginationOptions.SpecMaximum}.")
            .ValidateOnStart();

        services.AddOptions<BrandsOptions>()
            .Bind(configuration.GetSection(BrandsOptions.SectionName))
            .Validate(options => options.IsValid(),
                $"{BrandsOptions.SectionName}: cada marca precisa de Name (até {BrandsOptions.NameMaxLength} caracteres) e CompanyCnpj (14 dígitos).")
            .ValidateOnStart();

        services.AddOptions<ResourcesOptions>().Bind(configuration.GetSection(ResourcesOptions.SectionName));

        return services;
    }

    /// <summary>
    /// Cria o grupo de rotas de uma família com os filtros comuns, nesta ordem:
    /// escopo de log com o interaction id → erros → (recurso ofertado, na rota) → handler.
    /// </summary>
    public static RouteGroupBuilder MapOpenFinanceFamily(this IEndpointRouteBuilder endpoints, string routePrefix, string family)
    {
        var group = endpoints.MapGroup(routePrefix).WithTags($"Open Finance - {family}");

        group.AddEndpointFilter<InteractionIdLogScopeFilter>();
        group.AddEndpointFilter<ErrorHandlingFilter>();

        // Caminho que esta API não implementa dentro da família (ex.: recurso de uma versão mais
        // nova do YAML): 404 de negócio no formato errors[], e não o 404 vazio do ASP.NET.
        group.MapFallback(IResult () => throw ResourceOfferedFilter.ResourceNotOffered());

        return group;
    }

    private sealed class ContratoMarker;
}
