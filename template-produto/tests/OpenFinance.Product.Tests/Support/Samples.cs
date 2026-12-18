using OpenFinance.Product.Api.Contrato.Gateway;
using OpenFinance.Product.Api.Produto.Domain;

namespace OpenFinance.Product.Tests.Support;

/// <summary>Objetos de domínio válidos, para os testes alterarem um campo de cada vez.</summary>
public static class Samples
{
    public static Brand Brand { get; } = new() { Name = "Dream Bank", CompanyCnpj = "11222333000181" };

    public static Account Account(string id = "conta-1") => new()
    {
        AccountId = id,
        Type = AccountType.Checking,
        Subtype = AccountSubtype.Individual,
        CompeCode = "999",
        BranchCode = "0001",
        Number = "0001234567",
        CheckDigit = "8",
        Currency = "BRL",
    };

    public static AccountBalances Balances() => new()
    {
        Available = new Money(100.5m, "BRL"),
        Blocked = new Money(0m, "BRL"),
        AutomaticallyInvested = new Money(-20m, "BRL"),
        UpdatedAt = new DateTimeOffset(2026, 1, 15, 9, 30, 0, TimeSpan.FromHours(-3)),
    };

    public static Transaction Transaction(string id = "tx-1") => new()
    {
        TransactionId = id,
        Status = TransactionStatus.Completed,
        CreditDebit = CreditDebit.Debit,
        Name = "Pagamento",
        Type = TransactionType.Pix,
        Amount = new Money(150m, "BRL"),
        DateTime = new DateTimeOffset(2026, 1, 15, 11, 3, 27, 120, TimeSpan.FromHours(-3)),
    };
}
