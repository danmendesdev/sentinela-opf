using Microsoft.Extensions.Options;
using OpenFinance.Product.Api.Contrato.Accounts;
using OpenFinance.Product.Api.Contrato.Formatting;
using OpenFinance.Product.Api.Contrato.Pagination;
using OpenFinance.Product.Api.Produto.Domain;

namespace OpenFinance.Product.Api.Massa;

/// <summary>
/// Cenários da família Contas: para cada nome do arquivo Massa/Catalogs/accounts.json, como montar
/// a massa. AQUI O EXEMPLO MONTA NA FONTE FAKE EM MEMÓRIA. O time troca o corpo de cada cenário
/// pela criação da massa no ambiente de teste do produto (ou mantém a fonte fake, se for o caso).
///
/// Achados do motor que valem para todos:
/// - o motor usa sempre a PRIMEIRA conta de GET /accounts;
/// - as datas são relativas ao dia da rodada (nunca use data fixa).
///
/// Único lugar do template com dados fictícios (instituição fictícia "Dream Bank").
/// </summary>
public sealed class AccountsScenarios : IScenarioFamily
{
    public const string ReservedBalancesReason =
        "Saldos reservados (hasReservedBalance e a rota reserved-balances) só existem a partir do YAML 2.5. O template está no 2.4.2.";

    public string Family => AccountsFamily.Name;

    public void Register(ScenarioRegistry registry)
    {
        // Estrutura de todos os recursos: primeira conta completa.
        foreach (var module in new[]
        {
            "accounts_api_core_test-module_v2-5-1",
            "accounts_api_core_test-module_v2-4",
            "accounts_api_core_consents_v3_test-module_v2-5-1",
            "fvp-accounts_api_core_consents_all_permissions_v3-3_test-module_v2-5-1",
        })
        {
            registry.Implement(module, (context, _) => Load(context, AccountsMassa.Core(context.Now)));
        }

        // Só precisam de um cliente com conta.
        foreach (var module in new[]
        {
            "accounts_api_page-size_test-module_v2-5-1",
            "accounts_api_page-size_test-module_v2-4",
            "accounts_api_negative_test-module_v2-4",
            "accounts_api_resources_test-module_v2-4",
            "accounts_api_reserved_balances_not_found_v2-5-1", // a rota não existe nesta API: o fallback responde 404
        })
        {
            registry.Implement(module, (context, _) => Load(context, AccountsMassa.Basic(context.Now)));
        }

        // Pelo menos 1 transação nos últimos 7 dias (hoje e dias anteriores) e lançamentos futuros em D+50..D+150.
        foreach (var module in new[] { "accounts_api_current-transactions_test-module_v2-5-1", "accounts_api_current-transactions_test-module_v2-4" })
        {
            registry.Implement(module, (context, _) => Load(context, AccountsMassa.CurrentTransactions(context.Now)));
        }

        // 1 transação em D-180..D e 1 em D-360..D-180.
        foreach (var module in new[] { "accounts_api_bookingdate_test-module_v2-5-1", "accounts_api_bookingdate_test-module_v2-4" })
        {
            registry.Implement(module, (context, _) => Load(context, AccountsMassa.BookingDate(context.Now)));
        }

        // (máximo de página do produto + 1) transações em 360 dias: segue o limite operacional configurado.
        foreach (var module in new[] { "accounts_api_max-page-size_test-module_v2-5-1", "accounts_api_max-page-size_test-module_v2-4" })
        {
            registry.Implement(module, (context, _) =>
            {
                var limit = context.Services.GetRequiredService<IOptions<PaginationOptions>>().Value.LimitFor(AccountsRoutes.Transactions);
                return Load(context, AccountsMassa.MaxPageSize(context.Now, limit));
            });
        }

        // Pelo menos 26 transações nos últimos 6 dias.
        foreach (var module in new[] { "accounts_api_operational-limits_test-module_v2-5-1", "accounts_api_operational-limits_test-module_v2-4" })
        {
            registry.Implement(module, (context, _) => Load(context, AccountsMassa.OperationalLimits(context.Now)));
        }

        // Pendências conhecidas, com o motivo. O teste de pendências lista todas.
        registry.Pending("accounts_api_reserved_balances_test-module_v2-5-1", ReservedBalancesReason);
        registry.Pending("accounts_api_reserved_balances_false_test-module_v2-5-1", ReservedBalancesReason);
        registry.Pending("accounts_api_reserved_balances_operations_limits_v2-5-1", ReservedBalancesReason);
        registry.Pending("accounts_api_alphanumeric_cnpj_test-module_v2-5-1",
            "Exige CNPJ alfanumérico em partieCnpjCpf, que o YAML 2.4.2 deste template não aceita. Entra quando o contrato subir de versão.");
        registry.Pending("accounts_api_multiple-consents_test-module_v2-4",
            "Depende de múltipla alçada no consentimento (camada de segurança) e de um produto de conta conjunta. Não há massa só do produto que resolva.");
    }

    private static Task<ScenarioResult> Load(ScenarioContext context, IReadOnlyList<FakeAccount> accounts)
    {
        context.Services.GetRequiredService<FakeAccountsDataSource>().Load(context.CustomerId, accounts);
        return Task.FromResult(new ScenarioResult(accounts.Select(account => account.Account.AccountId!).ToList()));
    }
}

/// <summary>Gerador da massa fictícia de Contas. Todas as datas são relativas ao instante da rodada.</summary>
public static class AccountsMassa
{
    public const string FirstAccountId = "massa-conta-001";
    public const string SecondAccountId = "massa-conta-002";

    /// <summary>Uma conta corrente completa, com poucas transações recentes.</summary>
    public static IReadOnlyList<FakeAccount> Basic(DateTimeOffset now) =>
        [Checking(now, Transactions(now, 0, 0, 2, 5, 40))];

    /// <summary>Conta corrente completa (primeira) e uma conta pré-paga, sem agência e sem limite.</summary>
    public static IReadOnlyList<FakeAccount> Core(DateTimeOffset now) =>
    [
        Checking(now, Transactions(now, 0, 1, 3, 30, 120, 300)),
        new FakeAccount(
            new Account
            {
                AccountId = SecondAccountId,
                Type = AccountType.PrepaidPayment,
                Subtype = AccountSubtype.Individual,
                CompeCode = "999",
                Number = "0000987654",
                CheckDigit = "3",
                Currency = "BRL",
            },
            Balances(now, 250.00m),
            OverdraftLimits.None,
            []),
    ];

    /// <summary>Hoje (2), D-1, D-3 e D-6, mais lançamentos futuros em D+60 e D+100.</summary>
    public static IReadOnlyList<FakeAccount> CurrentTransactions(DateTimeOffset now) =>
        [Checking(now, Transactions(now, 0, 0, 1, 3, 6, -60, -100))];

    /// <summary>Duas transações em D-180..D e duas em D-360..D-180.</summary>
    public static IReadOnlyList<FakeAccount> BookingDate(DateTimeOffset now) =>
        [Checking(now, Transactions(now, 10, 90, 200, 300))];

    /// <summary>(limite + 1) transações espalhadas pelos últimos 360 dias.</summary>
    public static IReadOnlyList<FakeAccount> MaxPageSize(DateTimeOffset now, int pageLimit) =>
        [Checking(now, Transactions(now, Enumerable.Range(0, pageLimit + 1).Select(index => index % 360).ToArray()))];

    /// <summary>30 transações nos últimos 6 dias (5 por dia, de D a D-5).</summary>
    public static IReadOnlyList<FakeAccount> OperationalLimits(DateTimeOffset now) =>
        [Checking(now, Transactions(now, Enumerable.Range(0, 30).Select(index => index % 6).ToArray()))];

    private static FakeAccount Checking(DateTimeOffset now, IReadOnlyList<Transaction> transactions) => new(
        new Account
        {
            AccountId = FirstAccountId,
            Type = AccountType.Checking,
            Subtype = AccountSubtype.Individual,
            CompeCode = "999",
            BranchCode = "0001",
            Number = "0001234567",
            CheckDigit = "8",
            Currency = "BRL",
        },
        Balances(now, 1520.35m),
        new OverdraftLimits
        {
            Contracted = new Money(1000.00m, "BRL"),
            Used = new Money(0m, "BRL"),
        },
        transactions);

    private static AccountBalances Balances(DateTimeOffset updatedAt, decimal available) => new()
    {
        Available = new Money(available, "BRL"),
        Blocked = new Money(0m, "BRL"),
        AutomaticallyInvested = new Money(available, "BRL"),
        UpdatedAt = updatedAt,
    };

    /// <summary>
    /// Uma transação por item de <paramref name="daysAgo"/> (negativo = lançamento futuro),
    /// ao meio-dia de Brasília, recuando um minuto a cada transação do mesmo dia.
    /// </summary>
    private static IReadOnlyList<Transaction> Transactions(DateTimeOffset now, params int[] daysAgo)
    {
        var today = BusinessCalendar.ToBusinessDate(now);
        var perDay = new Dictionary<int, int>();

        return daysAgo.Select((days, index) =>
        {
            var sequence = perDay[days] = perDay.GetValueOrDefault(days) + 1;
            var moment = new DateTimeOffset(today.AddDays(-days).ToDateTime(new TimeOnly(12, 0)), BusinessCalendar.BrasiliaOffset)
                .AddMinutes(-(sequence - 1));
            var credit = index % 3 == 0;

            return new Transaction
            {
                TransactionId = $"massa-tx-{index + 1:D5}",
                Status = days < 0 ? TransactionStatus.Scheduled : TransactionStatus.Completed,
                CreditDebit = credit ? CreditDebit.Credit : CreditDebit.Debit,
                Name = credit ? "Transferência recebida" : "Pagamento realizado",
                Type = credit ? TransactionType.Pix : TransactionType.Boleto,
                Amount = new Money(10.00m + (index % 50), "BRL"),
                DateTime = moment,
            };
        }).ToList();
    }
}
