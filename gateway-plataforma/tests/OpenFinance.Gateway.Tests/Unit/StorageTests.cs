using System.Diagnostics.Metrics;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Diagnostics.Metrics.Testing;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Testing;
using Microsoft.Extensions.Options;
using OpenFinance.Gateway.Configuration;
using OpenFinance.Gateway.ContractValidation;
using OpenFinance.Gateway.Observability;
using OpenFinance.Gateway.Storage;
using OpenFinance.Gateway.Tests.Support;

namespace OpenFinance.Gateway.Tests.Unit;

/// <summary>Guarda, fila, mascaramento, amostragem e validador de contrato, sem subir o gateway.</summary>
public class StorageTests
{
    private const string Route = "/open-banking/accounts/v2/accounts/{accountId}";
    private const string ValidBody =
        $$$"""{"data":{{{FakeProduct.IdentificationJson}}},"links":{"self":"https://api.dreambank.example/x"},"meta":{"totalRecords":1,"totalPages":1,"requestDateTime":"2026-12-18T13:20:05Z"}}""";

    private static InteractionRecord Record(string id = "id-1", string family = "accounts", string body = ValidBody, string outcome = "success") => new()
    {
        InteractionId = id, Timestamp = GatewayFactory.Now, Family = family, Route = Route, Method = "GET",
        StatusCode = 200, Outcome = outcome, TotalLatencyMs = 1, ResponseBody = body,
    };

    private static GatewayOptions Options(double sampleRate = 1, bool enabled = true, int queueCapacity = 10)
    {
        var options = new GatewayOptions();
        options.Storage.QueueCapacity = queueCapacity;
        options.Storage.SensitiveFields["accounts"] = ["number"];
        options.ContractValidation.SampleRate = sampleRate;
        options.ContractValidation.Enabled = enabled;
        options.ContractValidation.Specs["accounts"] = "contracts/accounts.yaml";
        return options;
    }

    private sealed class Harness : IDisposable
    {
        private readonly ServiceProvider _services = new ServiceCollection().AddMetrics().BuildServiceProvider();

        public Harness(GatewayOptions options, IInteractionStore store)
        {
            var wrapped = Microsoft.Extensions.Options.Options.Create(options);
            var meters = _services.GetRequiredService<IMeterFactory>();
            Metrics = new GatewayMetrics(meters);
            Dropped = new MetricCollector<long>(meters, GatewayMetrics.MeterName, "gateway.interactions.dropped");
            StoreFailures = new MetricCollector<long>(meters, GatewayMetrics.MeterName, "gateway.interactions.store_failures");
            Validations = new MetricCollector<long>(meters, GatewayMetrics.MeterName, "gateway.contract.validations");
            Queue = new InteractionQueue(wrapped, Metrics, new FakeLogger<InteractionQueue>(Logs));
            Processor = new InteractionProcessor(
                Queue, store, new ContractSampler(wrapped), new ContractValidator(wrapped), Metrics, wrapped, new FakeLogger<InteractionProcessor>(Logs));
        }

        public FakeLogCollector Logs { get; } = new();

        public GatewayMetrics Metrics { get; }

        public MetricCollector<long> Dropped { get; }

        public MetricCollector<long> StoreFailures { get; }

        public MetricCollector<long> Validations { get; }

        public InteractionQueue Queue { get; }

        public InteractionProcessor Processor { get; }

        public void Dispose() => _services.Dispose();
    }

    [Fact]
    public async Task Processador_guarda_com_corpo_mascarado_e_valida()
    {
        var store = new InMemoryInteractionStore(10);
        using var harness = new Harness(Options(), store);

        await harness.Processor.ProcessAsync(Record(), CancellationToken.None);

        var saved = Assert.Single(store.Interactions);
        Assert.Equal(ValidBody, saved.ResponseBody);
        Assert.Equal(ValidBody.Replace("\"number\":\"94088392\"", "\"number\":\"***\""), saved.ResponseBodyMasked);
        Assert.Equal(new ContractValidationRecord("id-1", GatewayFactory.Now, "accounts", Route, "GET", 200, "valid", []), Assert.Single(store.ContractValidations) with { Problems = [] });
        Assert.Empty(store.ContractValidations[0].Problems);
        Assert.Equal(0, harness.Logs.Count);
        Assert.Empty(harness.StoreFailures.GetMeasurementSnapshot());
    }

    [Fact]
    public async Task Familia_sem_lista_de_campos_sensiveis_nao_tem_copia_longa_do_corpo()
    {
        var store = new InMemoryInteractionStore(10);
        using var harness = new Harness(Options(), store);

        await harness.Processor.ProcessAsync(Record(family: "loans"), CancellationToken.None);

        Assert.Null(Assert.Single(store.Interactions).ResponseBodyMasked);
        Assert.Empty(store.ContractValidations);
        Assert.Equal("skipped", Assert.Single(harness.Validations.GetMeasurementSnapshot()).Tags["result"]);
    }

    [Fact]
    public async Task Falha_da_guarda_e_registrada_e_nao_propaga()
    {
        var store = new FailingStore();
        using var harness = new Harness(Options(), store);

        await harness.Processor.ProcessAsync(Record(), CancellationToken.None);

        Assert.Equal(2, store.Attempts);
        var failures = harness.StoreFailures.GetMeasurementSnapshot();
        Assert.Equal(["interaction", "contract_validation"], failures.Select(failure => failure.Tags["operation"]));
        Assert.All(failures, failure => Assert.Equal(1, failure.Value));
        var logs = harness.Logs.GetSnapshot();
        Assert.Equal(["Falha ao guardar a interação id-1.", "Falha na validação assíncrona da interação id-1."], logs.Select(log => log.Message));
        Assert.All(logs, log => Assert.Equal((LogLevel.Error, "guarda fora do ar"), (log.Level, log.Exception!.Message)));
    }

    [Theory]
    [InlineData(0.0, true)]
    [InlineData(1.0, false)]
    public async Task Fora_da_amostra_ou_desligada_a_validacao_nao_roda(double sampleRate, bool enabled)
    {
        var store = new InMemoryInteractionStore(10);
        using var harness = new Harness(Options(sampleRate, enabled), store);

        await harness.Processor.ProcessAsync(Record(), CancellationToken.None);

        Assert.Single(store.Interactions);
        Assert.Empty(store.ContractValidations);
        Assert.Empty(harness.Validations.GetMeasurementSnapshot());
    }

    [Fact]
    public async Task Requisicao_abandonada_pelo_cliente_e_guardada_mas_nao_validada()
    {
        var store = new InMemoryInteractionStore(10);
        using var harness = new Harness(Options(), store);

        await harness.Processor.ProcessAsync(Record(outcome: "client_aborted", body: string.Empty), CancellationToken.None);

        Assert.Single(store.Interactions);
        Assert.Empty(harness.Validations.GetMeasurementSnapshot());
    }

    [Fact]
    public async Task Divergencia_e_registrada_em_log_metrica_e_guarda()
    {
        var store = new InMemoryInteractionStore(10);
        using var harness = new Harness(Options(), store);

        await harness.Processor.ProcessAsync(Record(body: "{\"data\":{}}"), CancellationToken.None);

        var validation = Assert.Single(store.ContractValidations);
        Assert.Equal("divergent", validation.Result);
        Assert.NotEmpty(validation.Problems);
        var measurement = Assert.Single(harness.Validations.GetMeasurementSnapshot());
        Assert.Equal((1L, "accounts", Route, "divergent"), (measurement.Value, measurement.Tags["family"], measurement.Tags["route"], measurement.Tags["result"]));
        var log = Assert.Single(harness.Logs.GetSnapshot());
        Assert.Equal(LogLevel.Warning, log.Level);
        Assert.StartsWith($"Divergência de contrato em GET {Route} (status 200, interação id-1): ", log.Message);
    }

    [Fact]
    public async Task Processador_em_segundo_plano_esvazia_a_fila_e_para_quando_ela_fecha()
    {
        var store = new InMemoryInteractionStore(10);
        var options = Options();
        options.Storage.Provider = StorageProvider.Memory;
        using var harness = new Harness(options, store);

        Assert.True(harness.Queue.TryEnqueue(Record("a")));
        Assert.True(harness.Queue.TryEnqueue(Record("b")));
        harness.Queue.Complete();
        await harness.Processor.StartAsync(CancellationToken.None);
        await harness.Processor.ExecuteTask!;

        Assert.Equal(["a", "b"], store.Interactions.Select(record => record.InteractionId));
        Assert.False(harness.Queue.TryEnqueue(Record("c")));
        Assert.Equal(0, harness.Logs.Count);
    }

    [Fact]
    public async Task Processador_avisa_quando_a_guarda_esta_desligada_e_encerra_sem_erro_ao_parar()
    {
        using var harness = new Harness(Options(), new NullInteractionStore());

        await harness.Processor.StartAsync(CancellationToken.None);
        await GatewayFactory.WaitAsync(() => harness.Logs.Count == 1, "aviso de guarda desligada");
        await harness.Processor.StopAsync(CancellationToken.None);
        await harness.Processor.ExecuteTask!;

        var log = Assert.Single(harness.Logs.GetSnapshot());
        Assert.Equal((LogLevel.Warning, "Guarda das interações desligada (Gateway:Storage:Provider=None)."), (log.Level, log.Message));
    }

    [Fact]
    public void Fila_cheia_descarta_a_interacao_nova_conta_e_registra_sem_lancar()
    {
        using var harness = new Harness(Options(queueCapacity: 2), new NullInteractionStore());

        Assert.True(harness.Queue.TryEnqueue(Record("a")));
        Assert.True(harness.Queue.TryEnqueue(Record("b")));
        Assert.True(harness.Queue.TryEnqueue(Record("c")));

        Assert.Equal(1, Assert.Single(harness.Dropped.GetMeasurementSnapshot()).Value);
        var log = Assert.Single(harness.Logs.GetSnapshot());
        Assert.Equal((LogLevel.Warning, "Fila da guarda cheia: interação c descartada."), (log.Level, log.Message));
        Assert.True(harness.Queue.Reader.TryRead(out var first));
        Assert.Equal("a", first.InteractionId);
        Assert.True(harness.Queue.Reader.TryRead(out var second));
        Assert.Equal("b", second.InteractionId);
        Assert.False(harness.Queue.Reader.TryRead(out _));
    }

    [Fact]
    public async Task Guarda_em_memoria_mantem_so_os_ultimos_itens()
    {
        var store = new InMemoryInteractionStore(2);
        foreach (var id in new[] { "a", "b", "c" })
        {
            await store.SaveInteractionAsync(Record(id), CancellationToken.None);
            await store.SaveContractValidationAsync(new ContractValidationRecord(id, GatewayFactory.Now, "f", "r", "GET", 200, "valid", []), CancellationToken.None);
        }

        Assert.Equal(["b", "c"], store.Interactions.Select(record => record.InteractionId));
        Assert.Equal(["b", "c"], store.ContractValidations.Select(record => record.InteractionId));
    }

    [Fact]
    public async Task Guarda_desligada_aceita_tudo_sem_gravar()
    {
        var store = new NullInteractionStore();

        await store.SaveInteractionAsync(Record(), CancellationToken.None);
        await store.SaveContractValidationAsync(new ContractValidationRecord("a", GatewayFactory.Now, "f", "r", "GET", 200, "valid", []), CancellationToken.None);
    }

    [Theory]
    [InlineData(StorageProvider.None, typeof(NullInteractionStore))]
    [InlineData(StorageProvider.Memory, typeof(InMemoryInteractionStore))]
    [InlineData(StorageProvider.ClickHouse, typeof(ClickHouseInteractionStore))]
    public void Guarda_e_escolhida_pela_configuracao(StorageProvider provider, Type expected)
    {
        var options = new GatewayOptions();
        options.Storage.Provider = provider;
        options.Storage.ClickHouse.ConnectionString = "Host=localhost;Port=8123";
        using var services = new ServiceCollection().AddSingleton(Microsoft.Extensions.Options.Options.Create(options)).BuildServiceProvider();

        Assert.IsType(expected, InteractionStoreFactory.Create(services));
    }

    [Fact]
    public void Mascara_campos_sensiveis_em_qualquer_nivel_e_preserva_o_resto()
    {
        const string json = """{"data":[{"number":"123","nome":"é&","aninhado":{"number":456,"cpf":{"x":1},"outros":[{"cpf":"1"},7,null]}}],"Number":"maiúscula fica"}""";

        Assert.Equal(
            """{"data":[{"number":"***","nome":"é&","aninhado":{"number":"***","cpf":"***","outros":[{"cpf":"***"},7,null]}}],"Number":"maiúscula fica"}""",
            SensitiveFieldMasker.Apply(json, ["number", "cpf"]));
        Assert.Equal("***", SensitiveFieldMasker.Mask);
    }

    [Fact]
    public void Sem_lista_de_campos_ou_com_corpo_ilegivel_nao_ha_copia_longa()
    {
        Assert.Null(SensitiveFieldMasker.Apply("{\"a\":1}", null));
        Assert.Null(SensitiveFieldMasker.Apply("{\"a\":1}", []));
        Assert.Null(SensitiveFieldMasker.Apply("nao e json", ["a"]));
        Assert.Null(SensitiveFieldMasker.Apply("", ["a"]));
        Assert.Null(SensitiveFieldMasker.Apply("null", ["a"]));
        Assert.Equal("[1,\"a\"]", SensitiveFieldMasker.Apply("[1,\"a\"]", ["a"]));
    }

    [Theory]
    [InlineData(1.0, true, 0.999999, true)]
    [InlineData(1.0, true, 0.0, true)]
    [InlineData(0.0, true, 0.0, false)]
    [InlineData(0.25, true, 0.24, true)]
    [InlineData(0.25, true, 0.25, false)]
    [InlineData(0.25, true, 0.9, false)]
    [InlineData(1.0, false, 0.0, false)]
    public void Amostragem_respeita_a_taxa_configurada(double rate, bool enabled, double drawn, bool expected)
    {
        var sampler = new ContractSampler(Microsoft.Extensions.Options.Options.Create(Options(rate, enabled)), () => drawn);

        Assert.Equal(expected, sampler.ShouldValidate());
    }

    [Fact]
    public void Amostragem_padrao_sorteia_de_verdade()
    {
        var sampler = new ContractSampler(Microsoft.Extensions.Options.Options.Create(Options(0.5)));

        var results = Enumerable.Range(0, 400).Select(_ => sampler.ShouldValidate()).ToList();

        Assert.Contains(true, results);
        Assert.Contains(false, results);
    }

    [Fact]
    public void Prazos_de_guarda_padrao_sao_15_dias_para_o_sensivel_e_5_anos_para_auditoria()
    {
        var options = new ClickHouseOptions();

        Assert.Equal((15, 1825), (options.SensitiveRetentionDays, options.AuditRetentionDays));
        Assert.Equal(("open_finance.gateway_interactions", "open_finance.gateway_contract_validations"), (options.InteractionsTable, options.ContractValidationsTable));
    }

    [Fact]
    public void O_ddl_documentado_e_a_saida_do_gerador_com_os_padroes()
    {
        var documented = File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "docs", "clickhouse.sql"));

        Assert.Equal(documented, ClickHouseSchema.Render(new ClickHouseOptions()));
        Assert.Contains("response_body         String CODEC(ZSTD(3)) TTL toDateTime(timestamp) + INTERVAL 15 DAY,", documented);
        Assert.Equal(2, documented.Split("TTL toDateTime(timestamp) + INTERVAL 1825 DAY DELETE;").Length - 1);
        Assert.DoesNotContain("{{", documented);
    }

    [Fact]
    public void O_ddl_usa_os_prazos_e_os_nomes_de_tabela_da_configuracao()
    {
        var ddl = ClickHouseSchema.Render(new ClickHouseOptions
        {
            InteractionsTable = "auditoria.interacoes", ContractValidationsTable = "auditoria.validacoes",
            SensitiveRetentionDays = 7, AuditRetentionDays = 3650,
        });

        Assert.Contains("CREATE TABLE IF NOT EXISTS auditoria.interacoes\n", ddl);
        Assert.Contains("CREATE TABLE IF NOT EXISTS auditoria.validacoes\n", ddl);
        Assert.Contains("FROM auditoria.interacoes", ddl);
        Assert.Contains("TTL toDateTime(timestamp) + INTERVAL 7 DAY,", ddl);
        Assert.Equal(2, ddl.Split("TTL toDateTime(timestamp) + INTERVAL 3650 DAY DELETE;").Length - 1);
        Assert.DoesNotContain("INTERVAL 15 DAY", ddl);
        Assert.DoesNotContain("INTERVAL 1825 DAY", ddl);
        Assert.DoesNotContain("open_finance.gateway", ddl);
        Assert.DoesNotContain("{{", ddl);
    }
}
