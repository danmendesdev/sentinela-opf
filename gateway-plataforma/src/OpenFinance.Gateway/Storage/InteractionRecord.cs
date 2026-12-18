namespace OpenFinance.Gateway.Storage;

/// <summary>O que o gateway guarda de cada chamada (lista do contrato interno).</summary>
public sealed record InteractionRecord
{
    public required string InteractionId { get; init; }

    public required DateTimeOffset Timestamp { get; init; }

    /// <summary>Slug da marca; vazio quando não foi identificada.</summary>
    public string Brand { get; init; } = string.Empty;

    /// <summary>Família da rota; vazia quando a rota não existe na tabela.</summary>
    public string Family { get; init; } = string.Empty;

    /// <summary>Padrão da rota (com {parametros}), não o caminho real: o accountId não é guardado aqui.</summary>
    public string Route { get; init; } = string.Empty;

    public required string Method { get; init; }

    public required int StatusCode { get; init; }

    public required string Outcome { get; init; }

    /// <summary>Latência do produto em milissegundos; null quando o produto não foi chamado.</summary>
    public double? ProductLatencyMs { get; init; }

    public required double TotalLatencyMs { get; init; }

    public int? RequestedPage { get; init; }

    public int? RequestedPageSize { get; init; }

    public int? EffectivePage { get; init; }

    public int? EffectivePageSize { get; init; }

    /// <summary>Corpo completo da resposta. Sensível: vida curta na guarda (TTL de 15 dias no ClickHouse).</summary>
    public string ResponseBody { get; init; } = string.Empty;

    /// <summary>Corpo com os campos sensíveis mascarados, para a guarda de auditoria; null se a família não tem lista de campos sensíveis.</summary>
    public string? ResponseBodyMasked { get; init; }

    /// <summary>Motivo técnico de um erro do gateway ou de uma violação de contrato (não vai ao cliente).</summary>
    public string? Problem { get; init; }

    /// <summary>Motivo da violação do contrato interno pelo produto; null quando não houve.</summary>
    public string? ContractViolation { get; init; }
}

/// <summary>Resultado de uma validação assíncrona de contrato.</summary>
public sealed record ContractValidationRecord(
    string InteractionId,
    DateTimeOffset Timestamp,
    string Family,
    string Route,
    string Method,
    int StatusCode,
    string Result,
    IReadOnlyList<string> Problems);
