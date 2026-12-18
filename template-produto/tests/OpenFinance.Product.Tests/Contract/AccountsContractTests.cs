using System.Net;
using Microsoft.AspNetCore.Routing;
using Microsoft.Extensions.DependencyInjection;
using OpenFinance.Product.Api.Contrato.Accounts;
using OpenFinance.Product.Api.Massa;
using OpenFinance.Product.Api.Produto.Mapping;
using OpenFinance.Product.Tests.Support;

namespace OpenFinance.Product.Tests.Contract;

/// <summary>
/// O corpo de cada resposta do produto, de sucesso e de erro, validado contra o schema do "data"
/// (ou do "errors") correspondente em contracts/accounts.yaml, o YAML oficial.
/// Se o YAML mudar (nova versão da especificação), troque o arquivo e rode estes testes.
/// </summary>
public sealed class AccountsContractTests(ApiFactory factory) : IClassFixture<ApiFactory>
{
    private static readonly OpenApiContract Contract = OpenApiContract.Accounts;

    private const string AccountsPath = "/accounts";
    private const string AccountPath = "/accounts/{accountId}";
    private const string BalancesPath = "/accounts/{accountId}/balances";
    private const string TransactionsPath = "/accounts/{accountId}/transactions";
    private const string CurrentPath = "/accounts/{accountId}/transactions-current";
    private const string LimitsPath = "/accounts/{accountId}/overdraft-limits";

    private static string Day(int daysAgo) =>
        DateOnly.FromDateTime(DateTimeOffset.UtcNow.ToOffset(TimeSpan.FromHours(-3)).DateTime).AddDays(-daysAgo).ToString("yyyy-MM-dd");

    private static async Task AssertConformsAsync(HttpClient client, string template, string url, HttpStatusCode expectedStatus)
    {
        using var response = await client.GetAsync($"{Contract.BasePath}{url}");
        var body = await response.Content.ReadAsStringAsync();
        Assert.True(expectedStatus == response.StatusCode, $"Esperado {expectedStatus}, veio {response.StatusCode}: {body}");

        var problems = await Contract.ValidateProductResponseAsync("GET", template, response);
        Assert.True(problems.Count == 0, $"GET {url} fora do contrato:\n{string.Join("\n", problems)}\n{body}");
    }

    [Fact]
    public void Prefixo_das_rotas_e_o_do_yaml() => Assert.Equal(ApiFactory.BasePath, Contract.BasePath);

    [Fact]
    public void Todas_as_operacoes_do_yaml_existem_na_api()
    {
        var routes = factory.Services.GetRequiredService<EndpointDataSource>().Endpoints
            .OfType<RouteEndpoint>()
            .SelectMany(endpoint => (endpoint.Metadata.GetMetadata<HttpMethodMetadata>()?.HttpMethods ?? [])
                .Select(method => (method, "/" + endpoint.RoutePattern.RawText!.TrimStart('/'))))
            .ToHashSet();

        Assert.Equal(6, Contract.Operations.Count());
        Assert.All(Contract.Operations, operation =>
            Assert.Contains((operation.Method, Contract.BasePath + operation.Path), routes));
    }

    public static TheoryData<string, string, string> SuccessCases() => new()
    {
        { "accounts_api_core_test-module_v2-5-1", AccountsPath, "/accounts" },
        { "accounts_api_core_test-module_v2-5-1", AccountsPath, "/accounts?accountType=CONTA_PAGAMENTO_PRE_PAGA&page=1&page-size=1" },
        { "accounts_api_core_test-module_v2-5-1", AccountsPath, "/accounts?page=7" },
        { "accounts_api_core_test-module_v2-5-1", AccountPath, $"/accounts/{AccountsMassa.FirstAccountId}" },
        { "accounts_api_core_test-module_v2-5-1", AccountPath, $"/accounts/{AccountsMassa.SecondAccountId}" },
        { "accounts_api_core_test-module_v2-5-1", BalancesPath, $"/accounts/{AccountsMassa.FirstAccountId}/balances" },
        { "accounts_api_core_test-module_v2-5-1", LimitsPath, $"/accounts/{AccountsMassa.FirstAccountId}/overdraft-limits" },
        { "accounts_api_core_test-module_v2-5-1", LimitsPath, $"/accounts/{AccountsMassa.SecondAccountId}/overdraft-limits" },
        { "accounts_api_core_test-module_v2-5-1", TransactionsPath, $"/accounts/{AccountsMassa.FirstAccountId}/transactions?fromBookingDate={Day(360)}&toBookingDate={Day(0)}" },
        { "accounts_api_core_test-module_v2-5-1", TransactionsPath, $"/accounts/{AccountsMassa.SecondAccountId}/transactions" },
        { "accounts_api_bookingdate_test-module_v2-5-1", TransactionsPath, $"/accounts/{AccountsMassa.FirstAccountId}/transactions?fromBookingDate={Day(360)}&toBookingDate={Day(180)}" },
        { "accounts_api_max-page-size_test-module_v2-5-1", TransactionsPath, $"/accounts/{AccountsMassa.FirstAccountId}/transactions?page-size=1000&fromBookingDate={Day(360)}&toBookingDate={Day(0)}" },
        { "accounts_api_current-transactions_test-module_v2-5-1", CurrentPath, $"/accounts/{AccountsMassa.FirstAccountId}/transactions-current" },
        { "accounts_api_current-transactions_test-module_v2-5-1", CurrentPath, $"/accounts/{AccountsMassa.FirstAccountId}/transactions-current?fromBookingDate={Day(6)}&toBookingDate={Day(0)}" },
        { "accounts_api_current-transactions_test-module_v2-5-1", CurrentPath, $"/accounts/{AccountsMassa.FirstAccountId}/transactions-current?fromBookingDate={Day(-50)}&toBookingDate={Day(-150)}" },
        { "accounts_api_operational-limits_test-module_v2-5-1", CurrentPath, $"/accounts/{AccountsMassa.FirstAccountId}/transactions-current?page=2&page-size=25&fromBookingDate={Day(6)}&toBookingDate={Day(0)}" },
    };

    [Theory]
    [MemberData(nameof(SuccessCases))]
    public async Task Data_de_sucesso_segue_o_schema_do_yaml(string scenario, string template, string url)
    {
        var (client, _, _) = await factory.SetUpScenarioAsync(scenario);
        await AssertConformsAsync(client, template, url, HttpStatusCode.OK);
    }

    public static TheoryData<string, string, HttpStatusCode> ErrorCases() => new()
    {
        { AccountsPath, "/accounts?accountType=OUTRA", HttpStatusCode.BadRequest },
        { AccountPath, "/accounts/conta-que-nao-existe", HttpStatusCode.NotFound },
        { BalancesPath, "/accounts/conta-que-nao-existe/balances", HttpStatusCode.NotFound },
        { LimitsPath, "/accounts/conta-que-nao-existe/overdraft-limits", HttpStatusCode.NotFound },
        { TransactionsPath, "/accounts/conta-que-nao-existe/transactions", HttpStatusCode.NotFound },
        { TransactionsPath, $"/accounts/{AccountsMassa.FirstAccountId}/transactions?fromBookingDate=2026-01-01", HttpStatusCode.BadRequest },
        { CurrentPath, $"/accounts/{AccountsMassa.FirstAccountId}/transactions-current?fromBookingDate={Day(30)}&toBookingDate={Day(20)}", HttpStatusCode.UnprocessableEntity },
        { CurrentPath, "/accounts/conta-que-nao-existe/transactions-current", HttpStatusCode.NotFound },
    };

    [Theory]
    [MemberData(nameof(ErrorCases))]
    public async Task Erro_de_negocio_segue_o_schema_de_erro_do_yaml_sem_meta(string template, string url, HttpStatusCode status)
    {
        var (client, _, _) = await factory.SetUpScenarioAsync("accounts_api_core_test-module_v2-5-1");
        await AssertConformsAsync(client, template, url, status);
    }

    [Fact]
    public async Task Erro_500_do_stub_tambem_segue_o_schema_de_erro()
    {
        using var host = factory.WithDataSource(new OpenFinance.Product.Api.Produto.AccountsDataSource());
        using var client = ApiFactory.AsGateway(host.CreateClient(), "cliente-1");
        await AssertConformsAsync(client, BalancesPath, "/accounts/conta-1/balances", HttpStatusCode.InternalServerError);
    }

    [Fact]
    public async Task Toda_rota_de_lista_do_yaml_responde_com_os_cabecalhos_de_paginacao_do_seu_formato()
    {
        // Bloqueio antes de produção: rota de lista sem os cabeçalhos do seu formato reprova aqui.
        Assert.Equal([AccountsPath, TransactionsPath, CurrentPath], Contract.ListOperations.Select(operation => operation.Path));
        Assert.True(Contract.HasTotals("GET", AccountsPath));
        Assert.False(Contract.HasTotals("GET", TransactionsPath)); // no YAML, o meta de transações só tem requestDateTime
        Assert.False(Contract.HasTotals("GET", CurrentPath));
        var (client, _, _) = await factory.SetUpScenarioAsync("accounts_api_core_test-module_v2-5-1");

        foreach (var (method, path) in Contract.ListOperations)
        {
            using var response = await client.GetAsync(Contract.BasePath + path.Replace("{accountId}", AccountsMassa.FirstAccountId));

            Assert.Equal(HttpStatusCode.OK, response.StatusCode);
            Assert.Empty(OpenApiContract.ValidatePaginationHeaders(response, Contract.HasTotals(method, path)));
        }
    }

    private static HttpResponseMessage ListResponse(params (string Name, string Value)[] headers)
    {
        var response = new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent("[]", System.Text.Encoding.UTF8, "application/json") };
        foreach (var (name, value) in headers)
        {
            response.Headers.Add(name, value);
        }

        return response;
    }

    [Fact]
    public async Task O_validador_reprova_rota_com_totais_sem_os_tres_cabecalhos()
    {
        using var none = ListResponse();
        Assert.Equal(
            ["Rota de lista sem o cabeçalho 'x-pagination-page-size'.", "Rota de lista sem o cabeçalho 'x-pagination-total-records'.", "Rota de lista sem o cabeçalho 'x-pagination-total-pages'."],
            await Contract.ValidateProductResponseAsync("GET", AccountsPath, none));

        using var partial = ListResponse(("x-pagination-page-size", "25"), ("x-pagination-total-records", "muitos"));
        Assert.Equal(
            ["Cabeçalho 'x-pagination-total-records' deve ser um inteiro não negativo. Veio: 'muitos'.", "Rota de lista sem o cabeçalho 'x-pagination-total-pages'."],
            await Contract.ValidateProductResponseAsync("GET", AccountsPath, partial));

        using var negative = ListResponse(("x-pagination-page-size", "25"), ("x-pagination-total-records", "-1"), ("x-pagination-total-pages", "0"));
        Assert.Single(await Contract.ValidateProductResponseAsync("GET", AccountsPath, negative));

        // has-next não substitui os totais em rota que tem totais.
        using var onlyHasNext = ListResponse(("x-pagination-page-size", "25"), ("x-pagination-has-next", "false"));
        Assert.Equal(2, (await Contract.ValidateProductResponseAsync("GET", AccountsPath, onlyHasNext)).Count);

        using var complete = ListResponse(("x-pagination-page-size", "25"), ("x-pagination-total-records", "0"), ("x-pagination-total-pages", "0"));
        Assert.Empty(await Contract.ValidateProductResponseAsync("GET", AccountsPath, complete));

        // Rota de objeto único não é paginada: não exige os cabeçalhos.
        using var single = new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent("{}", System.Text.Encoding.UTF8, "application/json") };
        Assert.Empty(await Contract.ValidateProductResponseAsync("GET", LimitsPath, single));
    }

    [Theory]
    [InlineData(TransactionsPath)]
    [InlineData(CurrentPath)]
    public async Task O_validador_reprova_rota_de_transacoes_sem_page_size_ou_sem_has_next(string path)
    {
        using var none = ListResponse();
        Assert.Equal(
            ["Rota de lista sem o cabeçalho 'x-pagination-page-size'.", "Rota de lista sem totais precisa do cabeçalho 'x-pagination-has-next'."],
            await Contract.ValidateProductResponseAsync("GET", path, none));

        using var noHasNext = ListResponse(("x-pagination-page-size", "100"));
        Assert.Equal(["Rota de lista sem totais precisa do cabeçalho 'x-pagination-has-next'."], await Contract.ValidateProductResponseAsync("GET", path, noHasNext));

        using var noPageSize = ListResponse(("x-pagination-has-next", "true"));
        Assert.Equal(["Rota de lista sem o cabeçalho 'x-pagination-page-size'."], await Contract.ValidateProductResponseAsync("GET", path, noPageSize));

        using var badValues = ListResponse(("x-pagination-page-size", "cem"), ("x-pagination-has-next", "sim"));
        Assert.Equal(
            ["Cabeçalho 'x-pagination-page-size' deve ser um inteiro não negativo. Veio: 'cem'.", "Cabeçalho 'x-pagination-has-next' deve ser 'true' ou 'false'. Veio: 'sim'."],
            await Contract.ValidateProductResponseAsync("GET", path, badValues));

        using var upperCase = ListResponse(("x-pagination-page-size", "100"), ("x-pagination-has-next", "True"));
        Assert.Single(await Contract.ValidateProductResponseAsync("GET", path, upperCase));

        // Transações não têm total: mandar total é sair do contrato.
        using var withTotals = ListResponse(("x-pagination-page-size", "100"), ("x-pagination-has-next", "true"), ("x-pagination-total-records", "250"), ("x-pagination-total-pages", "3"));
        Assert.Equal(
            ["Rota de lista sem totais não deve mandar 'x-pagination-total-records'.", "Rota de lista sem totais não deve mandar 'x-pagination-total-pages'."],
            await Contract.ValidateProductResponseAsync("GET", path, withTotals));

        using var hasNext = ListResponse(("x-pagination-page-size", "100"), ("x-pagination-has-next", "true"));
        Assert.Empty(await Contract.ValidateProductResponseAsync("GET", path, hasNext));
        using var last = ListResponse(("x-pagination-page-size", "100"), ("x-pagination-has-next", "false"));
        Assert.Empty(await Contract.ValidateProductResponseAsync("GET", path, last));
    }

    [Fact]
    public void Os_valores_de_enum_do_mapeamento_sao_exatamente_os_do_yaml()
    {
        static IEnumerable<string> Sorted(IEnumerable<string> values) => values.Order(StringComparer.Ordinal);

        Assert.Equal(Sorted(Contract.EnumValues("EnumAccountType")), Sorted(SpecEnumNames.AccountTypes.Values));
        Assert.Equal(Sorted(Contract.EnumValues("EnumAccountSubType")), Sorted(SpecEnumNames.AccountSubtypes.Values));
        Assert.Equal(Sorted(Contract.EnumValues("EnumCreditDebitIndicator")), Sorted(SpecEnumNames.CreditDebitTypes.Values));
        Assert.Equal(Sorted(Contract.EnumValues("EnumCompletedAuthorisedPaymentIndicator")), Sorted(SpecEnumNames.TransactionStatuses.Values));
        Assert.Equal(Sorted(Contract.EnumValues("EnumTransactionTypes")), Sorted(SpecEnumNames.TransactionTypes.Values));
        Assert.Equal(Sorted(Contract.EnumValues("EnumPartiePersonType")), Sorted(SpecEnumNames.PersonTypes.Values));
        Assert.Equal(Sorted(Contract.EnumValues("EnumAccountType")), Sorted(AccountsSpecEnums.AccountTypes));
        Assert.Equal(Sorted(Contract.EnumValues("EnumCreditDebitIndicator")), Sorted(AccountsSpecEnums.CreditDebitIndicators));
    }

    [Fact]
    public void O_validador_reprova_campo_a_mais_campo_faltando_e_formato_errado()
    {
        const string valid = """{"availableAmount":{"amount":"1.00","currency":"BRL"},"blockedAmount":{"amount":"0.00","currency":"BRL"},"automaticallyInvestedAmount":{"amount":"1.00","currency":"BRL"},"updateDateTime":"2026-01-15T12:30:00Z"}""";
        Assert.Empty(Contract.ValidateProperty("ResponseAccountBalances", "data", valid));

        Assert.NotEmpty(Contract.ValidateProperty("ResponseAccountBalances", "data", valid.Replace("\"updateDateTime\"", "\"updatedAt\"")));
        Assert.NotEmpty(Contract.ValidateProperty("ResponseAccountBalances", "data", valid.Replace("\"1.00\"", "\"1\"")));
        Assert.NotEmpty(Contract.ValidateProperty("ResponseAccountBalances", "data", valid.Replace("}", ",\"extra\":1}")));
        Assert.NotEmpty(Contract.ValidateProperty("ResponseAccountBalances", "data", """{"data":""" + valid + "}")); // envelope não passa
        Assert.NotEmpty(Contract.ValidateProperty("ResponseAccountList", "data", "{}"));
        Assert.Throws<InvalidOperationException>(() => Contract.ValidateProperty("ResponseAccountBalances", "naoExiste", "{}"));
    }
}
