using Microsoft.Extensions.Options;
using OpenFinance.Gateway.Configuration;
using OpenFinance.Gateway.ContractValidation;
using OpenFinance.Gateway.Observability;
using OpenFinance.Gateway.Product;

namespace OpenFinance.Gateway.Storage;

/// <summary>
/// Processador em segundo plano: tira as interações da fila, grava na guarda e valida uma amostra
/// contra o YAML (estilo MQD). Nada aqui bloqueia ou altera a resposta ao cliente.
/// </summary>
public sealed class InteractionProcessor(
    InteractionQueue queue,
    IInteractionStore store,
    ContractSampler sampler,
    ContractValidator validator,
    GatewayMetrics metrics,
    IOptions<GatewayOptions> options,
    ILogger<InteractionProcessor> logger) : BackgroundService
{
    private readonly StorageOptions _storage = options.Value.Storage;

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        if (_storage.Provider == StorageProvider.None)
        {
            logger.LogWarning("Guarda das interações desligada (Gateway:Storage:Provider=None).");
        }

        try
        {
            await foreach (var record in queue.Reader.ReadAllAsync(stoppingToken))
            {
                await ProcessAsync(record, stoppingToken);
            }
        }
        catch (OperationCanceledException)
        {
            // Encerramento do serviço.
        }
    }

    public async Task ProcessAsync(InteractionRecord record, CancellationToken cancellationToken)
    {
        try
        {
            _storage.SensitiveFields.TryGetValue(record.Family, out var sensitiveFields);
            var masked = SensitiveFieldMasker.Apply(record.ResponseBody, sensitiveFields);
            await store.SaveInteractionAsync(record with { ResponseBodyMasked = masked }, cancellationToken);
        }
        catch (Exception exception)
        {
            metrics.RecordStoreFailure("interaction");
            logger.LogError(exception, "Falha ao guardar a interação {InteractionId}.", record.InteractionId);
        }

        if (record.Outcome == Outcomes.ClientAborted || !sampler.ShouldValidate())
        {
            return;
        }

        try
        {
            await ValidateAsync(record, cancellationToken);
        }
        catch (Exception exception)
        {
            metrics.RecordStoreFailure("contract_validation");
            logger.LogError(exception, "Falha na validação assíncrona da interação {InteractionId}.", record.InteractionId);
        }
    }

    private async Task ValidateAsync(InteractionRecord record, CancellationToken cancellationToken)
    {
        var check = validator.Validate(record.Family, record.Method, record.Route, record.StatusCode, record.ResponseBody);
        metrics.RecordContractValidation(record.Family, record.Route, check.Result);
        if (check.Result == ContractCheck.Skipped)
        {
            return;
        }

        if (check.Result == ContractCheck.Divergent)
        {
            logger.LogWarning(
                "Divergência de contrato em {Method} {Route} (status {StatusCode}, interação {InteractionId}): {Problems}",
                record.Method, record.Route, record.StatusCode, record.InteractionId, string.Join(" | ", check.Problems));
        }

        await store.SaveContractValidationAsync(
            new ContractValidationRecord(record.InteractionId, record.Timestamp, record.Family, record.Route, record.Method, record.StatusCode, check.Result, check.Problems),
            cancellationToken);
    }
}
