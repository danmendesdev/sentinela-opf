using System.Diagnostics;
using System.Diagnostics.Metrics;

namespace OpenFinance.Gateway.Observability;

/// <summary>
/// Métricas do gateway (OpenTelemetry). Latência e disponibilidade por rota e produto:
/// a disponibilidade sai de gateway.product.calls, pela etiqueta outcome.
/// </summary>
public sealed class GatewayMetrics
{
    public const string MeterName = "OpenFinance.Gateway";

    private readonly Histogram<double> _requestDuration;
    private readonly Histogram<double> _productDuration;
    private readonly Counter<long> _productCalls;
    private readonly Counter<long> _interactionsDropped;
    private readonly Counter<long> _storeFailures;
    private readonly Counter<long> _contractValidations;
    private readonly Counter<long> _contractViolations;

    public GatewayMetrics(IMeterFactory meterFactory)
    {
        var meter = meterFactory.Create(MeterName);
        _requestDuration = meter.CreateHistogram<double>("gateway.request.duration", "ms", "Latência total da requisição no gateway.");
        _productDuration = meter.CreateHistogram<double>("gateway.product.duration", "ms", "Latência da chamada à API do produto.");
        _productCalls = meter.CreateCounter<long>("gateway.product.calls", description: "Chamadas à API do produto, por desfecho.");
        _interactionsDropped = meter.CreateCounter<long>("gateway.interactions.dropped", description: "Interações descartadas porque a fila da guarda estava cheia.");
        _storeFailures = meter.CreateCounter<long>("gateway.interactions.store_failures", description: "Falhas ao gravar na guarda das interações.");
        _contractViolations = meter.CreateCounter<long>("gateway.contract.violations", description: "Respostas do produto fora do contrato interno, por produto, rota e motivo.");
        _contractValidations = meter.CreateCounter<long>("gateway.contract.validations", description: "Validações assíncronas de contrato, por resultado.");
    }

    public void RecordRequest(TimeSpan elapsed, string family, string route, string brand, int status, string outcome) =>
        _requestDuration.Record(elapsed.TotalMilliseconds, new TagList
        {
            { "family", family }, { "route", route }, { "brand", brand }, { "status", status }, { "outcome", outcome },
        });

    public void RecordProductCall(TimeSpan elapsed, string family, string route, string product, string outcome)
    {
        var tags = new TagList { { "family", family }, { "route", route }, { "product", product }, { "outcome", outcome } };
        _productDuration.Record(elapsed.TotalMilliseconds, tags);
        _productCalls.Add(1, tags);
    }

    public void RecordInteractionDropped() => _interactionsDropped.Add(1);

    public void RecordStoreFailure(string operation) => _storeFailures.Add(1, new TagList { { "operation", operation } });

    public void RecordContractViolation(string product, string route, string reason) =>
        _contractViolations.Add(1, new TagList { { "product", product }, { "route", route }, { "reason", reason } });

    public void RecordContractValidation(string family, string route, string result) =>
        _contractValidations.Add(1, new TagList { { "family", family }, { "route", route }, { "result", result } });
}
