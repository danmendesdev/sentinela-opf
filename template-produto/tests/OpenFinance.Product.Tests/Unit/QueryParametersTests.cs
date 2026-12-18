using OpenFinance.Product.Api.Contrato.Accounts;
using OpenFinance.Product.Api.Contrato.Errors;
using OpenFinance.Product.Api.Contrato.Pagination;
using OpenFinance.Product.Api.Produto.Domain;

namespace OpenFinance.Product.Tests.Unit;

public sealed class QueryParametersTests
{
    private static readonly DateOnly Today = new(2026, 3, 15);
    private static readonly PageRequest Page = new(2, 100);

    private static TransactionsQuery Parse(string? from, string? to, string? indicator = null, TransactionsWindow? window = null) =>
        AccountsQueryParameters.ParseTransactions(from, to, indicator, Page, window ?? TransactionsWindow.History, Today);

    private static void AssertError(int status, string code, string detail, Action action)
    {
        var error = Assert.Throws<OpenFinanceException>(action);
        Assert.Equal(status, error.StatusCode);
        Assert.Equal(code, error.Code);
        Assert.Equal(detail, error.Detail);
    }

    [Fact]
    public void Sem_datas_o_periodo_e_hoje()
    {
        Assert.Equal(new TransactionsQuery(Today, Today, null, 2, 100), Parse(null, null));
    }

    [Fact]
    public void Datas_e_indicador_viram_o_filtro()
    {
        Assert.Equal(new TransactionsQuery(new DateOnly(2026, 1, 1), new DateOnly(2026, 2, 1), CreditDebit.Credit, 2, 100),
            Parse("2026-01-01", "2026-02-01", "CREDITO"));
        Assert.Equal(CreditDebit.Debit, Parse(null, null, "DEBITO").CreditDebit);
    }

    [Fact]
    public void Uma_data_sem_a_outra_e_400()
    {
        AssertError(400, "PARAMETRO_NAO_INFORMADO", "O parâmetro 'toBookingDate' é obrigatório quando 'fromBookingDate' é informado.",
            () => Parse("2026-03-01", null));
        AssertError(400, "PARAMETRO_NAO_INFORMADO", "O parâmetro 'fromBookingDate' é obrigatório quando 'toBookingDate' é informado.",
            () => Parse(null, "2026-03-01"));
    }

    [Fact]
    public void Data_mal_formatada_ou_indicador_fora_do_enum_e_400()
    {
        AssertError(400, "PARAMETRO_INVALIDO", "O parâmetro 'fromBookingDate' deve estar no formato yyyy-MM-dd.", () => Parse("01/03/2026", "2026-03-01"));
        AssertError(400, "PARAMETRO_INVALIDO", "O parâmetro 'toBookingDate' deve estar no formato yyyy-MM-dd.", () => Parse("2026-03-01", "amanhã"));
        AssertError(400, "PARAMETRO_INVALIDO", "O parâmetro 'creditDebitIndicator' deve ser um destes valores: CREDITO, DEBITO.", () => Parse(null, null, "credito"));
    }

    [Fact]
    public void Periodo_invertido_e_422()
    {
        AssertError(422, "PARAMETRO_INVALIDO", "O parâmetro 'fromBookingDate' não pode ser posterior a 'toBookingDate'.",
            () => Parse("2026-03-02", "2026-03-01"));
        Assert.Equal(new DateOnly(2026, 3, 1), Parse("2026-03-01", "2026-03-01").FromBookingDate);
    }

    [Fact]
    public void Transactions_aceita_12_meses_para_tras_e_para_a_frente()
    {
        Assert.Equal(new DateOnly(2025, 3, 15), Parse("2025-03-15", "2027-03-15").FromBookingDate);
        AssertError(422, "PARAMETRO_INVALIDO", "Em transactions, o período deve estar entre 2025-03-15 e 2027-03-15.",
            () => Parse("2025-03-14", "2026-03-15"));
        AssertError(422, "PARAMETRO_INVALIDO", "Em transactions, o período deve estar entre 2025-03-15 e 2027-03-15.",
            () => Parse("2026-03-15", "2027-03-16"));
    }

    [Fact]
    public void Transactions_current_aceita_7_dias_para_tras_inclusive()
    {
        var window = TransactionsWindow.Current;
        Assert.Equal(new DateOnly(2026, 3, 9), Parse("2026-03-09", "2026-03-15", window: window).FromBookingDate);
        Assert.Equal(new DateOnly(2027, 3, 15), Parse("2026-03-15", "2027-03-15", window: window).ToBookingDate);

        // O cenário do motor: D-30 a D-20 em transactions-current tem que dar 422.
        AssertError(422, "PARAMETRO_INVALIDO", "Em transactions-current, o período deve estar entre 2026-03-09 e 2027-03-15.",
            () => Parse("2026-02-13", "2026-02-23", window: window));
        AssertError(422, "PARAMETRO_INVALIDO", "Em transactions-current, o período deve estar entre 2026-03-09 e 2027-03-15.",
            () => Parse("2026-03-08", "2026-03-15", window: window));
    }

    [Fact]
    public void Filtro_de_enum_opcional()
    {
        Assert.Null(AccountsQueryParameters.ParseEnum(null, "accountType", AccountsSpecEnums.AccountTypes));
        Assert.Equal("CONTA_POUPANCA", AccountsQueryParameters.ParseEnum("CONTA_POUPANCA", "accountType", AccountsSpecEnums.AccountTypes));
        AssertError(400, "PARAMETRO_INVALIDO",
            "O parâmetro 'accountType' deve ser um destes valores: CONTA_DEPOSITO_A_VISTA, CONTA_POUPANCA, CONTA_PAGAMENTO_PRE_PAGA.",
            () => AccountsQueryParameters.ParseEnum("OUTRA", "accountType", AccountsSpecEnums.AccountTypes));
    }

    [Fact]
    public void AccountId_fora_do_padrao_e_400()
    {
        Assert.Equal("conta-1", AccountsQueryParameters.EnsureAccountId("conta-1"));
        AssertError(400, "PARAMETRO_INVALIDO", "O accountId está fora do padrão da especificação.", () => AccountsQueryParameters.EnsureAccountId("conta_1"));
    }

    [Fact]
    public void Identidade_da_familia_e_nomes_de_recurso()
    {
        Assert.Equal("accounts", AccountsFamily.Name);
        Assert.Equal("/open-banking/accounts/v2", AccountsFamily.RoutePrefix);
        Assert.Equal("transactions", AccountsRoutes.Transactions);
        Assert.Equal("transactions-current", AccountsRoutes.TransactionsCurrent);
        Assert.Equal("overdraft-limits", AccountsRoutes.OverdraftLimits);
        Assert.Equal("transactions", TransactionsWindow.History.Name);
        Assert.Equal("transactions-current", TransactionsWindow.Current.Name);
    }
}
