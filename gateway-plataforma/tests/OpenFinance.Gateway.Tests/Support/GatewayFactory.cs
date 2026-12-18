using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.DependencyInjection.Extensions;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Time.Testing;
using OpenFinance.Gateway.Product;
using OpenFinance.Gateway.Storage;

namespace OpenFinance.Gateway.Tests.Support;

/// <summary>Guarda que sempre falha, para provar que a resposta ao cliente não depende dela.</summary>
public sealed class FailingStore : IInteractionStore
{
    public int Attempts;

    public Task SaveInteractionAsync(InteractionRecord record, CancellationToken cancellationToken)
    {
        Interlocked.Increment(ref Attempts);
        throw new InvalidOperationException("guarda fora do ar");
    }

    public Task SaveContractValidationAsync(ContractValidationRecord record, CancellationToken cancellationToken)
    {
        Interlocked.Increment(ref Attempts);
        throw new InvalidOperationException("guarda fora do ar");
    }
}

/// <summary>
/// O gateway inteiro em memória, com a configuração do appsettings.json, apontando para o produto falso.
/// Relógio fixo, guarda em memória e validação assíncrona em 100% das respostas.
/// </summary>
public sealed class GatewayFactory : WebApplicationFactory<Program>
{
    public static readonly DateTimeOffset Now = new(2026, 12, 18, 13, 20, 5, 987, TimeSpan.Zero);
    public const string NowText = "2026-12-18T13:20:05Z";
    public const string PublicUrl = "https://api.dreambank.example";

    public FakeProduct Product { get; } = new();

    public InMemoryInteractionStore Store { get; } = new(100);

    public IInteractionStore? StoreOverride { get; set; }

    public FakeTimeProvider Time { get; } = new(Now);

    public TimeProvider? TimeOverride { get; set; }

    /// <summary>Mantém o cliente HTTP real (sockets) em vez do produto falso em memória.</summary>
    public bool UseRealInvoker { get; set; }

    /// <summary>Configuração extra por teste (chave → valor).</summary>
    public Dictionary<string, string?> Settings { get; } = new()
    {
        ["Gateway:Storage:Provider"] = "Memory",
        ["Gateway:ContractValidation:SampleRate"] = "1",
    };

    protected override void ConfigureWebHost(IWebHostBuilder builder)
    {
        builder.UseEnvironment("Testing");
        builder.ConfigureAppConfiguration((_, configuration) =>
        {
            // Tempo curto em todas as rotas, para o teste de timeout não demorar.
            for (var index = 0; index < 7; index++)
            {
                Settings.TryAdd($"Gateway:Routes:{index}:Timeout", "00:00:00.500");
            }

            configuration.AddInMemoryCollection(Settings);
        });
        builder.ConfigureServices(services =>
        {
            if (!UseRealInvoker)
            {
                services.RemoveAll<ProductInvoker>();
                services.AddSingleton(new ProductInvoker(Product.CreateHandler()));
            }

            services.RemoveAll<TimeProvider>();
            services.AddSingleton(TimeOverride ?? Time);
            services.AddFakeLogging();
            services.RemoveAll<IInteractionStore>();
            services.AddSingleton(StoreOverride ?? Store);
        });
    }

    /// <summary>Cliente com o que chega do fornecedor de segurança: interaction id, código do cliente e marca.</summary>
    public HttpClient CreateGatewayClient(string? brand = "dream-bank", string? interactionId = "5c2e9d6e-3a6f-4f0e-9b57-1b1f4f1f2a11", string? customerId = "cliente-123")
    {
        var client = CreateClient();
        if (brand is not null)
        {
            client.DefaultRequestHeaders.Add("x-brand", brand);
        }

        if (interactionId is not null)
        {
            client.DefaultRequestHeaders.Add("x-fapi-interaction-id", interactionId);
        }

        if (customerId is not null)
        {
            client.DefaultRequestHeaders.Add("customerCode", customerId);
        }

        return client;
    }

    public static async Task<(HttpResponseMessage Response, string Body)> GetAsync(HttpClient client, string url)
    {
        var response = await client.GetAsync(url);
        return (response, await response.Content.ReadAsStringAsync());
    }

    /// <summary>Espera o processador em segundo plano (a guarda e a validação são assíncronas).</summary>
    public static async Task WaitAsync(Func<bool> condition, string what)
    {
        var deadline = DateTime.UtcNow.AddSeconds(10);
        while (!condition())
        {
            Assert.True(DateTime.UtcNow < deadline, $"Tempo esgotado esperando: {what}");
            await Task.Delay(10);
        }
    }

    public override async ValueTask DisposeAsync()
    {
        await base.DisposeAsync();
        await Product.DisposeAsync();
    }
}
