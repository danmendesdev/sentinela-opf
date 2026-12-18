using Microsoft.Extensions.DependencyInjection;
using OpenFinance.Product.Api.Contrato.Formatting;
using OpenFinance.Product.Api.Contrato.Pagination;
using OpenFinance.Product.Api.Massa;
using OpenFinance.Product.Api.Produto.Domain;
using OpenFinance.Product.Api.Produto.Mapping;
using OpenFinance.Product.Tests.Support;

namespace OpenFinance.Product.Tests.Unit;

/// <summary>A massa de cada cenário atende o que o motor pede, com datas relativas ao dia da rodada.</summary>
public sealed class MassaDataTests
{
    private static readonly DateTimeOffset Now = new(2026, 3, 15, 14, 0, 0, TimeSpan.Zero);
    private static readonly DateOnly Today = new(2026, 3, 15);

    private static int DaysAgo(Transaction transaction) => Today.DayNumber - BusinessCalendar.ToBusinessDate(transaction.DateTime!.Value).DayNumber;

    public static TheoryData<string> ImplementedScenarios()
    {
        var data = new TheoryData<string>();
        foreach (var module in new ScenarioRegistry([new AccountsScenarios()]).Implemented)
        {
            data.Add(module);
        }

        return data;
    }

    [Theory]
    [MemberData(nameof(ImplementedScenarios))]
    public async Task Toda_massa_registrada_passa_pelo_mapeamento_sem_erro(string module)
    {
        var fake = new FakeAccountsDataSource();
        var services = new ServiceCollection().AddSingleton(fake).AddOptions().Configure<PaginationOptions>(_ => { }).BuildServiceProvider();
        var registry = new ScenarioRegistry([new AccountsScenarios()]);

        var result = await registry.Find(module)!(new ScenarioContext("cliente-1", Now, services), CancellationToken.None);

        var accounts = await fake.GetAccountsAsync("cliente-1", CancellationToken.None);
        Assert.NotEmpty(accounts);
        Assert.Equal(accounts.Select(account => account.AccountId), result.ResourceIds);
        Assert.Equal(AccountsMassa.FirstAccountId, result.ResourceIds[0]);

        foreach (var account in accounts)
        {
            AccountsMapper.ToAccountData(account, Samples.Brand);
            AccountsMapper.ToIdentification(account);
            AccountsMapper.ToBalances((await fake.GetBalancesAsync("cliente-1", account.AccountId!, CancellationToken.None))!);
            AccountsMapper.ToOverdraftLimits((await fake.GetOverdraftLimitsAsync("cliente-1", account.AccountId!, CancellationToken.None))!);
            var query = new TransactionsQuery(Today.AddDays(-365), Today.AddDays(365), null, 1, 1000);
            var page = (await fake.GetTransactionsAsync("cliente-1", account.AccountId!, query, CancellationToken.None))!;
            Assert.All(page.Items!, transaction => AccountsMapper.ToTransaction(transaction));
            Assert.Equal(page.Items!.Select(item => item.TransactionId).Distinct().Count(), page.Items!.Count);
        }
    }

    [Fact]
    public void Core_tem_a_primeira_conta_completa_e_uma_pre_paga_sem_agencia()
    {
        var accounts = AccountsMassa.Core(Now);

        Assert.Equal(2, accounts.Count);
        Assert.Equal(AccountType.Checking, accounts[0].Account.Type);
        Assert.NotNull(accounts[0].Balances);
        Assert.NotNull(accounts[0].OverdraftLimits!.Contracted);
        Assert.Equal(6, accounts[0].Transactions.Count);
        Assert.All(accounts[0].Transactions, transaction => Assert.InRange(DaysAgo(transaction), 0, 359));
        Assert.Equal(AccountType.PrepaidPayment, accounts[1].Account.Type);
        Assert.Null(accounts[1].Account.BranchCode);
        Assert.Equal(AccountsMassa.SecondAccountId, accounts[1].Account.AccountId);
        Assert.Equal(Now, accounts[1].Balances!.UpdatedAt);
        Assert.Equal(250.00m, accounts[1].Balances!.Available!.Amount);
    }

    [Fact]
    public void Transacoes_recentes_tem_hoje_dias_anteriores_e_lancamentos_futuros()
    {
        var transactions = AccountsMassa.CurrentTransactions(Now).Single().Transactions;

        Assert.Equal([0, 0, 1, 3, 6, -60, -100], transactions.Select(DaysAgo));
        Assert.All(transactions, transaction => Assert.Equal(
            DaysAgo(transaction) < 0 ? TransactionStatus.Scheduled : TransactionStatus.Completed, transaction.Status));
        // Duas no mesmo dia não podem ter o mesmo horário (a ordenação precisa ser estável).
        Assert.Equal(transactions[0].DateTime!.Value.AddMinutes(-1), transactions[1].DateTime!.Value);
        Assert.Equal(new DateTimeOffset(2026, 3, 15, 12, 0, 0, TimeSpan.FromHours(-3)), transactions[0].DateTime);
    }

    [Fact]
    public void Bookingdate_tem_transacao_nos_dois_semestres()
    {
        var days = AccountsMassa.BookingDate(Now).Single().Transactions.Select(DaysAgo).ToList();

        Assert.Contains(days, day => day is >= 0 and <= 180);
        Assert.Contains(days, day => day is > 180 and <= 360);
        Assert.Equal([10, 90, 200, 300], days);
    }

    [Theory]
    [InlineData(1000, 1001)]
    [InlineData(50, 51)]
    public void Max_page_size_tem_o_limite_do_produto_mais_um_em_360_dias(int limit, int expected)
    {
        var transactions = AccountsMassa.MaxPageSize(Now, limit).Single().Transactions;

        Assert.Equal(expected, transactions.Count);
        Assert.All(transactions, transaction => Assert.InRange(DaysAgo(transaction), 0, 359));
        Assert.Equal(expected, transactions.Select(transaction => transaction.DateTime).Distinct().Count());
        Assert.Equal("massa-tx-00001", transactions[0].TransactionId);
    }

    [Fact]
    public void Limites_operacionais_tem_30_transacoes_nos_ultimos_6_dias()
    {
        var transactions = AccountsMassa.OperationalLimits(Now).Single().Transactions;

        Assert.Equal(30, transactions.Count);
        Assert.All(transactions, transaction => Assert.InRange(DaysAgo(transaction), 0, 5));
    }

    [Fact]
    public void Transacoes_alternam_credito_e_debito_com_valor_positivo()
    {
        var transactions = AccountsMassa.Basic(Now).Single().Transactions;

        Assert.Equal(5, transactions.Count);
        Assert.Equal(CreditDebit.Credit, transactions[0].CreditDebit);
        Assert.Equal(TransactionType.Pix, transactions[0].Type);
        Assert.Equal("Transferência recebida", transactions[0].Name);
        Assert.Equal(CreditDebit.Debit, transactions[1].CreditDebit);
        Assert.Equal(TransactionType.Boleto, transactions[1].Type);
        Assert.Equal("Pagamento realizado", transactions[1].Name);
        Assert.Equal(CreditDebit.Credit, transactions[3].CreditDebit);
        Assert.Equal(new Money(10.00m, "BRL"), transactions[0].Amount);
        Assert.Equal(new Money(14.00m, "BRL"), transactions[4].Amount);
        Assert.Equal(new Money(10.00m, "BRL"), AccountsMassa.MaxPageSize(Now, 50).Single().Transactions[50].Amount);
    }

    [Fact]
    public async Task Fonte_fake_filtra_ordena_e_pagina_com_total()
    {
        var fake = new FakeAccountsDataSource();
        fake.Load("cliente-1", AccountsMassa.CurrentTransactions(Now));
        var id = AccountsMassa.FirstAccountId;

        var week = (await fake.GetCurrentTransactionsAsync("cliente-1", id, new TransactionsQuery(Today.AddDays(-6), Today, null, 1, 2), default))!;
        Assert.True(week.HasNextPage);
        Assert.Equal(["massa-tx-00001", "massa-tx-00002"], week.Items!.Select(item => item.TransactionId));

        var last = (await fake.GetTransactionsAsync("cliente-1", id, new TransactionsQuery(Today.AddDays(-6), Today, null, 3, 2), default))!;
        Assert.Equal(["massa-tx-00005"], last.Items!.Select(item => item.TransactionId));
        Assert.False(last.HasNextPage);

        var exact = (await fake.GetTransactionsAsync("cliente-1", id, new TransactionsQuery(Today.AddDays(-6), Today, null, 1, 5), default))!;
        Assert.Equal(5, exact.Items!.Count);
        Assert.False(exact.HasNextPage); // página cheia, sem item a mais: não há próxima

        var almost = (await fake.GetTransactionsAsync("cliente-1", id, new TransactionsQuery(Today.AddDays(-6), Today, null, 1, 4), default))!;
        Assert.Equal(4, almost.Items!.Count);
        Assert.True(almost.HasNextPage);

        var beyond = (await fake.GetTransactionsAsync("cliente-1", id, new TransactionsQuery(Today.AddDays(-6), Today, null, 4, 2), default))!;
        Assert.Empty(beyond.Items!);
        Assert.False(beyond.HasNextPage);

        var huge = (await fake.GetTransactionsAsync("cliente-1", id, new TransactionsQuery(Today.AddDays(-6), Today, null, int.MaxValue, 1000), default))!;
        Assert.Empty(huge.Items!);
        Assert.False(huge.HasNextPage);

        var bounds = (await fake.GetTransactionsAsync("cliente-1", id, new TransactionsQuery(Today.AddDays(-3), Today.AddDays(-1), null, 1, 10), default))!;
        Assert.Equal(["massa-tx-00003", "massa-tx-00004"], bounds.Items!.Select(item => item.TransactionId));

        var credits = (await fake.GetTransactionsAsync("cliente-1", id, new TransactionsQuery(Today.AddDays(-6), Today, CreditDebit.Credit, 1, 10), default))!;
        Assert.Equal(["massa-tx-00001", "massa-tx-00004"], credits.Items!.Select(item => item.TransactionId));

        var future = (await fake.GetTransactionsAsync("cliente-1", id, new TransactionsQuery(Today.AddDays(50), Today.AddDays(150), null, 1, 10), default))!;
        Assert.Equal(["massa-tx-00007", "massa-tx-00006"], future.Items!.Select(item => item.TransactionId));
    }

    [Fact]
    public async Task Fonte_fake_isola_clientes_e_conta_desconhecida_e_nula()
    {
        var fake = new FakeAccountsDataSource();
        fake.Load("cliente-1", AccountsMassa.Basic(Now));
        var query = new TransactionsQuery(Today, Today, null, 1, 10);

        Assert.Empty(await fake.GetAccountsAsync("cliente-2", default));
        Assert.Null(await fake.GetAccountAsync("cliente-2", AccountsMassa.FirstAccountId, default));
        Assert.Null(await fake.GetAccountAsync("cliente-1", "MASSA-CONTA-001", default));
        Assert.Null(await fake.GetBalancesAsync("cliente-1", "outra", default));
        Assert.Null(await fake.GetOverdraftLimitsAsync("cliente-1", "outra", default));
        Assert.Null(await fake.GetTransactionsAsync("cliente-1", "outra", query, default));
        Assert.Null(await fake.GetCurrentTransactionsAsync("cliente-1", "outra", query, default));
        Assert.Equal(AccountsMassa.FirstAccountId, (await fake.GetAccountAsync("cliente-1", AccountsMassa.FirstAccountId, default))!.AccountId);

        fake.Clear();
        Assert.Empty(await fake.GetAccountsAsync("cliente-1", default));
    }

    [Fact]
    public async Task Conta_montada_sem_saldo_devolve_saldo_vazio_e_sem_limite_devolve_nenhum()
    {
        var fake = new FakeAccountsDataSource();
        fake.Load("cliente-1", [new FakeAccount(Samples.Account(), null, null, [Samples.Transaction() with { DateTime = null }])]);

        var balances = await fake.GetBalancesAsync("cliente-1", "conta-1", default);
        Assert.NotNull(balances);
        Assert.Null(balances.Available);
        Assert.Same(OverdraftLimits.None, await fake.GetOverdraftLimitsAsync("cliente-1", "conta-1", default));

        // Transação sem data não entra em nenhum período (não é "adivinhada" como de hoje).
        var page = await fake.GetTransactionsAsync("cliente-1", "conta-1", new TransactionsQuery(DateOnly.MinValue, DateOnly.MaxValue, null, 1, 10), default);
        Assert.Empty(page!.Items!);
        Assert.False(page.HasNextPage);
    }
}
