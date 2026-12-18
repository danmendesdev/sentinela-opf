using System.Diagnostics.Metrics;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Diagnostics.Metrics.Testing;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Testing;
using OpenFinance.Gateway.Observability;
using OpenFinance.Gateway.Tests.Support;

namespace OpenFinance.Gateway.Tests.Integration;

/// <summary>Guarda das interações, validação assíncrona de contrato e métricas.</summary>
public class StorageAndValidationTests
{
    private const string Id = FakeProduct.AccountId;
    private const string Route = "/open-banking/accounts/v2/accounts/{accountId}";

    [Fact]
    public async Task Interacao_e_guardada_com_os_campos_do_contrato_e_corpo_mascarado()
    {
        await using var factory = new GatewayFactory();
        var (_, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts/{Id}");

        await GatewayFactory.WaitAsync(() => factory.Store.Interactions.Count == 1, "interação guardada");
        var record = factory.Store.Interactions[0];
        Assert.Equal("5c2e9d6e-3a6f-4f0e-9b57-1b1f4f1f2a11", record.InteractionId);
        Assert.Equal(GatewayFactory.Now, record.Timestamp);
        Assert.Equal(("dream-bank", "accounts", Route, "GET", 200, "success"), (record.Brand, record.Family, record.Route, record.Method, record.StatusCode, record.Outcome));
        Assert.True(record.ProductLatencyMs > 0);
        Assert.True(record.TotalLatencyMs >= record.ProductLatencyMs);
        Assert.Equal((null, null, null, null), (record.RequestedPage, record.RequestedPageSize, record.EffectivePage, record.EffectivePageSize));
        Assert.Equal(body, record.ResponseBody);
        Assert.Null(record.Problem);
        Assert.Contains("\"number\":\"***\",\"checkDigit\":\"***\"", record.ResponseBodyMasked);
        Assert.Contains("\"compeCode\":\"001\"", record.ResponseBodyMasked);
        Assert.Contains($"\"self\":\"{GatewayFactory.PublicUrl}{FakeProduct.Base}/accounts/{Id}\"", record.ResponseBodyMasked);
    }

    [Fact]
    public async Task Erro_do_gateway_antes_do_produto_tambem_e_guardado_sem_latencia_de_produto()
    {
        await using var factory = new GatewayFactory();
        await factory.CreateGatewayClient().GetAsync("/rota/que/nao/existe");
        await factory.CreateGatewayClient().GetAsync($"{FakeProduct.Base}/accounts?page-size=1001");

        await GatewayFactory.WaitAsync(() => factory.Store.Interactions.Count == 2, "interações guardadas");
        var unknown = factory.Store.Interactions[0];
        Assert.Equal((string.Empty, string.Empty, string.Empty, 404, "route_not_found"), (unknown.Brand, unknown.Family, unknown.Route, unknown.StatusCode, unknown.Outcome));
        Assert.Null(unknown.ProductLatencyMs);
        var invalid = factory.Store.Interactions[1];
        Assert.Equal(("dream-bank", "accounts", 422, "invalid_pagination"), (invalid.Brand, invalid.Family, invalid.StatusCode, invalid.Outcome));
        Assert.Null(invalid.RequestedPageSize);
    }

    [Fact]
    public async Task Guarda_com_falha_nao_afeta_a_resposta_ao_cliente()
    {
        var store = new FailingStore();
        await using var factory = new GatewayFactory { StoreOverride = store };
        var client = factory.CreateGatewayClient();

        for (var attempt = 0; attempt < 3; attempt++)
        {
            var (response, body) = await GatewayFactory.GetAsync(client, $"{FakeProduct.Base}/accounts/{Id}/balances");
            Assert.Equal(200, (int)response.StatusCode);
            Assert.Contains("\"availableAmount\"", body);
        }

        // Três gravações de interação e três de validação, todas com falha, todas tentadas.
        await GatewayFactory.WaitAsync(() => store.Attempts == 6, "tentativas de gravação");
        var logs = factory.Services.GetFakeLogCollector().GetSnapshot();
        Assert.Equal(3, logs.Count(log => log.Level == LogLevel.Error && log.Message == "Falha ao guardar a interação 5c2e9d6e-3a6f-4f0e-9b57-1b1f4f1f2a11."));
        Assert.Equal(3, logs.Count(log => log.Level == LogLevel.Error && log.Message == "Falha na validação assíncrona da interação 5c2e9d6e-3a6f-4f0e-9b57-1b1f4f1f2a11."));
    }

    [Fact]
    public async Task Validacao_assincrona_registra_resposta_conforme()
    {
        await using var factory = new GatewayFactory();
        await factory.CreateGatewayClient().GetAsync($"{FakeProduct.Base}/accounts/{Id}");

        await GatewayFactory.WaitAsync(() => factory.Store.ContractValidations.Count == 1, "validação guardada");
        var validation = factory.Store.ContractValidations[0];
        Assert.Equal(("5c2e9d6e-3a6f-4f0e-9b57-1b1f4f1f2a11", GatewayFactory.Now, "accounts", Route, "GET", 200, "valid"),
            (validation.InteractionId, validation.Timestamp, validation.Family, validation.Route, validation.Method, validation.StatusCode, validation.Result));
        Assert.Empty(validation.Problems);
        Assert.DoesNotContain(factory.Services.GetFakeLogCollector().GetSnapshot(), log => log.Level >= LogLevel.Warning);
    }

    [Fact]
    public async Task Validacao_assincrona_registra_divergencia_sem_bloquear_nem_alterar_a_resposta()
    {
        await using var factory = new GatewayFactory();
        using var metric = new MetricCollector<long>(factory.Services.GetRequiredService<IMeterFactory>(), GatewayMetrics.MeterName, "gateway.contract.validations");
        // O produto esquece o campo obrigatório "currency" e manda um enum que não existe.
        const string divergent = """{"compeCode":"001","number":"94088392","checkDigit":"4","type":"CONTA_SALARIO","subtype":"INDIVIDUAL"}""";
        factory.Product.Override = context => FakeProduct.WriteAsync(context, 200, divergent);

        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts/{Id}");

        Assert.Equal(200, (int)response.StatusCode);
        Assert.StartsWith($$$"""{"data":{{{divergent}}},"links":""", body);

        await GatewayFactory.WaitAsync(() => factory.Store.ContractValidations.Count == 1, "validação guardada");
        var validation = factory.Store.ContractValidations[0];
        Assert.Equal("divergent", validation.Result);
        Assert.Contains(validation.Problems, problem => problem.StartsWith("/data (required)", StringComparison.Ordinal) && problem.Contains("currency"));
        Assert.Contains(validation.Problems, problem => problem.StartsWith("/data/type (enum)", StringComparison.Ordinal));

        var measurement = Assert.Single(metric.GetMeasurementSnapshot());
        Assert.Equal(1, measurement.Value);
        Assert.Equal(("accounts", Route, "divergent"), (measurement.Tags["family"], measurement.Tags["route"], measurement.Tags["result"]));

        var warning = Assert.Single(factory.Services.GetFakeLogCollector().GetSnapshot(), log => log.Level == LogLevel.Warning);
        Assert.Equal(
            $"Divergência de contrato em GET {Route} (status 200, interação 5c2e9d6e-3a6f-4f0e-9b57-1b1f4f1f2a11): {string.Join(" | ", validation.Problems)}",
            warning.Message);
        Assert.True(validation.Problems.Count >= 2);
    }

    [Fact]
    public async Task Amostra_zero_guarda_a_interacao_mas_nao_valida()
    {
        await using var factory = new GatewayFactory();
        factory.Settings["Gateway:ContractValidation:SampleRate"] = "0";
        var client = factory.CreateGatewayClient();
        await client.GetAsync($"{FakeProduct.Base}/accounts/{Id}");
        await client.GetAsync($"{FakeProduct.Base}/accounts/{Id}");

        await GatewayFactory.WaitAsync(() => factory.Store.Interactions.Count == 2, "interações guardadas");
        Assert.Empty(factory.Store.ContractValidations);
    }

    [Fact]
    public async Task Rota_fora_da_configuracao_nao_tem_yaml_e_a_validacao_e_pulada()
    {
        await using var factory = new GatewayFactory();
        using var metric = new MetricCollector<long>(factory.Services.GetRequiredService<IMeterFactory>(), GatewayMetrics.MeterName, "gateway.contract.validations");
        await factory.CreateGatewayClient().GetAsync("/rota/que/nao/existe");

        await metric.WaitForMeasurementsAsync(1, TimeSpan.FromSeconds(10));
        Assert.Equal("skipped", Assert.Single(metric.GetMeasurementSnapshot()).Tags["result"]);
        Assert.Empty(factory.Store.ContractValidations);
    }

    [Fact]
    public async Task Metricas_medem_latencia_e_disponibilidade_por_rota_e_produto()
    {
        await using var factory = new GatewayFactory();
        var meters = factory.Services.GetRequiredService<IMeterFactory>();
        using var productDuration = new MetricCollector<double>(meters, GatewayMetrics.MeterName, "gateway.product.duration");
        using var productCalls = new MetricCollector<long>(meters, GatewayMetrics.MeterName, "gateway.product.calls");
        using var requestDuration = new MetricCollector<double>(meters, GatewayMetrics.MeterName, "gateway.request.duration");
        var client = factory.CreateGatewayClient();

        await client.GetAsync($"{FakeProduct.Base}/accounts/{Id}");
        factory.Product.Override = context => FakeProduct.WriteAsync(context, 500, "erro");
        await client.GetAsync($"{FakeProduct.Base}/accounts/{Id}");
        await client.GetAsync($"{FakeProduct.Base}/accounts?page=0");

        var durations = productDuration.GetMeasurementSnapshot();
        Assert.Equal(2, durations.Count);
        Assert.All(durations, measurement => Assert.InRange(measurement.Value, 0.0001, 10_000));
        Assert.Equal(("accounts", Route, "contas.produto.internal:8080", "success"),
            (durations[0].Tags["family"], durations[0].Tags["route"], durations[0].Tags["product"], durations[0].Tags["outcome"]));
        Assert.Equal("product_unavailable", durations[1].Tags["outcome"]);

        var calls = productCalls.GetMeasurementSnapshot();
        Assert.Equal([1L, 1L], calls.Select(call => call.Value));
        Assert.Equal(["success", "product_unavailable"], calls.Select(call => call.Tags["outcome"]));
        Assert.Equal("contas.produto.internal:8080", calls[1].Tags["product"]);

        var requests = requestDuration.GetMeasurementSnapshot();
        Assert.Equal(3, requests.Count);
        Assert.All(requests, measurement => Assert.InRange(measurement.Value, 0.0001, 10_000));
        Assert.Equal(("accounts", Route, "dream-bank", 200, "success"),
            (requests[0].Tags["family"], requests[0].Tags["route"], requests[0].Tags["brand"], requests[0].Tags["status"], requests[0].Tags["outcome"]));
        Assert.Equal((500, "product_unavailable"), (requests[1].Tags["status"], requests[1].Tags["outcome"]));
        Assert.Equal((400, "invalid_pagination", "/open-banking/accounts/v2/accounts"), (requests[2].Tags["status"], requests[2].Tags["outcome"], requests[2].Tags["route"]));
    }

    [Fact]
    public async Task Erro_do_gateway_e_registrado_no_log_com_o_motivo_tecnico()
    {
        await using var factory = new GatewayFactory();
        factory.Product.Override = context => FakeProduct.WriteAsync(context, 503, "fora");
        await factory.CreateGatewayClient().GetAsync($"{FakeProduct.Base}/accounts");

        var error = Assert.Single(factory.Services.GetFakeLogCollector().GetSnapshot(), log => log.Level == LogLevel.Error);
        Assert.Equal(
            "Erro do gateway em GET /open-banking/accounts/v2/accounts (interação 5c2e9d6e-3a6f-4f0e-9b57-1b1f4f1f2a11, desfecho product_unavailable, status 500): O produto respondeu 503.",
            error.Message);
    }
}
