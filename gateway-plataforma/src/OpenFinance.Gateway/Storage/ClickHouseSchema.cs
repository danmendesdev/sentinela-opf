using System.Globalization;
using OpenFinance.Gateway.Configuration;

namespace OpenFinance.Gateway.Storage;

/// <summary>
/// DDL das tabelas do ClickHouse, com os nomes e os prazos de guarda vindos da configuração
/// (Gateway:Storage:ClickHouse). docs/clickhouse.sql é a saída com os padrões: 15 dias para o corpo
/// completo e 1825 dias (5 anos) para a guarda de auditoria.
/// </summary>
public static class ClickHouseSchema
{
    public static string Render(ClickHouseOptions options) => Template
        .Replace("{{TABELA_INTERACOES}}", options.InteractionsTable, StringComparison.Ordinal)
        .Replace("{{TABELA_VALIDACOES}}", options.ContractValidationsTable, StringComparison.Ordinal)
        .Replace("{{DIAS_CORPO_SENSIVEL}}", options.SensitiveRetentionDays.ToString(CultureInfo.InvariantCulture), StringComparison.Ordinal)
        .Replace("{{DIAS_GUARDA_AUDITORIA}}", options.AuditRetentionDays.ToString(CultureInfo.InvariantCulture), StringComparison.Ordinal);

    private const string Template = """
        -- Guarda das interações do gateway da Plataforma Open Finance no ClickHouse.
        --
        -- [validar com segurança e jurídico]
        --   * Quais campos do corpo são sensíveis (lista em Gateway:Storage:SensitiveFields) e por quanto tempo ficam.
        --   * Os prazos: 15 dias para o corpo completo e 5 anos para a guarda de auditoria (os dois configuráveis).
        --   * Quem pode ler a coluna response_body (o corpo completo, com dados do cliente).
        --
        -- [validar com o time de dados] Este DDL NÃO foi executado contra um servidor ClickHouse neste ambiente.
        -- Rode em homologação antes de usar e ajuste motor (ReplicatedMergeTree em cluster), partição e ordenação.
        --
        -- Como a separação funciona:
        --   * response_body        = corpo completo da resposta. TTL de coluna: depois de 15 dias o valor vira ''.
        --   * response_body_masked = o mesmo corpo com o valor dos campos sensíveis trocado por "***". Fica pelo
        --                            prazo de auditoria.
        --                            É NULL quando a família não tem lista de campos sensíveis configurada.
        --   * A linha inteira (interaction id, rota, status, latências, paginação) fica pelo prazo de auditoria.
        --
        -- Prazos configuráveis (Gateway:Storage:ClickHouse), com estes padrões:
        --   SensitiveRetentionDays = 15    corpo completo (dados sensíveis)
        --   AuditRetentionDays     = 1825  guarda para auditoria (5 anos): a linha inteira e o corpo mascarado
        -- Este arquivo é a saída de ClickHouseSchema.Render com os padrões. Para gerar com a configuração do ambiente:
        --   dotnet run --project src/OpenFinance.Gateway -- --print-clickhouse-ddl
        -- Para mudar o prazo de uma tabela que já existe: ALTER TABLE ... MODIFY TTL ... e
        -- ALTER TABLE ... MODIFY COLUMN response_body String CODEC(ZSTD(3)) TTL ...

        -- O banco das tabelas precisa existir (ex.: CREATE DATABASE IF NOT EXISTS open_finance;).

        CREATE TABLE IF NOT EXISTS {{TABELA_INTERACOES}}
        (
            interaction_id        String,
            timestamp             DateTime64(3, 'UTC'),
            brand                 LowCardinality(String),
            family                LowCardinality(String),
            route                 LowCardinality(String),
            method                LowCardinality(String),
            status_code           UInt16,
            outcome               LowCardinality(String),
            product_latency_ms    Nullable(Float64),
            total_latency_ms      Float64,
            requested_page        Nullable(Int32),
            requested_page_size   Nullable(Int32),
            effective_page        Nullable(Int32),
            effective_page_size   Nullable(Int32),
            -- Coluna sensível: TTL curto (padrão de 15 dias). [validar com segurança e jurídico]
            response_body         String CODEC(ZSTD(3)) TTL toDateTime(timestamp) + INTERVAL {{DIAS_CORPO_SENSIVEL}} DAY,
            response_body_masked  Nullable(String) CODEC(ZSTD(3)),
            problem               Nullable(String),
            contract_violation    LowCardinality(Nullable(String)),
            INDEX idx_interaction_id interaction_id TYPE bloom_filter GRANULARITY 4
        )
        ENGINE = MergeTree
        PARTITION BY toYYYYMM(timestamp)
        ORDER BY (family, route, timestamp)
        -- Linha inteira: prazo da guarda para auditoria. [validar com segurança e jurídico]
        TTL toDateTime(timestamp) + INTERVAL {{DIAS_GUARDA_AUDITORIA}} DAY DELETE;

        -- Resultado da validação assíncrona de contrato (estilo MQD). Não guarda corpo, só os problemas encontrados.
        -- [validar com segurança e jurídico] As mensagens de problema podem citar o caminho do campo, não o valor.
        CREATE TABLE IF NOT EXISTS {{TABELA_VALIDACOES}}
        (
            interaction_id  String,
            timestamp       DateTime64(3, 'UTC'),
            family          LowCardinality(String),
            route           LowCardinality(String),
            method          LowCardinality(String),
            status_code     UInt16,
            result          LowCardinality(String),   -- valid | divergent
            problems        Array(String),
            INDEX idx_interaction_id interaction_id TYPE bloom_filter GRANULARITY 4
        )
        ENGINE = MergeTree
        PARTITION BY toYYYYMM(timestamp)
        ORDER BY (family, route, timestamp)
        TTL toDateTime(timestamp) + INTERVAL {{DIAS_GUARDA_AUDITORIA}} DAY DELETE;

        -- O gateway grava uma linha por requisição. Para o servidor agrupar as gravações em lotes:
        -- ALTER USER gateway SETTINGS async_insert = 1, wait_for_async_insert = 0;

        -- Consulta típica de um chamado: o que foi respondido para um interaction id.
        -- SELECT timestamp, route, status_code, outcome, total_latency_ms, response_body_masked
        -- FROM {{TABELA_INTERACOES}}
        -- WHERE interaction_id = '...';

        """;
}
