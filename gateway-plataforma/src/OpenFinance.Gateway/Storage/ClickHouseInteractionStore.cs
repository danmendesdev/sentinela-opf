using ClickHouse.Driver;
using OpenFinance.Gateway.Configuration;

namespace OpenFinance.Gateway.Storage;

/// <summary>
/// Guarda no ClickHouse, com o cliente oficial (ClickHouse.Driver, HTTP + RowBinary).
/// Desligada por padrão: liga com Gateway:Storage:Provider=ClickHouse. As tabelas saem de ClickHouseSchema (docs/clickhouse.sql é a saída com os prazos padrão).
///
/// ATENÇÃO: esta classe não tem teste automatizado, porque precisa de um servidor ClickHouse. Ela fica
/// isolada atrás de IInteractionStore e fora da cobertura e da mutação. Valide contra um servidor antes de ligar.
/// Cada interação vira um INSERT: ligue async_insert no perfil do usuário do gateway (comando no fim do DDL).
/// </summary>
public sealed class ClickHouseInteractionStore(ClickHouseOptions options) : IInteractionStore, IDisposable
{
    private static readonly string[] InteractionColumns =
    [
        "interaction_id", "timestamp", "brand", "family", "route", "method", "status_code", "outcome",
        "product_latency_ms", "total_latency_ms", "requested_page", "requested_page_size",
        "effective_page", "effective_page_size", "response_body", "response_body_masked", "problem", "contract_violation",
    ];

    private static readonly string[] ValidationColumns =
    [
        "interaction_id", "timestamp", "family", "route", "method", "status_code", "result", "problems",
    ];

    private readonly ClickHouseClient _client = new(options.ConnectionString);

    public async Task SaveInteractionAsync(InteractionRecord record, CancellationToken cancellationToken)
    {
        object?[] row =
        [
            record.InteractionId, record.Timestamp.UtcDateTime, record.Brand, record.Family, record.Route, record.Method,
            (ushort)record.StatusCode, record.Outcome, record.ProductLatencyMs, record.TotalLatencyMs,
            record.RequestedPage, record.RequestedPageSize, record.EffectivePage, record.EffectivePageSize,
            record.ResponseBody, record.ResponseBodyMasked, record.Problem, record.ContractViolation,
        ];
        await _client.InsertBinaryAsync(options.InteractionsTable, InteractionColumns, [row!], null, cancellationToken);
    }

    public async Task SaveContractValidationAsync(ContractValidationRecord record, CancellationToken cancellationToken)
    {
        object[] row =
        [
            record.InteractionId, record.Timestamp.UtcDateTime, record.Family, record.Route, record.Method,
            (ushort)record.StatusCode, record.Result, record.Problems.ToArray(),
        ];
        await _client.InsertBinaryAsync(options.ContractValidationsTable, ValidationColumns, [row], null, cancellationToken);
    }

    public void Dispose() => _client.Dispose();
}
