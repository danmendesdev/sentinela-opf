namespace OpenFinance.Product.Api.Produto.Domain;

// =====================================================================================
// Modelos de domínio que a fonte de dados do produto devolve.
//
// Por que quase tudo é anulável? Para que "o produto não informou" seja representável.
// Se o campo fosse decimal (e não decimal?), quem esquecesse de preenchê-lo mandaria 0,00
// para o cliente sem perceber. Aqui, null significa "não informado" e o Mapping responde
// erro em vez de inventar valor. Regra da plataforma: ausência nunca vira valor bom.
//
// Estes modelos são do time: renomeie, acrescente campos e ajuste o Mapping à vontade.
// =====================================================================================

/// <summary>Valor monetário. Moeda no padrão ISO-4217 (ex.: BRL).</summary>
public sealed record Money(decimal? Amount, string? Currency);

/// <summary>Tipo da conta (Resolução 4.753).</summary>
public enum AccountType
{
    /// <summary>Conta de depósito à vista (conta corrente).</summary>
    Checking = 1,

    /// <summary>Conta poupança.</summary>
    Savings,

    /// <summary>Conta de pagamento pré-paga.</summary>
    PrepaidPayment,
}

/// <summary>Titularidade da conta.</summary>
public enum AccountSubtype
{
    Individual = 1,
    JointSimple,
    JointSolidary,
}

/// <summary>
/// Conta do cliente. Serve tanto para a lista de contas quanto para a identificação por id.
/// BranchCode só pode faltar em conta de pagamento pré-paga.
/// </summary>
public sealed record Account
{
    /// <summary>Identificador estável e imutável da conta (até 100 caracteres: letras, dígitos e hífen).</summary>
    public string? AccountId { get; init; }

    public AccountType? Type { get; init; }

    public AccountSubtype? Subtype { get; init; }

    /// <summary>Código COMPE da instituição, 3 dígitos.</summary>
    public string? CompeCode { get; init; }

    /// <summary>Agência, 4 dígitos. Obrigatória, exceto em conta pré-paga.</summary>
    public string? BranchCode { get; init; }

    /// <summary>Número da conta, de 8 a 20 dígitos.</summary>
    public string? Number { get; init; }

    /// <summary>Dígito verificador, 1 caractere.</summary>
    public string? CheckDigit { get; init; }

    /// <summary>Moeda da conta (ISO-4217).</summary>
    public string? Currency { get; init; }
}

/// <summary>Saldos da conta. Os três valores e a data de atualização são obrigatórios.</summary>
public sealed record AccountBalances
{
    /// <summary>Saldo disponível. Pode ser negativo.</summary>
    public Money? Available { get; init; }

    /// <summary>Saldo bloqueado. Não pode ser negativo.</summary>
    public Money? Blocked { get; init; }

    /// <summary>Saldo disponível somado à aplicação automática. Pode ser negativo.</summary>
    public Money? AutomaticallyInvested { get; init; }

    /// <summary>Quando o saldo foi capturado no sistema do produto.</summary>
    public DateTimeOffset? UpdatedAt { get; init; }
}

/// <summary>
/// Limites da conta. Todos são opcionais na especificação: conta sem limite devolve
/// <see cref="None"/> e a API responde 200 com "data" vazio.
/// </summary>
public sealed record OverdraftLimits
{
    public static OverdraftLimits None { get; } = new();

    /// <summary>Limite contratado do cheque especial.</summary>
    public Money? Contracted { get; init; }

    /// <summary>Valor utilizado do cheque especial e do adiantamento a depositante.</summary>
    public Money? Used { get; init; }

    /// <summary>Valor contratado em caráter emergencial (excesso sobre o limite).</summary>
    public Money? Unarranged { get; init; }
}

public enum CreditDebit
{
    Credit = 1,
    Debit,
}

/// <summary>Situação da transação.</summary>
public enum TransactionStatus
{
    /// <summary>Efetivada: o transactionId já é imutável.</summary>
    Completed = 1,

    /// <summary>Lançamento futuro.</summary>
    Scheduled,

    /// <summary>Em processamento.</summary>
    Processing,
}

public enum TransactionType
{
    Ted = 1,
    Doc,
    Pix,
    SameInstitutionTransfer,
    Boleto,
    UtilityCollection,
    ServiceFeePackage,
    SingleServiceFee,
    Payroll,
    Deposit,
    Withdrawal,
    Card,
    OverdraftInterest,
    InvestmentIncome,
    SalaryPortability,
    InvestmentRedemption,
    CreditOperation,
    Other,
}

public enum PersonType
{
    Natural = 1,
    Legal,
}

/// <summary>Transação da conta. Os dados da contraparte são opcionais.</summary>
public sealed record Transaction
{
    public string? TransactionId { get; init; }

    public TransactionStatus? Status { get; init; }

    public CreditDebit? CreditDebit { get; init; }

    /// <summary>Descrição igual à dos canais digitais (até 200 caracteres).</summary>
    public string? Name { get; init; }

    public TransactionType? Type { get; init; }

    /// <summary>Valor sempre positivo; o sentido vem de <see cref="CreditDebit"/>.</summary>
    public Money? Amount { get; init; }

    public DateTimeOffset? DateTime { get; init; }

    /// <summary>CPF (11 dígitos) ou CNPJ (14 dígitos) da contraparte, sem máscara.</summary>
    public string? CounterpartyDocument { get; init; }

    public PersonType? CounterpartyPersonType { get; init; }

    public string? CounterpartyCompeCode { get; init; }

    public string? CounterpartyBranchCode { get; init; }

    public string? CounterpartyNumber { get; init; }

    public string? CounterpartyCheckDigit { get; init; }
}

/// <summary>
/// Filtro de transações já validado pela camada Contrato: datas em dias do calendário de Brasília,
/// inclusive nas duas pontas. PageSize já vem limitado ao limite operacional da rota.
/// </summary>
public sealed record TransactionsQuery(
    DateOnly FromBookingDate,
    DateOnly ToBookingDate,
    CreditDebit? CreditDebit,
    int Page,
    int PageSize);

/// <summary>
/// Uma página de transações e a indicação de que existe uma próxima.
/// A especificação não pede total em transações, então a fonte NÃO precisa contar os registros.
/// Dica: busque PageSize + 1 itens; se vierem todos, há próxima página (devolva só PageSize itens).
/// HasNextPage é obrigatório: se a fonte não souber, deixe null e a API responde erro em vez de
/// adivinhar. Página além do fim: Items vazio e HasNextPage false.
/// </summary>
public sealed record TransactionsPage(IReadOnlyList<Transaction>? Items, bool? HasNextPage);
