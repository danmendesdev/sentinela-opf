using OpenFinance.Product.Api.Produto;
using OpenFinance.Product.Api.Produto.Domain;

namespace OpenFinance.Product.Tests.Support;

/// <summary>Fonte de dados programável, para simular o que o sistema do produto devolveria.</summary>
public sealed class StubAccountsDataSource : IAccountsDataSource
{
    public Func<string, IReadOnlyList<Account>?> Accounts { get; set; } = _ => [];

    public Func<string, string, Account?> Account { get; set; } = (_, _) => null;

    public Func<string, string, AccountBalances?> Balances { get; set; } = (_, _) => null;

    public Func<string, string, OverdraftLimits?> Limits { get; set; } = (_, _) => null;

    public Func<string, string, TransactionsQuery, TransactionsPage?> Transactions { get; set; } = (_, _, _) => null;

    public Func<string, string, TransactionsQuery, TransactionsPage?> CurrentTransactions { get; set; } = (_, _, _) => null;

    public TransactionsQuery? LastQuery { get; private set; }

    public Task<IReadOnlyList<Account>> GetAccountsAsync(string customerId, CancellationToken cancellationToken) =>
        Task.FromResult(Accounts(customerId)!);

    public Task<Account?> GetAccountAsync(string customerId, string accountId, CancellationToken cancellationToken) =>
        Task.FromResult(Account(customerId, accountId));

    public Task<AccountBalances?> GetBalancesAsync(string customerId, string accountId, CancellationToken cancellationToken) =>
        Task.FromResult(Balances(customerId, accountId));

    public Task<OverdraftLimits?> GetOverdraftLimitsAsync(string customerId, string accountId, CancellationToken cancellationToken) =>
        Task.FromResult(Limits(customerId, accountId));

    public Task<TransactionsPage?> GetTransactionsAsync(string customerId, string accountId, TransactionsQuery query, CancellationToken cancellationToken)
    {
        LastQuery = query;
        return Task.FromResult(Transactions(customerId, accountId, query));
    }

    public Task<TransactionsPage?> GetCurrentTransactionsAsync(string customerId, string accountId, TransactionsQuery query, CancellationToken cancellationToken)
    {
        LastQuery = query;
        return Task.FromResult(CurrentTransactions(customerId, accountId, query));
    }
}
