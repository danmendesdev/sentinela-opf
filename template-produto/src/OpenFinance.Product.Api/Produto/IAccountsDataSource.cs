using OpenFinance.Product.Api.Produto.Domain;

namespace OpenFinance.Product.Api.Produto;

/// <summary>
/// O que o time de produto implementa: buscar os dados no sistema do produto.
///
/// Regras:
/// - customerId é o código do cliente que o gateway informou; nunca devolva dados de outro cliente.
///   O consentimento já foi tratado pela camada de segurança: aqui não há nada a conferir.
/// - Nos métodos de conta, retorno null = "esta conta não existe para este cliente" → 404 de negócio.
/// - Dado obrigatório que o sistema não tem: deixe null no modelo. O Mapping responde erro.
///   Nunca preencha com zero, vazio ou valor padrão: ausência nunca vira valor bom.
/// - Para erro de negócio próprio, lance OpenFinanceException (Contrato/Errors) com o status e o código.
/// - Sistema saturado: lance OpenFinanceErrors.SiteIsOverloaded() → 529.
/// </summary>
public interface IAccountsDataSource
{
    /// <summary>
    /// Todas as contas do cliente. O filtro por tipo e a paginação são feitos pela camada
    /// Contrato (um cliente tem poucas contas).
    /// </summary>
    Task<IReadOnlyList<Account>> GetAccountsAsync(string customerId, CancellationToken cancellationToken);

    Task<Account?> GetAccountAsync(string customerId, string accountId, CancellationToken cancellationToken);

    Task<AccountBalances?> GetBalancesAsync(string customerId, string accountId, CancellationToken cancellationToken);

    /// <summary>Conta sem limite contratado: devolva <see cref="OverdraftLimits.None"/> (não null).</summary>
    Task<OverdraftLimits?> GetOverdraftLimitsAsync(string customerId, string accountId, CancellationToken cancellationToken);

    /// <summary>
    /// Transações do período (até 12 meses), mais recentes primeiro. Pagine NA CONSULTA, com
    /// query.Page e query.PageSize, e diga se existe próxima página. Não é preciso contar o total:
    /// busque PageSize + 1 itens e devolva só PageSize.
    /// </summary>
    Task<TransactionsPage?> GetTransactionsAsync(string customerId, string accountId, TransactionsQuery query, CancellationToken cancellationToken);

    /// <summary>Transações recentes (últimos 7 dias). Mesmas regras de <see cref="GetTransactionsAsync"/>.</summary>
    Task<TransactionsPage?> GetCurrentTransactionsAsync(string customerId, string accountId, TransactionsQuery query, CancellationToken cancellationToken);
}
