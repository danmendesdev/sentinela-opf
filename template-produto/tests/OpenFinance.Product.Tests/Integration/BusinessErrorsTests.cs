using System.Net;
using System.Text.Json;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.AspNetCore.TestHost;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Testing;
using OpenFinance.Product.Api.Contrato.Errors;
using OpenFinance.Product.Api.Massa;
using OpenFinance.Product.Api.Produto;
using OpenFinance.Product.Api.Produto.Domain;
using OpenFinance.Product.Tests.Support;

namespace OpenFinance.Product.Tests.Integration;

/// <summary>Erros de negócio: status do erro e corpo { errors: [...] }, sem meta.</summary>
public sealed class BusinessErrorsTests(ApiFactory factory) : IClassFixture<ApiFactory>
{
    private const string Core = "accounts_api_core_test-module_v2-5-1";
    private static readonly string First = AccountsMassa.FirstAccountId;

    private static async Task AssertErrorAsync(HttpResponseMessage response, HttpStatusCode status, string code, string? detail = null)
    {
        var text = await response.Content.ReadAsStringAsync();
        Assert.True(status == response.StatusCode, $"Esperado {status}, veio {response.StatusCode}: {text}");
        Assert.Equal("application/json; charset=utf-8", response.Content.Headers.ContentType!.ToString());
        using var json = JsonDocument.Parse(text);
        Assert.Equal(["errors"], json.RootElement.EnumerateObject().Select(property => property.Name)); // sem meta
        var error = Assert.Single(json.RootElement.GetProperty("errors").EnumerateArray());
        Assert.Equal(["code", "title", "detail"], error.EnumerateObject().Select(property => property.Name));
        Assert.Equal(code, error.GetProperty("code").GetString());
        if (detail is not null)
        {
            Assert.Equal(detail, error.GetProperty("detail").GetString());
        }

        Assert.False(response.Headers.Contains("x-pagination-page-size"));
    }

    [Theory]
    [InlineData("")]
    [InlineData("/balances")]
    [InlineData("/transactions")]
    [InlineData("/transactions-current")]
    [InlineData("/overdraft-limits")]
    public async Task Conta_que_o_produto_nao_conhece_para_o_cliente_e_404_de_negocio(string resource)
    {
        using var client = ApiFactory.AsGateway(factory.CreateClient(), "cliente-sem-massa");

        using var response = await client.GetAsync($"{ApiFactory.BasePath}/accounts/conta-fantasma{resource}");

        await AssertErrorAsync(response, HttpStatusCode.NotFound, "NAO_ENCONTRADO", "Conta não encontrada para o cliente.");
    }

    [Fact]
    public async Task Conta_de_outro_cliente_e_404_porque_a_fonte_recebe_o_cliente_do_gateway()
    {
        await factory.SetUpScenarioAsync(Core); // a conta existe, mas para outro cliente
        using var client = ApiFactory.AsGateway(factory.CreateClient(), "outro-cliente");

        using var response = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{First}/balances");

        await AssertErrorAsync(response, HttpStatusCode.NotFound, "NAO_ENCONTRADO", "Conta não encontrada para o cliente.");
    }

    [Fact]
    public async Task O_produto_ignora_qualquer_cabecalho_de_consentimento()
    {
        var (_, _, customerId) = await factory.SetUpScenarioAsync(Core);
        using var client = ApiFactory.AsGateway(factory.CreateClient(), customerId);
        client.DefaultRequestHeaders.Add("x-consent-account-ids", "outra-conta");

        using var account = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{First}");
        using var list = await client.GetAsync($"{ApiFactory.BasePath}/accounts");

        Assert.Equal(HttpStatusCode.OK, account.StatusCode);
        Assert.Equal(2, (await list.ReadJsonAsync()).GetArrayLength());
    }

    [Fact]
    public async Task Periodo_invalido_em_transacoes_recentes_e_422_mesmo_que_o_gateway_ja_barre()
    {
        var (client, _, _) = await factory.SetUpScenarioAsync("accounts_api_current-transactions_test-module_v2-5-1");
        var today = DateOnly.FromDateTime(DateTimeOffset.UtcNow.ToOffset(TimeSpan.FromHours(-3)).DateTime);

        // O caso do motor: D-30 a D-20.
        using var response = await client.GetAsync(
            $"{ApiFactory.BasePath}/accounts/{First}/transactions-current?fromBookingDate={today.AddDays(-30):yyyy-MM-dd}&toBookingDate={today.AddDays(-20):yyyy-MM-dd}");

        await AssertErrorAsync(response, HttpStatusCode.UnprocessableEntity, "PARAMETRO_INVALIDO");

        // O mesmo período é válido em /transactions.
        using var history = await client.GetAsync(
            $"{ApiFactory.BasePath}/accounts/{First}/transactions?fromBookingDate={today.AddDays(-30):yyyy-MM-dd}&toBookingDate={today.AddDays(-20):yyyy-MM-dd}");
        Assert.Equal(HttpStatusCode.OK, history.StatusCode);
    }

    [Theory]
    [InlineData("/accounts?accountType=OUTRA", HttpStatusCode.BadRequest, "PARAMETRO_INVALIDO")]
    [InlineData("/accounts?page=0", HttpStatusCode.BadRequest, "PARAMETRO_INVALIDO")]
    [InlineData("/accounts?page-size=abc", HttpStatusCode.BadRequest, "PARAMETRO_INVALIDO")]
    [InlineData("/accounts/conta_invalida", HttpStatusCode.BadRequest, "PARAMETRO_INVALIDO")]
    [InlineData("/accounts/massa-conta-001/transactions?fromBookingDate=2026-01-01", HttpStatusCode.BadRequest, "PARAMETRO_NAO_INFORMADO")]
    [InlineData("/accounts/massa-conta-001/transactions?fromBookingDate=ontem&toBookingDate=hoje", HttpStatusCode.BadRequest, "PARAMETRO_INVALIDO")]
    [InlineData("/accounts/massa-conta-001/transactions?creditDebitIndicator=X", HttpStatusCode.BadRequest, "PARAMETRO_INVALIDO")]
    [InlineData("/accounts/massa-conta-001/transactions?page-size=-1", HttpStatusCode.BadRequest, "PARAMETRO_INVALIDO")]
    [InlineData("/accounts/massa-conta-001/transactions?fromBookingDate=2000-01-01&toBookingDate=2000-01-02", HttpStatusCode.UnprocessableEntity, "PARAMETRO_INVALIDO")]
    public async Task Parametro_invalido_sai_no_formato_de_erro(string url, HttpStatusCode status, string code)
    {
        var (client, _, _) = await factory.SetUpScenarioAsync(Core);

        using var response = await client.GetAsync($"{ApiFactory.BasePath}{url}");

        await AssertErrorAsync(response, status, code);
    }

    [Fact]
    public async Task Recurso_nao_ofertado_por_configuracao_e_404_de_negocio()
    {
        using var configured = factory.WithSettings(("OpenFinance:Resources:overdraft-limits:Offered", "false"));
        var (client, _, _) = await ApiFactory.SetUpScenarioAsync(configured, Core);

        using var limits = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{First}/overdraft-limits");
        await AssertErrorAsync(limits, HttpStatusCode.NotFound, "NAO_ENCONTRADO", "Recurso não ofertado por esta instituição.");

        // Os outros recursos continuam ofertados.
        using var balances = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{First}/balances");
        Assert.Equal(HttpStatusCode.OK, balances.StatusCode);
    }

    [Fact]
    public async Task Rota_que_a_api_nao_implementa_como_reserved_balances_e_404_no_formato_de_erro()
    {
        // Cenário do motor accounts_api_reserved_balances_not_found: 404 com corpo de erro em todas as contas.
        var (client, accountIds, _) = await factory.SetUpScenarioAsync("accounts_api_reserved_balances_not_found_v2-5-1");

        foreach (var accountId in accountIds)
        {
            using var response = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{accountId}/reserved-balances");
            await AssertErrorAsync(response, HttpStatusCode.NotFound, "NAO_ENCONTRADO", "Recurso não ofertado por esta instituição.");
        }
    }

    [Fact]
    public async Task Sem_o_cliente_informado_pelo_gateway_e_500()
    {
        using var client = factory.CreateClient();

        using var response = await client.GetAsync($"{ApiFactory.BasePath}/accounts");

        await AssertErrorAsync(response, HttpStatusCode.InternalServerError, "INTERNAL_SERVER_ERROR", "O gateway não informou o cliente (cabeçalho 'customerCode').");
    }

    [Theory]
    [InlineData(null, "O gateway não informou a marca (cabeçalho 'x-brand').")]
    [InlineData("marca-desconhecida", "Marca 'marca-desconhecida' sem configuração em OpenFinance:Brands.")]
    public async Task Lista_de_contas_sem_marca_conhecida_e_500_e_nao_um_nome_padrao(string? brand, string detail)
    {
        var (_, _, customerId) = await factory.SetUpScenarioAsync(Core);
        using var client = ApiFactory.AsGateway(factory.CreateClient(), customerId, brand);

        using var list = await client.GetAsync($"{ApiFactory.BasePath}/accounts");
        await AssertErrorAsync(list, HttpStatusCode.InternalServerError, "INTERNAL_SERVER_ERROR", detail);

        // A marca só é exigida onde entra no data: os outros recursos respondem.
        using var balances = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{First}/balances");
        Assert.Equal(HttpStatusCode.OK, balances.StatusCode);
    }

    // ---------- o que o sistema do produto devolve (ausência nunca vira valor bom) ----------

    private HttpClient ClientWith(StubAccountsDataSource source, WebApplicationFactory<Program>? host = null) =>
        ApiFactory.AsGateway((host ?? factory.WithDataSource(source)).CreateClient(), "cliente-1");

    [Fact]
    public async Task Saldo_que_o_produto_nao_informou_e_500_nunca_zero()
    {
        var source = new StubAccountsDataSource { Balances = (_, _) => Samples.Balances() with { Available = null } };
        using var client = ClientWith(source);

        using var response = await client.GetAsync($"{ApiFactory.BasePath}/accounts/conta-1/balances");

        await AssertErrorAsync(response, HttpStatusCode.InternalServerError, "INTERNAL_SERVER_ERROR",
            "A fonte de dados do produto não informou um valor válido para 'availableAmount': campo obrigatório ausente.");
    }

    [Fact]
    public async Task Transacoes_sem_a_indicacao_de_proxima_pagina_ou_incoerentes_sao_500()
    {
        var source = new StubAccountsDataSource();
        using var client = ClientWith(source);
        var url = $"{ApiFactory.BasePath}/accounts/conta-1/transactions?page-size=25";

        source.Transactions = (_, _, _) => new TransactionsPage([Samples.Transaction()], null);
        using var noHasNext = await client.GetAsync(url);
        await AssertErrorAsync(noHasNext, HttpStatusCode.InternalServerError, "INTERNAL_SERVER_ERROR",
            "A fonte de dados do produto não informou um valor válido para 'x-pagination-has-next': campo obrigatório ausente.");
        Assert.False(noHasNext.Headers.Contains("x-pagination-has-next"));

        source.Transactions = (_, _, _) => new TransactionsPage(null, false);
        using var noItems = await client.GetAsync(url);
        await AssertErrorAsync(noItems, HttpStatusCode.InternalServerError, "INTERNAL_SERVER_ERROR",
            "A fonte de dados do produto não informou um valor válido para 'data': campo obrigatório ausente.");

        // A fonte pode BUSCAR page-size + 1, mas tem que DEVOLVER no máximo page-size.
        source.Transactions = (_, _, _) => new TransactionsPage(Enumerable.Range(0, 26).Select(index => Samples.Transaction($"t{index}")).ToList(), true);
        using var tooMany = await client.GetAsync(url);
        await AssertErrorAsync(tooMany, HttpStatusCode.InternalServerError, "INTERNAL_SERVER_ERROR",
            "A fonte de dados do produto não informou um valor válido para 'data': a fonte devolveu mais transações que o page-size pedido.");

        // No limite: exatamente page-size itens é aceito, com ou sem próxima página.
        source.Transactions = (_, _, _) => new TransactionsPage(Enumerable.Range(0, 25).Select(index => Samples.Transaction($"t{index}")).ToList(), true);
        using var exact = await client.GetAsync(url);
        Assert.Equal(HttpStatusCode.OK, exact.StatusCode);
        Assert.Equal(25, (await exact.ReadJsonAsync()).GetArrayLength());
        Assert.Equal("true", exact.Header("x-pagination-has-next"));
        Assert.Equal("25", exact.Header("x-pagination-page-size"));
    }

    [Fact]
    public async Task Fonte_recebe_a_pagina_ja_com_o_limite_operacional_e_o_filtro_validado()
    {
        var source = new StubAccountsDataSource
        {
            Transactions = (_, _, _) => new TransactionsPage([], false),
            CurrentTransactions = (_, _, _) => new TransactionsPage([Samples.Transaction()], true),
        };
        using var host = factory.WithDataSource(source).WithWebHostBuilder(builder =>
            builder.UseSetting("OpenFinance:Pagination:OperationalLimits:transactions", "800"));
        using var client = ClientWith(source, host);
        var today = DateOnly.FromDateTime(DateTimeOffset.UtcNow.ToOffset(TimeSpan.FromHours(-3)).DateTime);

        using var response = await client.GetAsync($"{ApiFactory.BasePath}/accounts/conta-1/transactions?page=3&page-size=1000&creditDebitIndicator=CREDITO");

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.Equal(new TransactionsQuery(today, today, CreditDebit.Credit, 3, 800), source.LastQuery);
        Assert.Equal("800", response.Header("x-pagination-page-size"));
        Assert.Equal("false", response.Header("x-pagination-has-next"));
        Assert.False(response.Headers.Contains("x-pagination-total-records"));
        Assert.False(response.Headers.Contains("x-pagination-total-pages"));

        // transactions-current usa a outra consulta da fonte (e o limite da rota dela, aqui o padrão).
        using var current = await client.GetAsync($"{ApiFactory.BasePath}/accounts/conta-1/transactions-current?page-size=1000");
        Assert.Equal(1, (await current.ReadJsonAsync()).GetArrayLength());
        Assert.Equal(new TransactionsQuery(today, today, null, 1, 1000), source.LastQuery);
        Assert.Equal("true", current.Header("x-pagination-has-next"));
    }

    [Fact]
    public async Task Conta_com_dado_invalido_e_500_mesmo_fora_do_filtro_por_tipo()
    {
        var source = new StubAccountsDataSource
        {
            Accounts = _ => [Samples.Account("conta-1"), Samples.Account("conta-2") with { Type = AccountType.Savings }],
        };
        using var client = ClientWith(source);

        using var ok = await client.GetAsync($"{ApiFactory.BasePath}/accounts?accountType=CONTA_DEPOSITO_A_VISTA");
        Assert.Equal("conta-1", Assert.Single((await ok.ReadJsonAsync()).EnumerateArray()).GetProperty("accountId").GetString());
        Assert.Equal("1", ok.Header("x-pagination-total-records"));

        source.Accounts = _ => [Samples.Account("conta-1"), Samples.Account("conta-2") with { Type = AccountType.Savings, Number = null }];
        using var broken = await client.GetAsync($"{ApiFactory.BasePath}/accounts?accountType=CONTA_DEPOSITO_A_VISTA");
        await AssertErrorAsync(broken, HttpStatusCode.InternalServerError, "INTERNAL_SERVER_ERROR",
            "A fonte de dados do produto não informou um valor válido para 'number': campo obrigatório ausente.");

        source.Accounts = _ => [Samples.Account() with { AccountId = null }];
        using var noId = await client.GetAsync($"{ApiFactory.BasePath}/accounts");
        await AssertErrorAsync(noId, HttpStatusCode.InternalServerError, "INTERNAL_SERVER_ERROR");

        source.Accounts = _ => null;
        using var noList = await client.GetAsync($"{ApiFactory.BasePath}/accounts");
        await AssertErrorAsync(noList, HttpStatusCode.InternalServerError, "INTERNAL_SERVER_ERROR",
            "A fonte de dados do produto não informou um valor válido para 'data': campo obrigatório ausente.");
    }

    [Fact]
    public async Task Erro_de_negocio_lancado_pela_fonte_do_produto_e_repassado()
    {
        var source = new StubAccountsDataSource
        {
            Balances = (_, _) => throw OpenFinanceErrors.SiteIsOverloaded(),
            Limits = (_, _) => throw new OpenFinanceException(422, "CODIGO_DO_PRODUTO", "Título", "Detalhe do produto."),
            Account = (_, _) => throw new InvalidOperationException("string de conexão secreta"),
        };
        using var client = ClientWith(source);

        using var overloaded = await client.GetAsync($"{ApiFactory.BasePath}/accounts/conta-1/balances");
        await AssertErrorAsync(overloaded, (HttpStatusCode)529, "SITE_IS_OVERLOADED");

        using var custom = await client.GetAsync($"{ApiFactory.BasePath}/accounts/conta-1/overdraft-limits");
        await AssertErrorAsync(custom, HttpStatusCode.UnprocessableEntity, "CODIGO_DO_PRODUTO", "Detalhe do produto.");

        using var unexpected = await client.GetAsync($"{ApiFactory.BasePath}/accounts/conta-1");
        await AssertErrorAsync(unexpected, HttpStatusCode.InternalServerError, "INTERNAL_SERVER_ERROR", ErrorHandlingFilter.UnexpectedDetail);
        Assert.DoesNotContain("secreta", await unexpected.Content.ReadAsStringAsync());
    }

    [Fact]
    public async Task Stub_do_produto_ainda_sem_implementacao_e_500_em_todos_os_endpoints()
    {
        using var host = factory.WithDataSource(new AccountsDataSource());
        using var client = ApiFactory.AsGateway(host.CreateClient(), "cliente-1");

        foreach (var url in new[] { "/accounts", "/accounts/conta-1", "/accounts/conta-1/balances", "/accounts/conta-1/transactions", "/accounts/conta-1/transactions-current", "/accounts/conta-1/overdraft-limits" })
        {
            using var response = await client.GetAsync($"{ApiFactory.BasePath}{url}");
            await AssertErrorAsync(response, HttpStatusCode.InternalServerError, "INTERNAL_SERVER_ERROR", ErrorHandlingFilter.NotImplementedDetail);
        }
    }

    [Fact]
    public async Task Interaction_id_entra_no_escopo_de_log_da_requisicao()
    {
        var logs = new FakeLogCollector();
        using var host = factory.WithWebHostBuilder(builder => builder.ConfigureTestServices(services =>
            services.AddLogging(logging => logging.AddProvider(new FakeLoggerProvider(logs)))));
        using var client = ApiFactory.AsGateway(host.CreateClient(), "cliente-1", interactionId: "interacao-de-teste-123");

        using var response = await client.GetAsync($"{ApiFactory.BasePath}/accounts/conta-x"); // 404 → o filtro de erros registra

        Assert.Equal(HttpStatusCode.NotFound, response.StatusCode);
        var record = Assert.Single(logs.GetSnapshot(), item => item.Category == typeof(ErrorHandlingFilter).FullName);
        Assert.Contains(record.Scopes.OfType<IEnumerable<KeyValuePair<string, object?>>>().SelectMany(scope => scope),
            pair => pair.Key == "FapiInteractionId" && Equals(pair.Value, "interacao-de-teste-123"));
        // O produto não devolve o cabeçalho: isso é do gateway.
        Assert.False(response.Headers.Contains("x-fapi-interaction-id"));
    }
}
