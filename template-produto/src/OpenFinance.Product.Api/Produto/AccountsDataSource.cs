using OpenFinance.Product.Api.Produto.Domain;

namespace OpenFinance.Product.Api.Produto;

/// <summary>
/// STUB. É aqui que o time de produto trabalha: troque cada TODO pela consulta ao sistema do
/// produto (banco, serviço interno, fila...). Injete no construtor o que precisar (repositório,
/// HttpClient, etc.) e registre as dependências em <see cref="ProdutoExtensions.AddProduto"/>.
///
/// Este arquivo não traz dado nenhum de propósito. Enquanto um método não for implementado,
/// a API responde 500 nesse endpoint (nunca um valor inventado).
/// Fora de Production, a Massa troca esta fonte pela fonte fake em memória.
///
/// Recurso que o seu produto NÃO oferta (ex.: não há cheque especial): não implemente o método;
/// desligue o recurso em configuração ("OpenFinance:Resources:overdraft-limits:Offered": false)
/// e a API responde 404 de negócio. Quem decide isso é o produto, não o gateway.
/// </summary>
public sealed class AccountsDataSource : IAccountsDataSource
{
    public Task<IReadOnlyList<Account>> GetAccountsAsync(string customerId, CancellationToken cancellationToken) =>
        // TODO: buscar todas as contas do cliente no sistema do produto.
        throw new NotImplementedException("TODO: GetAccountsAsync.");

    public Task<Account?> GetAccountAsync(string customerId, string accountId, CancellationToken cancellationToken) =>
        // TODO: buscar a conta; devolver null se ela não existir para este cliente.
        throw new NotImplementedException("TODO: GetAccountAsync.");

    public Task<AccountBalances?> GetBalancesAsync(string customerId, string accountId, CancellationToken cancellationToken) =>
        // TODO: buscar os saldos; devolver null se a conta não existir para este cliente.
        throw new NotImplementedException("TODO: GetBalancesAsync.");

    public Task<OverdraftLimits?> GetOverdraftLimitsAsync(string customerId, string accountId, CancellationToken cancellationToken) =>
        // TODO: buscar os limites; OverdraftLimits.None se a conta não tem limite; null se a conta não existe.
        throw new NotImplementedException("TODO: GetOverdraftLimitsAsync.");

    public Task<TransactionsPage?> GetTransactionsAsync(string customerId, string accountId, TransactionsQuery query, CancellationToken cancellationToken) =>
        // TODO: buscar a página query.Page (tamanho query.PageSize) do período e dizer se há próxima (busque PageSize + 1).
        throw new NotImplementedException("TODO: GetTransactionsAsync.");

    public Task<TransactionsPage?> GetCurrentTransactionsAsync(string customerId, string accountId, TransactionsQuery query, CancellationToken cancellationToken) =>
        // TODO: igual a GetTransactionsAsync, para os últimos 7 dias (a fonte pode ser outra, mais rápida).
        throw new NotImplementedException("TODO: GetCurrentTransactionsAsync.");
}
