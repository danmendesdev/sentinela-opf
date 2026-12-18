using System.Collections.Concurrent;
using OpenFinance.Product.Api.Contrato.Formatting;
using OpenFinance.Product.Api.Produto;
using OpenFinance.Product.Api.Produto.Domain;

namespace OpenFinance.Product.Api.Massa;

/// <summary>Uma conta fictícia com tudo o que os endpoints da família devolvem.</summary>
public sealed record FakeAccount(
    Account Account,
    AccountBalances? Balances,
    OverdraftLimits? OverdraftLimits,
    IReadOnlyList<Transaction> Transactions);

/// <summary>
/// Fonte de dados em memória, montada pelos cenários da Massa. Substitui a fonte real do Produto
/// quando a Massa está ligada (nunca em Production). Cliente sem cenário montado = cliente sem contas.
/// </summary>
public sealed class FakeAccountsDataSource : IAccountsDataSource
{
    private readonly ConcurrentDictionary<string, IReadOnlyList<FakeAccount>> _customers = new(StringComparer.Ordinal);

    /// <summary>Troca os dados do cliente pelos do cenário.</summary>
    public void Load(string customerId, IReadOnlyList<FakeAccount> accounts) => _customers[customerId] = accounts;

    /// <summary>Apaga a massa de todos os clientes.</summary>
    public void Clear() => _customers.Clear();

    public Task<IReadOnlyList<Account>> GetAccountsAsync(string customerId, CancellationToken cancellationToken) =>
        Task.FromResult<IReadOnlyList<Account>>(Accounts(customerId).Select(account => account.Account).ToList());

    public Task<Account?> GetAccountAsync(string customerId, string accountId, CancellationToken cancellationToken) =>
        Task.FromResult(Find(customerId, accountId)?.Account);

    /// <summary>Conta montada sem saldos: devolve saldos vazios, e a API responde erro (não inventa saldo).</summary>
    public Task<AccountBalances?> GetBalancesAsync(string customerId, string accountId, CancellationToken cancellationToken)
    {
        var account = Find(customerId, accountId);
        return Task.FromResult(account is null ? null : account.Balances ?? new AccountBalances());
    }

    public Task<OverdraftLimits?> GetOverdraftLimitsAsync(string customerId, string accountId, CancellationToken cancellationToken)
    {
        var account = Find(customerId, accountId);
        return Task.FromResult(account is null ? null : account.OverdraftLimits ?? OverdraftLimits.None);
    }

    public Task<TransactionsPage?> GetTransactionsAsync(string customerId, string accountId, TransactionsQuery query, CancellationToken cancellationToken) =>
        Task.FromResult(Page(Find(customerId, accountId), query));

    public Task<TransactionsPage?> GetCurrentTransactionsAsync(string customerId, string accountId, TransactionsQuery query, CancellationToken cancellationToken) =>
        Task.FromResult(Page(Find(customerId, accountId), query));

    private IReadOnlyList<FakeAccount> Accounts(string customerId) =>
        _customers.TryGetValue(customerId, out var accounts) ? accounts : [];

    private FakeAccount? Find(string customerId, string accountId) =>
        Accounts(customerId).FirstOrDefault(account => string.Equals(account.Account.AccountId, accountId, StringComparison.Ordinal));

    /// <summary>
    /// Filtra pelo dia de Brasília e pelo crédito/débito, ordena da mais nova para a mais antiga
    /// (ordem estável: o motor compara a mesma transação entre consultas) e recorta a página.
    /// Como uma fonte real faria, busca um item a mais só para saber se há próxima página.
    /// </summary>
    private static TransactionsPage? Page(FakeAccount? account, TransactionsQuery query)
    {
        if (account is null)
        {
            return null;
        }

        var offset = ((long)query.Page - 1) * query.PageSize;
        var fetched = account.Transactions
            .Where(transaction => transaction.DateTime is { } date
                && BusinessCalendar.ToBusinessDate(date) >= query.FromBookingDate
                && BusinessCalendar.ToBusinessDate(date) <= query.ToBookingDate)
            .Where(transaction => query.CreditDebit is null || transaction.CreditDebit == query.CreditDebit)
            .OrderByDescending(transaction => transaction.DateTime)
            .ThenBy(transaction => transaction.TransactionId, StringComparer.Ordinal)
            .Skip((int)Math.Min(offset, int.MaxValue))
            .Take(query.PageSize + 1)
            .ToList();

        var hasNext = fetched.Count > query.PageSize;
        return new TransactionsPage(hasNext ? fetched.Take(query.PageSize).ToList() : fetched, hasNext);
    }
}
