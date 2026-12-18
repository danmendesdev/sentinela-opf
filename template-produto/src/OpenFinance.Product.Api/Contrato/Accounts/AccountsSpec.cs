namespace OpenFinance.Product.Api.Contrato.Accounts;

/// <summary>Identidade da família Contas: prefixo das rotas (o mesmo caminho do Open) e nomes das rotas.</summary>
public static class AccountsFamily
{
    public const string Name = "accounts";

    /// <summary>O gateway chama o produto no mesmo caminho do recurso do Open.</summary>
    public const string RoutePrefix = "/open-banking/accounts/v2";
}

/// <summary>
/// Nomes dos recursos da família. São as chaves de "OpenFinance:Resources" (recurso ofertado ou
/// não) e, nos recursos paginados, de "OpenFinance:Pagination:OperationalLimits".
/// </summary>
public static class AccountsRoutes
{
    public const string Accounts = "accounts";
    public const string Account = "account";
    public const string Balances = "balances";
    public const string Transactions = "transactions";
    public const string TransactionsCurrent = "transactions-current";
    public const string OverdraftLimits = "overdraft-limits";
}

/// <summary>Valores dos enums da especificação, exatamente como aparecem no YAML.</summary>
public static class AccountsSpecEnums
{
    public const string AccountTypeChecking = "CONTA_DEPOSITO_A_VISTA";
    public const string AccountTypeSavings = "CONTA_POUPANCA";
    public const string AccountTypePrepaid = "CONTA_PAGAMENTO_PRE_PAGA";

    public const string Credit = "CREDITO";
    public const string Debit = "DEBITO";

    /// <summary>EnumAccountType.</summary>
    public static IReadOnlySet<string> AccountTypes { get; } =
        new HashSet<string>(StringComparer.Ordinal) { AccountTypeChecking, AccountTypeSavings, AccountTypePrepaid };

    /// <summary>EnumCreditDebitIndicator.</summary>
    public static IReadOnlySet<string> CreditDebitIndicators { get; } =
        new HashSet<string>(StringComparer.Ordinal) { Credit, Debit };
}
