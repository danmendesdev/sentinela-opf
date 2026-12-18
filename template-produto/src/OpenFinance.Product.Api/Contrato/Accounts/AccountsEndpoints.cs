using Microsoft.AspNetCore.Mvc;
using Microsoft.Extensions.Options;
using OpenFinance.Product.Api.Contrato.Errors;
using OpenFinance.Product.Api.Contrato.Formatting;
using OpenFinance.Product.Api.Contrato.Gateway;
using OpenFinance.Product.Api.Contrato.Pagination;
using OpenFinance.Product.Api.Produto;
using OpenFinance.Product.Api.Produto.Domain;
using OpenFinance.Product.Api.Produto.Mapping;

namespace OpenFinance.Product.Api.Contrato.Accounts;

/// <summary>
/// Os seis endpoints de contracts/accounts.yaml, no papel que o contrato com o gateway dá ao produto.
/// Cada handler segue o mesmo roteiro: lê os cabeçalhos internos do gateway (cliente e marca)
/// → valida os filtros do endpoint → pede os dados ao <see cref="IAccountsDataSource"/>
/// → converte com o <see cref="AccountsMapper"/> → devolve SÓ o conteúdo de "data".
/// Envelope, links, meta, x-v e validação de page/page-size são do gateway. Consentimento é da
/// camada de segurança: o produto não o recebe nem o confere.
/// Recurso não ofertado (configuração "OpenFinance:Resources") responde 404 de negócio.
///
/// PARA OUTRA FAMÍLIA: copie esta pasta (Contrato/Accounts) com o nome da família, troque os DTOs
/// pelos do YAML dela e mantenha o roteiro. O que é comum (erros, paginação, cabeçalhos) não muda.
/// </summary>
public static class AccountsEndpoints
{
    public static IServiceCollection AddOpenFinanceAccounts(this IServiceCollection services, IConfiguration configuration) =>
        services.AddOpenFinanceContrato(configuration);

    public static RouteGroupBuilder MapOpenFinanceAccounts(this IEndpointRouteBuilder endpoints)
    {
        var group = endpoints.MapOpenFinanceFamily(AccountsFamily.RoutePrefix, AccountsFamily.Name);

        group.MapGet("/accounts", GetAccounts).WithName("accountsGetAccounts").OfferedAs(AccountsRoutes.Accounts);
        group.MapGet("/accounts/{accountId}", GetAccount).WithName("accountsGetAccountsAccountId").OfferedAs(AccountsRoutes.Account);
        group.MapGet("/accounts/{accountId}/balances", GetBalances).WithName("accountsGetAccountsAccountIdBalances").OfferedAs(AccountsRoutes.Balances);
        group.MapGet("/accounts/{accountId}/transactions", GetTransactions).WithName("accountsGetAccountsAccountIdTransactions").OfferedAs(AccountsRoutes.Transactions);
        group.MapGet("/accounts/{accountId}/transactions-current", GetCurrentTransactions).WithName("accountsGetAccountsAccountIdTransactionsCurrent").OfferedAs(AccountsRoutes.TransactionsCurrent);
        group.MapGet("/accounts/{accountId}/overdraft-limits", GetOverdraftLimits).WithName("accountsGetAccountsAccountIdOverdraftLimits").OfferedAs(AccountsRoutes.OverdraftLimits);

        return group;
    }

    internal static async Task<IResult> GetAccounts(
        HttpContext http,
        IAccountsDataSource source,
        IOptions<PaginationOptions> pagination,
        IOptions<BrandsOptions> brands,
        [FromQuery(Name = "page")] string? page,
        [FromQuery(Name = "page-size")] string? pageSize,
        [FromQuery(Name = "accountType")] string? accountType,
        CancellationToken cancellationToken)
    {
        var gateway = http.GetGatewayContext();
        var pageRequest = PageRequest.Parse(page, pageSize).WithLimit(pagination.Value.LimitFor(AccountsRoutes.Accounts));
        var typeFilter = AccountsQueryParameters.ParseEnum(accountType, "accountType", AccountsSpecEnums.AccountTypes);
        var brand = brands.Value.Resolve(gateway.Brand);

        var accounts = await source.GetAccountsAsync(gateway.CustomerId, cancellationToken)
            ?? throw ProductDataException.Missing("data");

        // Convertemos antes de filtrar por tipo: conta com dado inválido é erro, mesmo que o
        // filtro a deixasse de fora.
        var items = accounts
            .Select(account => AccountsMapper.ToAccountData(account, brand))
            .Where(account => typeFilter is null || account.Type == typeFilter)
            .ToList();

        PaginationHeaders.Write(http.Response, pageRequest.PageSize, items.Count);
        return Data(PageMath.Slice(items, pageRequest));
    }

    internal static async Task<IResult> GetAccount(
        HttpContext http,
        IAccountsDataSource source,
        string accountId,
        CancellationToken cancellationToken)
    {
        var gateway = EnsureAccount(http, accountId);

        var account = await source.GetAccountAsync(gateway.CustomerId, accountId, cancellationToken)
            ?? throw GatewayContext.AccountNotFound();

        return Data(AccountsMapper.ToIdentification(account));
    }

    internal static async Task<IResult> GetBalances(
        HttpContext http,
        IAccountsDataSource source,
        string accountId,
        CancellationToken cancellationToken)
    {
        var gateway = EnsureAccount(http, accountId);

        var balances = await source.GetBalancesAsync(gateway.CustomerId, accountId, cancellationToken)
            ?? throw GatewayContext.AccountNotFound();

        return Data(AccountsMapper.ToBalances(balances));
    }

    internal static async Task<IResult> GetOverdraftLimits(
        HttpContext http,
        IAccountsDataSource source,
        string accountId,
        CancellationToken cancellationToken)
    {
        var gateway = EnsureAccount(http, accountId);

        var limits = await source.GetOverdraftLimitsAsync(gateway.CustomerId, accountId, cancellationToken)
            ?? throw GatewayContext.AccountNotFound();

        return Data(AccountsMapper.ToOverdraftLimits(limits));
    }

    internal static Task<IResult> GetTransactions(
        HttpContext http,
        IAccountsDataSource source,
        IOptions<PaginationOptions> pagination,
        TimeProvider time,
        string accountId,
        [FromQuery(Name = "page")] string? page,
        [FromQuery(Name = "page-size")] string? pageSize,
        [FromQuery(Name = "fromBookingDate")] string? fromBookingDate,
        [FromQuery(Name = "toBookingDate")] string? toBookingDate,
        [FromQuery(Name = "creditDebitIndicator")] string? creditDebitIndicator,
        CancellationToken cancellationToken) =>
        ListTransactions(http, time, accountId, page, pageSize, fromBookingDate, toBookingDate, creditDebitIndicator,
            pagination.Value.LimitFor(AccountsRoutes.Transactions), TransactionsWindow.History, source.GetTransactionsAsync, cancellationToken);

    internal static Task<IResult> GetCurrentTransactions(
        HttpContext http,
        IAccountsDataSource source,
        IOptions<PaginationOptions> pagination,
        TimeProvider time,
        string accountId,
        [FromQuery(Name = "page")] string? page,
        [FromQuery(Name = "page-size")] string? pageSize,
        [FromQuery(Name = "fromBookingDate")] string? fromBookingDate,
        [FromQuery(Name = "toBookingDate")] string? toBookingDate,
        [FromQuery(Name = "creditDebitIndicator")] string? creditDebitIndicator,
        CancellationToken cancellationToken) =>
        ListTransactions(http, time, accountId, page, pageSize, fromBookingDate, toBookingDate, creditDebitIndicator,
            pagination.Value.LimitFor(AccountsRoutes.TransactionsCurrent), TransactionsWindow.Current, source.GetCurrentTransactionsAsync, cancellationToken);

    private delegate Task<TransactionsPage?> TransactionsFetcher(
        string customerId, string accountId, TransactionsQuery query, CancellationToken cancellationToken);

    private static async Task<IResult> ListTransactions(
        HttpContext http,
        TimeProvider time,
        string accountId,
        string? page,
        string? pageSize,
        string? fromBookingDate,
        string? toBookingDate,
        string? creditDebitIndicator,
        int operationalLimit,
        TransactionsWindow window,
        TransactionsFetcher fetch,
        CancellationToken cancellationToken)
    {
        var gateway = EnsureAccount(http, accountId);
        var pageRequest = PageRequest.Parse(page, pageSize).WithLimit(operationalLimit);
        var query = AccountsQueryParameters.ParseTransactions(fromBookingDate, toBookingDate, creditDebitIndicator,
            pageRequest, window, BusinessCalendar.Today(time));

        var result = await fetch(gateway.CustomerId, accountId, query, cancellationToken)
            ?? throw GatewayContext.AccountNotFound();

        var items = result.Items ?? throw ProductDataException.Missing("data");
        if (items.Count > pageRequest.PageSize)
        {
            throw ProductDataException.Invalid("data", "a fonte devolveu mais transações que o page-size pedido");
        }

        // Transações não têm total no YAML: o produto só diz se há próxima página.
        // Ausência nunca vira valor bom: sem essa resposta, o gateway não monta o link "next".
        var hasNext = result.HasNextPage ?? throw ProductDataException.Missing(PaginationHeaders.HasNext);

        var data = items.Select(AccountsMapper.ToTransaction).ToList();
        PaginationHeaders.WriteWithoutTotals(http.Response, pageRequest.PageSize, hasNext);
        return Data(data);
    }

    /// <summary>Formato do accountId (400) e o contexto do gateway. Conta que o produto não conhece vira 404 no handler.</summary>
    private static GatewayContext EnsureAccount(HttpContext http, string accountId)
    {
        AccountsQueryParameters.EnsureAccountId(accountId);
        return http.GetGatewayContext();
    }

    /// <summary>200 com exatamente o valor de "data" (objeto ou lista), sem envelope.</summary>
    private static IResult Data<T>(T data) => TypedResults.Json(data, OpenFinanceJson.Options);
}
