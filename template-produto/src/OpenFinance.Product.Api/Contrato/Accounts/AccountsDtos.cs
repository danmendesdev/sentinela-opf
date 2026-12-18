using System.Text.Json.Serialization;

namespace OpenFinance.Product.Api.Contrato.Accounts;

// =====================================================================================
// DTOs da API Accounts v2 (contracts/accounts.yaml, versão 2.4.2), campo a campo.
// Os nomes JSON são os da especificação. Campos opcionais nulos são omitidos na resposta.
// Não altere: estes tipos SÃO o contrato. Quem converte do domínio para cá é Produto/Mapping.
// =====================================================================================

/// <summary>Valor monetário (amount como string com 2 a 4 casas; currency ISO-4217).</summary>
public sealed record AmountDto(
    [property: JsonPropertyName("amount")] string Amount,
    [property: JsonPropertyName("currency")] string Currency);

/// <summary>Schema AccountData: item da lista GET /accounts.</summary>
public sealed record AccountDataDto
{
    [JsonPropertyName("brandName")]
    public required string BrandName { get; init; }

    [JsonPropertyName("companyCnpj")]
    public required string CompanyCnpj { get; init; }

    /// <summary>EnumAccountType.</summary>
    [JsonPropertyName("type")]
    public required string Type { get; init; }

    [JsonPropertyName("compeCode")]
    public required string CompeCode { get; init; }

    /// <summary>Obrigatório quando type é diferente de CONTA_PAGAMENTO_PRE_PAGA.</summary>
    [JsonPropertyName("branchCode")]
    public string? BranchCode { get; init; }

    [JsonPropertyName("number")]
    public required string Number { get; init; }

    [JsonPropertyName("checkDigit")]
    public required string CheckDigit { get; init; }

    [JsonPropertyName("accountId")]
    public required string AccountId { get; init; }
}

/// <summary>Schema AccountIdentificationData: GET /accounts/{accountId}.</summary>
public sealed record AccountIdentificationDataDto
{
    [JsonPropertyName("compeCode")]
    public required string CompeCode { get; init; }

    [JsonPropertyName("branchCode")]
    public string? BranchCode { get; init; }

    [JsonPropertyName("number")]
    public required string Number { get; init; }

    [JsonPropertyName("checkDigit")]
    public required string CheckDigit { get; init; }

    /// <summary>EnumAccountType.</summary>
    [JsonPropertyName("type")]
    public required string Type { get; init; }

    /// <summary>EnumAccountSubType.</summary>
    [JsonPropertyName("subtype")]
    public required string Subtype { get; init; }

    [JsonPropertyName("currency")]
    public required string Currency { get; init; }
}

/// <summary>Schema AccountBalancesData: GET /accounts/{accountId}/balances.</summary>
public sealed record AccountBalancesDataDto
{
    [JsonPropertyName("availableAmount")]
    public required AmountDto AvailableAmount { get; init; }

    [JsonPropertyName("blockedAmount")]
    public required AmountDto BlockedAmount { get; init; }

    [JsonPropertyName("automaticallyInvestedAmount")]
    public required AmountDto AutomaticallyInvestedAmount { get; init; }

    /// <summary>ISO 8601 UTC sem milissegundos, ex.: 2021-05-21T08:30:00Z.</summary>
    [JsonPropertyName("updateDateTime")]
    public required string UpdateDateTime { get; init; }
}

/// <summary>
/// Schema AccountOverdraftLimitsData: GET /accounts/{accountId}/overdraft-limits.
/// Todos os campos são opcionais; conta sem limite responde "data": {}.
/// </summary>
public sealed record AccountOverdraftLimitsDataDto
{
    [JsonPropertyName("overdraftContractedLimit")]
    public AmountDto? OverdraftContractedLimit { get; init; }

    [JsonPropertyName("overdraftUsedLimit")]
    public AmountDto? OverdraftUsedLimit { get; init; }

    [JsonPropertyName("unarrangedOverdraftAmount")]
    public AmountDto? UnarrangedOverdraftAmount { get; init; }
}

/// <summary>Schema AccountTransactionsData: itens de /transactions e /transactions-current.</summary>
public sealed record AccountTransactionsDataDto
{
    [JsonPropertyName("transactionId")]
    public required string TransactionId { get; init; }

    /// <summary>EnumCompletedAuthorisedPaymentIndicator.</summary>
    [JsonPropertyName("completedAuthorisedPaymentType")]
    public required string CompletedAuthorisedPaymentType { get; init; }

    /// <summary>EnumCreditDebitIndicator.</summary>
    [JsonPropertyName("creditDebitType")]
    public required string CreditDebitType { get; init; }

    [JsonPropertyName("transactionName")]
    public required string TransactionName { get; init; }

    /// <summary>EnumTransactionTypes.</summary>
    [JsonPropertyName("type")]
    public required string Type { get; init; }

    [JsonPropertyName("transactionAmount")]
    public required AmountDto TransactionAmount { get; init; }

    /// <summary>ISO 8601 UTC com milissegundos, ex.: 2016-01-29T12:29:03.374Z.</summary>
    [JsonPropertyName("transactionDateTime")]
    public required string TransactionDateTime { get; init; }

    [JsonPropertyName("partieCnpjCpf")]
    public string? PartieCnpjCpf { get; init; }

    /// <summary>EnumPartiePersonType.</summary>
    [JsonPropertyName("partiePersonType")]
    public string? PartiePersonType { get; init; }

    [JsonPropertyName("partieCompeCode")]
    public string? PartieCompeCode { get; init; }

    [JsonPropertyName("partieBranchCode")]
    public string? PartieBranchCode { get; init; }

    [JsonPropertyName("partieNumber")]
    public string? PartieNumber { get; init; }

    [JsonPropertyName("partieCheckDigit")]
    public string? PartieCheckDigit { get; init; }
}
