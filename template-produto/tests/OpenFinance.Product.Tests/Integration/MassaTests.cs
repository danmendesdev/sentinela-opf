using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.Extensions.DependencyInjection;
using OpenFinance.Product.Api.Massa;
using OpenFinance.Product.Api.Produto;
using OpenFinance.Product.Tests.Support;

namespace OpenFinance.Product.Tests.Integration;

/// <summary>Rotas /_massa e as três travas.</summary>
public sealed class MassaTests(ApiFactory factory) : IClassFixture<ApiFactory>
{
    [Fact]
    public async Task Lista_os_cenarios_do_arquivo_da_familia_com_o_estado_da_massa()
    {
        using var client = ApiFactory.CreateMassaClient(factory);

        using var response = await client.GetAsync("/_massa/cenarios");
        var body = await response.ReadJsonAsync();

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        var catalog = ScenarioCatalog.LoadEmbedded();
        Assert.Equal(catalog.Scenarios.Select(scenario => scenario.Module), body.EnumerateArray().Select(item => item.GetProperty("module").GetString()));

        var core = body.EnumerateArray().Single(item => item.GetProperty("module").GetString() == "accounts_api_core_test-module_v2-5-1");
        Assert.Equal("accounts", core.GetProperty("family").GetString());
        Assert.Equal("produto", core.GetProperty("category").GetString());
        Assert.Equal("pronta", core.GetProperty("massa").GetString());
        Assert.Equal(JsonValueKind.Null, core.GetProperty("pendingReason").ValueKind);
        Assert.NotEmpty(core.GetProperty("needsData").GetString()!);
        Assert.NotEmpty(core.GetProperty("description").GetString()!);
        Assert.True(core.GetProperty("expected").GetArrayLength() > 0);

        var pending = body.EnumerateArray().Single(item => item.GetProperty("module").GetString() == "accounts_api_reserved_balances_test-module_v2-5-1");
        Assert.Equal("pendente", pending.GetProperty("massa").GetString());
        Assert.Equal(AccountsScenarios.ReservedBalancesReason, pending.GetProperty("pendingReason").GetString());
    }

    [Fact]
    public async Task Monta_o_cenario_para_o_cliente_e_devolve_os_recursos_criados()
    {
        using var client = ApiFactory.CreateMassaClient(factory);

        using var response = await client.PostAsJsonAsync("/_massa/cenarios/accounts_api_core_test-module_v2-5-1", new { customerId = "cliente-massa-1" });
        var body = await response.ReadJsonAsync();

        Assert.Equal(HttpStatusCode.Created, response.StatusCode);
        Assert.Equal("accounts_api_core_test-module_v2-5-1", body.GetProperty("scenario").GetString());
        Assert.Equal("cliente-massa-1", body.GetProperty("customerId").GetString());
        Assert.Equal([AccountsMassa.FirstAccountId, AccountsMassa.SecondAccountId], body.GetProperty("resourceIds").EnumerateArray().Select(item => item.GetString()));
    }

    [Fact]
    public async Task Cenario_desconhecido_pendente_ou_sem_cliente_e_recusado()
    {
        using var client = ApiFactory.CreateMassaClient(factory);

        using var unknown = await client.PostAsJsonAsync("/_massa/cenarios/nao-existe", new { customerId = "c" });
        Assert.Equal(HttpStatusCode.NotFound, unknown.StatusCode);
        Assert.Contains("Cenário 'nao-existe' não existe", await unknown.Content.ReadAsStringAsync());

        using var pending = await client.PostAsJsonAsync("/_massa/cenarios/accounts_api_reserved_balances_test-module_v2-5-1", new { customerId = "c" });
        Assert.Equal(HttpStatusCode.NotImplemented, pending.StatusCode);
        Assert.Equal(AccountsScenarios.ReservedBalancesReason, (await pending.ReadJsonAsync()).GetProperty("motivo").GetString());

        using var noCustomer = await client.PostAsJsonAsync("/_massa/cenarios/accounts_api_core_test-module_v2-5-1", new { customerId = " " });
        Assert.Equal(HttpStatusCode.BadRequest, noCustomer.StatusCode);
        using var noBody = await client.PostAsync("/_massa/cenarios/accounts_api_core_test-module_v2-5-1", null);
        Assert.Equal(HttpStatusCode.BadRequest, noBody.StatusCode);
    }

    [Fact]
    public async Task Limpar_apaga_a_massa_de_todos_os_clientes()
    {
        using var isolated = factory.WithSettings(("Massa:AccessKey", ApiFactory.MassaKey));
        var (client, _, _) = await ApiFactory.SetUpScenarioAsync(isolated, "accounts_api_core_test-module_v2-5-1");
        using var massa = ApiFactory.CreateMassaClient(isolated);

        using var deleted = await massa.DeleteAsync("/_massa");
        Assert.Equal(HttpStatusCode.NoContent, deleted.StatusCode);

        using var list = await client.GetAsync($"{ApiFactory.BasePath}/accounts");
        Assert.Equal("[]", await list.Content.ReadAsStringAsync());
    }

    // ---------- Trava 2: chave ----------

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("chave-errada")]
    [InlineData("chave-de-teste ")]
    [InlineData("CHAVE-DE-TESTE")]
    public async Task Sem_a_chave_certa_toda_rota_de_massa_responde_401(string? key)
    {
        using var client = factory.CreateClient();
        if (key is not null)
        {
            client.DefaultRequestHeaders.TryAddWithoutValidation(MassaExtensions.AccessKeyHeader, key);
        }

        using var list = await client.GetAsync("/_massa/cenarios");
        using var setup = await client.PostAsJsonAsync("/_massa/cenarios/accounts_api_core_test-module_v2-5-1", new { customerId = "c" });
        using var clear = await client.DeleteAsync("/_massa");

        Assert.Equal(HttpStatusCode.Unauthorized, list.StatusCode);
        Assert.Equal(HttpStatusCode.Unauthorized, setup.StatusCode);
        Assert.Equal(HttpStatusCode.Unauthorized, clear.StatusCode);
        Assert.Contains("x-massa-key", await list.Content.ReadAsStringAsync());
    }

    [Fact]
    public async Task Massa_desligada_fora_de_producao_nao_mapeia_rotas_e_usa_a_fonte_do_produto()
    {
        using var off = factory.WithSettings(("Massa:Enabled", "false"));
        using var client = ApiFactory.CreateMassaClient(off);

        using var response = await client.GetAsync("/_massa/cenarios");

        Assert.Equal(HttpStatusCode.NotFound, response.StatusCode);
        using var scope = off.Services.CreateScope();
        Assert.IsType<AccountsDataSource>(scope.ServiceProvider.GetRequiredService<IAccountsDataSource>());
    }

    [Fact]
    public void Fora_de_producao_com_massa_ligada_a_fonte_e_a_fake()
    {
        using var scope = factory.Services.CreateScope();
        Assert.IsType<FakeAccountsDataSource>(scope.ServiceProvider.GetRequiredService<IAccountsDataSource>());
    }
}

/// <summary>Trava 1 e trava 3: em Production a Massa não existe, mesmo ligada e com chave configurada.</summary>
public sealed class MassaInProductionTests(ProductionApiFactory factory) : IClassFixture<ProductionApiFactory>
{
    [Theory]
    [InlineData("GET", "/_massa/cenarios")]
    [InlineData("POST", "/_massa/cenarios/accounts_api_core_test-module_v2-5-1")]
    [InlineData("DELETE", "/_massa")]
    public async Task Rotas_de_massa_respondem_404_em_production(string method, string url)
    {
        using var client = ApiFactory.CreateMassaClient(factory); // com a chave certa
        using var request = new HttpRequestMessage(new HttpMethod(method), url);
        if (method == "POST")
        {
            request.Content = JsonContent.Create(new { customerId = "c" });
        }

        using var response = await client.SendAsync(request);

        Assert.Equal(HttpStatusCode.NotFound, response.StatusCode);
    }

    [Fact]
    public void Em_production_nada_da_massa_e_registrado_e_a_fonte_e_a_do_produto()
    {
        using var scope = factory.Services.CreateScope();

        Assert.IsType<AccountsDataSource>(scope.ServiceProvider.GetRequiredService<IAccountsDataSource>());
        Assert.Null(scope.ServiceProvider.GetService<FakeAccountsDataSource>());
        Assert.Null(scope.ServiceProvider.GetService<ScenarioCatalog>());
        Assert.Null(scope.ServiceProvider.GetService<ScenarioRegistry>());
        Assert.Empty(scope.ServiceProvider.GetServices<IScenarioFamily>());
    }

    [Fact]
    public async Task Em_production_a_api_da_familia_sobe_e_responde_pelo_stub()
    {
        using var client = ApiFactory.AsGateway(factory.CreateClient(), "cliente-1");

        using var response = await client.GetAsync($"{ApiFactory.BasePath}/accounts/conta-1");

        Assert.Equal(HttpStatusCode.InternalServerError, response.StatusCode); // stub ainda com TODO
    }
}
