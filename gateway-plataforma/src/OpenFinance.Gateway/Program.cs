using OpenFinance.Gateway;
using OpenFinance.Gateway.Brands;
using OpenFinance.Gateway.Configuration;
using OpenFinance.Gateway.ContractValidation;
using OpenFinance.Gateway.Envelope;
using OpenFinance.Gateway.Errors;
using OpenFinance.Gateway.Headers;
using OpenFinance.Gateway.Observability;
using OpenFinance.Gateway.Product;
using OpenFinance.Gateway.Routing;
using OpenFinance.Gateway.Storage;
using OpenTelemetry.Metrics;
using OpenTelemetry.Resources;
using OpenTelemetry.Trace;

var builder = WebApplication.CreateBuilder(args);

// "--print-clickhouse-ddl": imprime o DDL com os nomes de tabela e os prazos da configuração e sai.
if (args.Contains("--print-clickhouse-ddl"))
{
    var storage = builder.Configuration.GetSection(GatewayOptions.SectionName).Get<GatewayOptions>()?.Storage ?? new StorageOptions();
    Console.Write(ClickHouseSchema.Render(storage.ClickHouse));
    return;
}

builder.Services.AddOptions<GatewayOptions>()
    .Bind(builder.Configuration.GetSection(GatewayOptions.SectionName))
    .Validate(GatewayOptionsValidation.IsValid, GatewayOptionsValidation.Message)
    .ValidateOnStart();

builder.Services.AddSingleton(TimeProvider.System);
builder.Services.AddSingleton<RouteTable>();
builder.Services.AddSingleton<BrandResolver>();
builder.Services.AddSingleton<GatewayMetrics>();
builder.Services.AddSingleton<GatewayEndpoint>();

// YARP só como encaminhador (IHttpForwarder): a tabela de rotas e o envelope são do gateway.
builder.Services.AddHttpForwarder();
builder.Services.AddSingleton(_ => ProductInvoker.CreateDefault());
builder.Services.AddSingleton<ProductClient>();

// Guarda das interações e validação assíncrona, fora do caminho da resposta.
builder.Services.AddSingleton<InteractionQueue>();
builder.Services.AddSingleton<ContractSampler>(services => new ContractSampler(services.GetRequiredService<Microsoft.Extensions.Options.IOptions<GatewayOptions>>()));
builder.Services.AddSingleton<ContractValidator>();
builder.Services.AddSingleton<IInteractionStore>(InteractionStoreFactory.Create);
builder.Services.AddHostedService<InteractionProcessor>();

// OpenTelemetry: métricas do gateway e rastros. O exportador OTLP usa as variáveis OTEL_EXPORTER_OTLP_*.
builder.Services.AddOpenTelemetry()
    .ConfigureResource(resource => resource.AddService("open-finance-gateway"))
    .WithMetrics(metricsBuilder => metricsBuilder
        .AddMeter(GatewayMetrics.MeterName)
        .AddAspNetCoreInstrumentation()
        .AddHttpClientInstrumentation()
        .AddOtlpExporter())
    .WithTracing(tracing => tracing
        .AddAspNetCoreInstrumentation()
        .AddHttpClientInstrumentation()
        .AddSource("Yarp.ReverseProxy")
        .AddOtlpExporter());

var app = builder.Build();

// Falha inesperada do próprio gateway: 500 no formato do Open, com o interaction id.
app.UseExceptionHandler(errorApp => errorApp.Run(async context =>
{
    var body = EnvelopeWriter.Error(GatewayErrors.Unexpected, Meta.ForError(DateTimeOffset.UtcNow, includeTotals: true));
    context.Response.StatusCode = StatusCodes.Status500InternalServerError;
    context.Response.ContentType = GatewayEndpoint.ErrorContentType;
    context.Response.Headers[GatewayHeaders.InteractionId] = GatewayHeaders.ResolveInteractionId(context.Request.Headers);
    await context.Response.Body.WriteAsync(body);
}));

app.MapGet("/health", () => Results.Ok(new { status = "ok" }));
app.Map("/{**path}", (HttpContext context, GatewayEndpoint endpoint) => endpoint.HandleAsync(context));

app.Run();

/// <summary>Ponto de entrada, visível para os testes de integração.</summary>
public partial class Program;
