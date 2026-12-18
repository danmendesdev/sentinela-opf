using System.Security.Cryptography;
using System.Text;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.DependencyInjection.Extensions;
using OpenFinance.Product.Api.Produto;

namespace OpenFinance.Product.Api.Massa;

/// <summary>Configuração da Massa (seção "Massa").</summary>
public sealed class MassaOptions
{
    public const string SectionName = "Massa";

    /// <summary>Liga a Massa fora de Production. Em Production é ignorado.</summary>
    public bool Enabled { get; set; }

    /// <summary>
    /// Chave exigida no cabeçalho x-massa-key de toda rota /_massa. Só existe fora de produção
    /// (cofre de segredos da homologação; em desenvolvimento, appsettings.Development.json).
    /// </summary>
    public string? AccessKey { get; set; }
}

/// <summary>Corpo de POST /_massa/cenarios/{nome}.</summary>
public sealed record MassaSetupRequest(string? CustomerId);

/// <summary>
/// Massa de dados por cenário do motor de conformidade. Três travas:
/// (1) em Production nada é registrado nem mapeado;
/// (2) toda rota exige o cabeçalho x-massa-key com a chave de configuração, que só existe fora de produção;
/// (3) um teste de integração sobe a API como Production e garante 404 em /_massa/cenarios.
/// </summary>
public static class MassaExtensions
{
    public const string AccessKeyHeader = "x-massa-key";
    public const string RoutePrefix = "/_massa";

    public static IServiceCollection AddMassaDeDados(this IServiceCollection services, IHostEnvironment environment, IConfiguration configuration)
    {
        // Trava 1: em Production, nada. Nem a leitura da configuração.
        if (environment.IsProduction())
        {
            return services;
        }

        var options = configuration.GetSection(MassaOptions.SectionName).Get<MassaOptions>() ?? new MassaOptions();
        if (!options.Enabled)
        {
            return services;
        }

        if (string.IsNullOrWhiteSpace(options.AccessKey))
        {
            throw new InvalidOperationException("Massa:Enabled=true exige Massa:AccessKey (a chave das rotas /_massa).");
        }

        services.AddSingleton(new MassaRegistration(options.AccessKey));
        services.TryAddSingleton(TimeProvider.System);
        services.AddSingleton(_ => ScenarioCatalog.LoadEmbedded());
        services.AddSingleton<ScenarioRegistry>(provider => new ScenarioRegistry(provider.GetServices<IScenarioFamily>()));

        // PARA OUTRA FAMÍLIA: registre aqui o IScenarioFamily dela e a fonte fake dela.
        services.AddSingleton<IScenarioFamily, AccountsScenarios>();
        services.AddSingleton<FakeAccountsDataSource>();

        // A fonte fake substitui a do Produto, em qualquer ordem de chamada (o Produto usa TryAdd).
        services.RemoveAll<IAccountsDataSource>();
        services.AddSingleton<IAccountsDataSource>(provider => provider.GetRequiredService<FakeAccountsDataSource>());
        return services;
    }

    public static IEndpointRouteBuilder MapMassaDeDados(this IEndpointRouteBuilder endpoints)
    {
        var registration = endpoints.ServiceProvider.GetService<MassaRegistration>();
        var environment = endpoints.ServiceProvider.GetRequiredService<IHostEnvironment>();
        if (registration is null || environment.IsProduction())
        {
            return endpoints;
        }

        var group = endpoints.MapGroup(RoutePrefix)
            .AddEndpointFilter(new MassaAccessKeyFilter(registration.AccessKey))
            .ExcludeFromDescription();

        group.MapGet("/cenarios", ListScenarios);
        group.MapPost("/cenarios/{nome}", SetUpScenario);
        group.MapDelete(string.Empty, ClearAll);

        return endpoints;
    }

    /// <summary>Estado da massa de um cenário: pronta, pendente (declarada), sem registro ou não precisa.</summary>
    public static string StatusOf(ScenarioEntry scenario, ScenarioRegistry registry)
    {
        if (registry.Find(scenario.Module) is not null)
        {
            return "pronta";
        }

        if (registry.PendingReasons.ContainsKey(scenario.Module))
        {
            return "pendente";
        }

        return scenario.RequiresData ? "sem-registro" : "nao-precisa";
    }

    internal static IResult ListScenarios(ScenarioCatalog catalog, ScenarioRegistry registry) =>
        TypedResults.Ok(catalog.Scenarios.Select(scenario => new
        {
            family = scenario.Family,
            module = scenario.Module,
            description = scenario.Description,
            expected = scenario.ExpectedItems,
            category = scenario.Category,
            needsData = scenario.NeedsDataText,
            massa = StatusOf(scenario, registry),
            pendingReason = registry.PendingReasons.GetValueOrDefault(scenario.Module),
        }));

    internal static async Task<IResult> SetUpScenario(
        string nome,
        [FromBody] MassaSetupRequest? request,
        ScenarioCatalog catalog,
        ScenarioRegistry registry,
        TimeProvider time,
        IServiceProvider services,
        CancellationToken cancellationToken)
    {
        var scenario = catalog.Find(nome);
        if (scenario is null)
        {
            return TypedResults.NotFound(new { erro = $"Cenário '{nome}' não existe. Veja GET {RoutePrefix}/cenarios." });
        }

        var setup = registry.Find(nome);
        if (setup is null)
        {
            var reason = registry.PendingReasons.GetValueOrDefault(nome) ?? "Cenário ainda sem massa registrada.";
            return TypedResults.Json(new { erro = "Massa pendente para este cenário.", motivo = reason }, statusCode: StatusCodes.Status501NotImplemented);
        }

        if (string.IsNullOrWhiteSpace(request?.CustomerId))
        {
            return TypedResults.BadRequest(new { erro = "Informe customerId no corpo: { \"customerId\": \"...\" }." });
        }

        var result = await setup(new ScenarioContext(request.CustomerId, time.GetUtcNow(), services), cancellationToken);

        return TypedResults.Created((string?)null, new
        {
            scenario = scenario.Module,
            customerId = request.CustomerId,
            resourceIds = result.ResourceIds,
        });
    }

    internal static IResult ClearAll(FakeAccountsDataSource data)
    {
        data.Clear();
        return TypedResults.NoContent();
    }

    /// <summary>Marca que a Massa foi registrada (só existe fora de Production) e guarda a chave.</summary>
    internal sealed record MassaRegistration(string AccessKey);

    /// <summary>Trava 2: sem o cabeçalho x-massa-key com a chave certa, 401.</summary>
    internal sealed class MassaAccessKeyFilter(string accessKey) : IEndpointFilter
    {
        private readonly byte[] _expected = Encoding.UTF8.GetBytes(accessKey);

        public ValueTask<object?> InvokeAsync(EndpointFilterInvocationContext context, EndpointFilterDelegate next)
        {
            var received = Encoding.UTF8.GetBytes(context.HttpContext.Request.Headers[AccessKeyHeader].ToString());
            if (!CryptographicOperations.FixedTimeEquals(received, _expected))
            {
                return ValueTask.FromResult<object?>(TypedResults.Json(
                    new { erro = $"Cabeçalho {AccessKeyHeader} ausente ou inválido." }, statusCode: StatusCodes.Status401Unauthorized));
            }

            return next(context);
        }
    }
}
