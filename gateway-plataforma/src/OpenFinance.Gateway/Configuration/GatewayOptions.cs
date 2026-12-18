namespace OpenFinance.Gateway.Configuration;

/// <summary>Configuração do gateway (seção "Gateway" do appsettings).</summary>
public sealed class GatewayOptions
{
    public const string SectionName = "Gateway";

    /// <summary>Cabeçalho de onde vem o slug da marca. [validar] Nome e origem, com o fornecedor.</summary>
    public string BrandHeaderName { get; set; } = "x-brand";

    /// <summary>
    /// Cabeçalho em que o fornecedor de segurança manda o código do cliente (o nome real é customerCode).
    /// O produto sempre o recebe como customerCode.
    /// </summary>
    public string CustomerIdHeaderName { get; set; } = "customerCode";

    /// <summary>Marcas: slug → URL pública base, usada nos links.</summary>
    public Dictionary<string, BrandOptions> Brands { get; set; } = new(StringComparer.OrdinalIgnoreCase);

    /// <summary>Tabela de rotas: família, versão, caminho e API do produto.</summary>
    public List<GatewayRouteOptions> Routes { get; set; } = [];

    public StorageOptions Storage { get; set; } = new();

    public ContractValidationOptions ContractValidation { get; set; } = new();
}

public sealed class BrandOptions
{
    /// <summary>URL pública base da marca, sem barra no fim (ex.: https://api.dreambank.example).</summary>
    public string PublicBaseUrl { get; set; } = string.Empty;
}

public sealed class GatewayRouteOptions
{
    /// <summary>Família da API (ex.: accounts).</summary>
    public string Family { get; set; } = string.Empty;

    /// <summary>Versão da spec devolvida em x-v (ex.: 2.4.2). [validar] As versões reais em produção.</summary>
    public string Version { get; set; } = string.Empty;

    public string Method { get; set; } = "GET";

    /// <summary>
    /// Caminho público completo, com parâmetros entre chaves (ex.: /open-banking/accounts/v2/accounts/{accountId}).
    /// Terminado em {**resto}, é a rota de repasse da família: deve ser a última da família na lista.
    /// </summary>
    public string PathPattern { get; set; } = string.Empty;

    /// <summary>Se a rota é paginada: valida page e page-size e exige os cabeçalhos x-pagination-* do produto.</summary>
    public bool Paginated { get; set; }

    /// <summary>
    /// Se o YAML da rota pede totalRecords e totalPages no meta e o link last.
    /// Em accounts só as rotas de transações não pedem (meta só com requestDateTime, sem last): nelas o
    /// produto manda x-pagination-page-size e x-pagination-has-next em vez dos totais.
    /// </summary>
    public bool IncludeTotals { get; set; } = true;

    /// <summary>Endereço base da API do produto (ex.: http://contas.produto.svc.cluster.local).</summary>
    public string ProductBaseAddress { get; set; } = string.Empty;

    /// <summary>
    /// Janela de fromBookingDate/toBookingDate no passado, em dias (6 = de D-6 em diante, a regra de
    /// transactions-current). Data mais antiga é recusada com 422 sem chamar o produto. Sem valor, não valida.
    /// </summary>
    public int? BookingDateMaxPastDays { get; set; }

    /// <summary>Tempo máximo de espera pelo produto. Depois dele, o gateway responde 504.</summary>
    public TimeSpan Timeout { get; set; } = TimeSpan.FromSeconds(5);
}

public enum StorageProvider
{
    /// <summary>Não guarda nada (só registra um aviso na subida).</summary>
    None,

    /// <summary>Guarda em memória, com limite. Para testes e desenvolvimento.</summary>
    Memory,

    /// <summary>Guarda no ClickHouse.</summary>
    ClickHouse,
}

public sealed class StorageOptions
{
    public StorageProvider Provider { get; set; } = StorageProvider.None;

    /// <summary>Tamanho da fila em memória. Fila cheia descarta a interação nova e conta na métrica.</summary>
    public int QueueCapacity { get; set; } = 10_000;

    /// <summary>Quantas interações a guarda em memória mantém.</summary>
    public int MemoryCapacity { get; set; } = 1_000;

    public ClickHouseOptions ClickHouse { get; set; } = new();

    /// <summary>
    /// Campos sensíveis do corpo, por família. Na cópia guardada para auditoria, o valor deles é mascarado.
    /// Família sem lista não tem cópia do corpo na guarda de auditoria.
    /// [validar com segurança e jurídico] Quais campos e por quanto tempo.
    /// </summary>
    public Dictionary<string, List<string>> SensitiveFields { get; set; } = new(StringComparer.OrdinalIgnoreCase);
}

public sealed class ClickHouseOptions
{
    /// <summary>Ex.: Host=clickhouse;Port=8123;Protocol=http;Username=gateway;Password=...;Database=open_finance</summary>
    public string ConnectionString { get; set; } = string.Empty;

    public string InteractionsTable { get; set; } = "open_finance.gateway_interactions";

    public string ContractValidationsTable { get; set; } = "open_finance.gateway_contract_validations";

    /// <summary>
    /// Prazo, em dias, do corpo completo da resposta (dados sensíveis). Padrão: 15 dias.
    /// [validar com segurança e jurídico]
    /// </summary>
    public int SensitiveRetentionDays { get; set; } = 15;

    /// <summary>
    /// Prazo, em dias, da guarda para auditoria (a linha inteira e o corpo mascarado). Padrão: 1825 dias (5 anos).
    /// [validar com segurança e jurídico]
    /// </summary>
    public int AuditRetentionDays { get; set; } = 1825;
}

public sealed class ContractValidationOptions
{
    public bool Enabled { get; set; } = true;

    /// <summary>Fração das respostas validada contra o YAML: 0 = nenhuma, 1 = todas.</summary>
    public double SampleRate { get; set; } = 0.1;

    /// <summary>YAML oficial por família (caminho relativo ao diretório do binário, ou absoluto).</summary>
    public Dictionary<string, string> Specs { get; set; } = new(StringComparer.OrdinalIgnoreCase);
}
