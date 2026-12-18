using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.AspNetCore.TestHost;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.DependencyInjection.Extensions;
using OpenFinance.Product.Api.Contrato.Gateway;
using OpenFinance.Product.Api.Massa;
using OpenFinance.Product.Api.Produto;

namespace OpenFinance.Product.Tests.Support;

/// <summary>
/// Sobe a API inteira em memória. Por padrão em Development, com a Massa ligada, a fonte fake e
/// a marca fictícia "dream-bank" configurada.
/// </summary>
public class ApiFactory : WebApplicationFactory<Program>
{
    public const string MassaKey = "chave-de-teste";
    public const string BrandSlug = "dream-bank";
    public const string BasePath = "/open-banking/accounts/v2";

    protected virtual string EnvironmentName => "Development";

    protected override void ConfigureWebHost(IWebHostBuilder builder)
    {
        builder.UseEnvironment(EnvironmentName);
        builder.UseSetting("Massa:Enabled", "true");
        builder.UseSetting("Massa:AccessKey", MassaKey);
        builder.UseSetting($"OpenFinance:Brands:{BrandSlug}:Name", "Dream Bank");
        builder.UseSetting($"OpenFinance:Brands:{BrandSlug}:CompanyCnpj", "11222333000181");
    }

    /// <summary>Cliente HTTP com os cabeçalhos internos que o gateway mandaria.</summary>
    public static HttpClient AsGateway(HttpClient client, string customerId, string? brand = BrandSlug, string? interactionId = null)
    {
        client.DefaultRequestHeaders.Add(GatewayHeaders.CustomerCode, customerId);
        if (brand is not null)
        {
            client.DefaultRequestHeaders.Add(GatewayHeaders.Brand, brand);
        }

        client.DefaultRequestHeaders.Add(GatewayHeaders.InteractionId, interactionId ?? Guid.NewGuid().ToString());
        return client;
    }

    public static HttpClient CreateMassaClient(WebApplicationFactory<Program> factory)
    {
        var client = factory.CreateClient();
        client.DefaultRequestHeaders.Add(MassaExtensions.AccessKeyHeader, MassaKey);
        return client;
    }

    /// <summary>Monta um cenário da Massa para um cliente novo; devolve o cliente HTTP "do gateway" e as contas.</summary>
    public static async Task<(HttpClient Client, IReadOnlyList<string> AccountIds, string CustomerId)> SetUpScenarioAsync(
        WebApplicationFactory<Program> factory, string scenario)
    {
        var customerId = $"cliente-{Guid.NewGuid():N}";
        using var massa = CreateMassaClient(factory);
        using var response = await massa.PostAsJsonAsync($"/_massa/cenarios/{scenario}", new { customerId });
        var body = await response.Content.ReadAsStringAsync();
        Assert.True(response.IsSuccessStatusCode, $"Massa do cenário {scenario} falhou: {(int)response.StatusCode} {body}");

        using var json = JsonDocument.Parse(body);
        var accountIds = json.RootElement.GetProperty("resourceIds").EnumerateArray().Select(item => item.GetString()!).ToList();
        return (AsGateway(factory.CreateClient(), customerId), accountIds, customerId);
    }

    public Task<(HttpClient Client, IReadOnlyList<string> AccountIds, string CustomerId)> SetUpScenarioAsync(string scenario) =>
        SetUpScenarioAsync(this, scenario);

    /// <summary>Mesma API, com outra fonte de dados no lugar da fake (para simular o sistema do produto).</summary>
    public WebApplicationFactory<Program> WithDataSource(IAccountsDataSource dataSource) =>
        WithWebHostBuilder(builder => builder.ConfigureTestServices(services =>
        {
            services.RemoveAll<IAccountsDataSource>();
            services.AddSingleton(dataSource);
        }));

    /// <summary>Mesma API, com configurações a mais (limite operacional, recurso não ofertado...).</summary>
    public WebApplicationFactory<Program> WithSettings(params (string Key, string Value)[] settings) =>
        WithWebHostBuilder(builder =>
        {
            foreach (var (key, value) in settings)
            {
                builder.UseSetting(key, value);
            }
        });
}

/// <summary>A API como sobe em produção: sem Massa, mesmo com Massa:Enabled=true e chave configurada.</summary>
public sealed class ProductionApiFactory : ApiFactory
{
    protected override string EnvironmentName => "Production";
}

public static class HttpExtensions
{
    public static async Task<JsonElement> ReadJsonAsync(this HttpResponseMessage response)
    {
        var body = await response.Content.ReadAsStringAsync();
        using var document = JsonDocument.Parse(body);
        return document.RootElement.Clone();
    }

    public static string Header(this HttpResponseMessage response, string name) =>
        response.Headers.TryGetValues(name, out var values) ? string.Join(",", values) : "(ausente)";
}
