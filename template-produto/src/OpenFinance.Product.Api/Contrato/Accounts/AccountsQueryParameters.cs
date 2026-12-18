using OpenFinance.Product.Api.Contrato.Errors;
using OpenFinance.Product.Api.Contrato.Formatting;
using OpenFinance.Product.Api.Contrato.Pagination;
using OpenFinance.Product.Api.Produto.Domain;

namespace OpenFinance.Product.Api.Contrato.Accounts;

/// <summary>
/// Janela de datas permitida em cada endpoint de transações, relativa a "hoje" em Brasília.
/// /transactions: 12 meses para trás e 12 para a frente.
/// /transactions-current: 7 dias inclusive (D-6) para trás e 12 meses para a frente.
/// </summary>
public sealed record TransactionsWindow(string Name, Func<DateOnly, DateOnly> Earliest, Func<DateOnly, DateOnly> Latest)
{
    public static TransactionsWindow History { get; } =
        new("transactions", today => today.AddMonths(-12), today => today.AddMonths(12));

    public static TransactionsWindow Current { get; } =
        new("transactions-current", today => today.AddDays(-6), today => today.AddMonths(12));
}

/// <summary>
/// Leitura e validação dos parâmetros de consulta da família Contas. Os parâmetros chegam como
/// texto para que qualquer erro saia no formato padrão errors[], e não no 400 genérico do ASP.NET.
/// page e page-size não são validados aqui: a regra do Open para eles é do gateway.
/// Período inválido responde 422 com PARAMETRO_INVALIDO (validado aqui por defesa; o gateway também barra).
/// </summary>
public static class AccountsQueryParameters
{
    /// <summary>Filtro opcional de enum (accountType, creditDebitIndicator). Valor fora do enum: 400.</summary>
    public static string? ParseEnum(string? value, string name, IReadOnlySet<string> allowed)
    {
        if (value is null)
        {
            return null;
        }

        return allowed.Contains(value)
            ? value
            : throw OpenFinanceErrors.InvalidParameter($"O parâmetro '{name}' deve ser um destes valores: {string.Join(", ", allowed)}.");
    }

    /// <summary>accountId da rota: mesmo padrão do YAML (^[a-zA-Z0-9][a-zA-Z0-9-]{0,99}$).</summary>
    public static string EnsureAccountId(string accountId) =>
        SpecFormats.IsResourceId(accountId)
            ? accountId
            : throw OpenFinanceErrors.InvalidParameter("O accountId está fora do padrão da especificação.");

    /// <summary>
    /// Monta o filtro de transações: datas (padrão: hoje), período dentro da janela do endpoint,
    /// indicador de crédito/débito e a página (já com o limite operacional aplicado).
    /// </summary>
    public static TransactionsQuery ParseTransactions(
        string? fromBookingDate,
        string? toBookingDate,
        string? creditDebitIndicator,
        PageRequest page,
        TransactionsWindow window,
        DateOnly today)
    {
        var (from, to) = ParsePeriod(fromBookingDate, toBookingDate, today);

        if (from > to)
        {
            throw OpenFinanceErrors.Unprocessable(ErrorCodes.InvalidParameter, "Período inválido",
                "O parâmetro 'fromBookingDate' não pode ser posterior a 'toBookingDate'.");
        }

        var earliest = window.Earliest(today);
        var latest = window.Latest(today);
        if (from < earliest || to > latest)
        {
            throw OpenFinanceErrors.Unprocessable(ErrorCodes.InvalidParameter, "Período inválido",
                $"Em {window.Name}, o período deve estar entre {earliest:yyyy-MM-dd} e {latest:yyyy-MM-dd}.");
        }

        var indicator = ParseEnum(creditDebitIndicator, "creditDebitIndicator", AccountsSpecEnums.CreditDebitIndicators);
        CreditDebit? creditDebit = indicator switch
        {
            AccountsSpecEnums.Credit => CreditDebit.Credit,
            AccountsSpecEnums.Debit => CreditDebit.Debit,
            _ => null,
        };

        return new TransactionsQuery(from, to, creditDebit, page.Page, page.PageSize);
    }

    /// <summary>
    /// Sem datas: hoje até hoje. Uma data sem a outra: 400 (a especificação exige as duas juntas).
    /// </summary>
    private static (DateOnly From, DateOnly To) ParsePeriod(string? fromBookingDate, string? toBookingDate, DateOnly today)
    {
        if (fromBookingDate is null && toBookingDate is null)
        {
            return (today, today);
        }

        if (fromBookingDate is null || toBookingDate is null)
        {
            var missing = fromBookingDate is null ? "fromBookingDate" : "toBookingDate";
            var informed = fromBookingDate is null ? "toBookingDate" : "fromBookingDate";
            throw OpenFinanceErrors.MissingParameter($"O parâmetro '{missing}' é obrigatório quando '{informed}' é informado.");
        }

        return (ParseDate(fromBookingDate, "fromBookingDate"), ParseDate(toBookingDate, "toBookingDate"));
    }

    private static DateOnly ParseDate(string value, string name) =>
        OpenFinanceDateTime.TryParseDate(value, out var date)
            ? date
            : throw OpenFinanceErrors.InvalidParameter($"O parâmetro '{name}' deve estar no formato yyyy-MM-dd.");
}
