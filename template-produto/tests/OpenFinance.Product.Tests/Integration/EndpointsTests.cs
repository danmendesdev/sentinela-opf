using System.Net;
using System.Text.Json;
using OpenFinance.Product.Api.Massa;
using OpenFinance.Product.Tests.Support;

namespace OpenFinance.Product.Tests.Integration;

/// <summary>Cada endpoint devolve SÓ o conteúdo de "data": sem envelope, links, meta, x-v ou x-fapi-interaction-id.</summary>
public sealed class EndpointsTests(ApiFactory factory) : IClassFixture<ApiFactory>
{
    private const string Core = "accounts_api_core_test-module_v2-5-1";
    private static readonly string First = AccountsMassa.FirstAccountId;

    private static void AssertNoGatewayWork(HttpResponseMessage response, JsonElement body)
    {
        Assert.False(response.Headers.Contains("x-v"));
        Assert.False(response.Headers.Contains("x-fapi-interaction-id"));
        if (body.ValueKind == JsonValueKind.Object)
        {
            Assert.False(body.TryGetProperty("data", out _));
            Assert.False(body.TryGetProperty("links", out _));
            Assert.False(body.TryGetProperty("meta", out _));
        }
    }

    [Fact]
    public async Task Lista_de_contas_devolve_a_lista_pura_com_os_cabecalhos_de_paginacao()
    {
        var (client, _, _) = await factory.SetUpScenarioAsync(Core);

        using var response = await client.GetAsync($"{ApiFactory.BasePath}/accounts");
        var body = await response.ReadJsonAsync();

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.Equal("application/json", response.Content.Headers.ContentType!.MediaType);
        Assert.Equal(JsonValueKind.Array, body.ValueKind);
        Assert.Equal(2, body.GetArrayLength());
        Assert.Equal(First, body[0].GetProperty("accountId").GetString());
        Assert.Equal("Dream Bank", body[0].GetProperty("brandName").GetString());
        Assert.Equal("11222333000181", body[0].GetProperty("companyCnpj").GetString());
        Assert.Equal("CONTA_DEPOSITO_A_VISTA", body[0].GetProperty("type").GetString());
        Assert.False(body[1].TryGetProperty("branchCode", out _)); // pré-paga: campo omitido, não nulo
        Assert.Equal("25", response.Header("x-pagination-page-size"));
        Assert.Equal("2", response.Header("x-pagination-total-records"));
        Assert.Equal("1", response.Header("x-pagination-total-pages"));
        Assert.False(response.Headers.Contains("x-pagination-has-next")); // rota com totais não usa has-next
        AssertNoGatewayWork(response, body);
    }

    [Fact]
    public async Task Lista_de_contas_filtra_por_tipo_e_pagina()
    {
        var (client, _, _) = await factory.SetUpScenarioAsync(Core);

        using var filtered = await client.GetAsync($"{ApiFactory.BasePath}/accounts?accountType=CONTA_PAGAMENTO_PRE_PAGA");
        var prepaid = await filtered.ReadJsonAsync();
        Assert.Equal(AccountsMassa.SecondAccountId, Assert.Single(prepaid.EnumerateArray()).GetProperty("accountId").GetString());
        Assert.Equal("1", filtered.Header("x-pagination-total-records"));

        using var second = await client.GetAsync($"{ApiFactory.BasePath}/accounts?page=2&page-size=1");
        Assert.Equal(AccountsMassa.SecondAccountId, Assert.Single((await second.ReadJsonAsync()).EnumerateArray()).GetProperty("accountId").GetString());
        Assert.Equal("1", second.Header("x-pagination-page-size"));
        Assert.Equal("2", second.Header("x-pagination-total-records"));
        Assert.Equal("2", second.Header("x-pagination-total-pages"));

        using var beyond = await client.GetAsync($"{ApiFactory.BasePath}/accounts?page=9&page-size=1");
        Assert.Equal(HttpStatusCode.OK, beyond.StatusCode);
        Assert.Equal(0, (await beyond.ReadJsonAsync()).GetArrayLength());
        Assert.Equal("2", beyond.Header("x-pagination-total-records"));
    }

    [Fact]
    public async Task Cliente_sem_contas_recebe_lista_vazia_com_totais_zero()
    {
        using var client = ApiFactory.AsGateway(factory.CreateClient(), "cliente-sem-massa");

        using var response = await client.GetAsync($"{ApiFactory.BasePath}/accounts");

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.Equal("[]", await response.Content.ReadAsStringAsync());
        Assert.Equal("0", response.Header("x-pagination-total-records"));
        Assert.Equal("0", response.Header("x-pagination-total-pages"));
    }

    [Fact]
    public async Task Identificacao_saldos_e_limites_devolvem_o_objeto_puro_sem_cabecalho_de_paginacao()
    {
        var (client, _, _) = await factory.SetUpScenarioAsync(Core);

        using var account = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{First}");
        var identification = await account.ReadJsonAsync();
        Assert.Equal(HttpStatusCode.OK, account.StatusCode);
        Assert.Equal("INDIVIDUAL", identification.GetProperty("subtype").GetString());
        Assert.Equal("BRL", identification.GetProperty("currency").GetString());
        Assert.False(account.Headers.Contains("x-pagination-page-size"));
        Assert.False(account.Headers.Contains("x-pagination-has-next"));
        AssertNoGatewayWork(account, identification);

        using var balances = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{First}/balances");
        var saldo = await balances.ReadJsonAsync();
        Assert.Equal("1520.35", saldo.GetProperty("availableAmount").GetProperty("amount").GetString());
        Assert.EndsWith("Z", saldo.GetProperty("updateDateTime").GetString());
        AssertNoGatewayWork(balances, saldo);

        using var limits = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{First}/overdraft-limits");
        var limite = await limits.ReadJsonAsync();
        Assert.Equal("1000.00", limite.GetProperty("overdraftContractedLimit").GetProperty("amount").GetString());
        Assert.False(limite.TryGetProperty("unarrangedOverdraftAmount", out _));
        AssertNoGatewayWork(limits, limite);

        using var noLimits = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{AccountsMassa.SecondAccountId}/overdraft-limits");
        Assert.Equal("{}", await noLimits.Content.ReadAsStringAsync());
    }

    [Fact]
    public async Task Transacoes_devolvem_a_lista_pura_da_mais_nova_para_a_mais_antiga()
    {
        var (client, _, _) = await factory.SetUpScenarioAsync("accounts_api_current-transactions_test-module_v2-5-1");
        var today = DateOnly.FromDateTime(DateTimeOffset.UtcNow.ToOffset(TimeSpan.FromHours(-3)).DateTime);

        using var response = await client.GetAsync(
            $"{ApiFactory.BasePath}/accounts/{First}/transactions-current?fromBookingDate={today.AddDays(-6):yyyy-MM-dd}&toBookingDate={today:yyyy-MM-dd}");
        var body = await response.ReadJsonAsync();

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        Assert.Equal(5, body.GetArrayLength());
        var dates = body.EnumerateArray().Select(item => item.GetProperty("transactionDateTime").GetString()!).ToList();
        Assert.Equal(dates.OrderByDescending(date => date, StringComparer.Ordinal), dates);
        Assert.Matches(@"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$", dates[0]);
        Assert.Equal("25", response.Header("x-pagination-page-size"));
        // Transações não têm total no YAML: só page-size e has-next.
        Assert.Equal("false", response.Header("x-pagination-has-next"));
        Assert.False(response.Headers.Contains("x-pagination-total-records"));
        Assert.False(response.Headers.Contains("x-pagination-total-pages"));
        AssertNoGatewayWork(response, body);

        // Sem filtro: só as de hoje.
        using var todayOnly = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{First}/transactions-current");
        Assert.Equal(2, (await todayOnly.ReadJsonAsync()).GetArrayLength());

        using var debits = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{First}/transactions?creditDebitIndicator=DEBITO");
        var debit = Assert.Single((await debits.ReadJsonAsync()).EnumerateArray());
        Assert.Equal("DEBITO", debit.GetProperty("creditDebitType").GetString());
    }

    [Fact]
    public async Task Paginas_de_transacoes_sao_recortadas_na_consulta()
    {
        var (client, _, _) = await factory.SetUpScenarioAsync("accounts_api_operational-limits_test-module_v2-5-1");
        var today = DateOnly.FromDateTime(DateTimeOffset.UtcNow.ToOffset(TimeSpan.FromHours(-3)).DateTime);
        var period = $"fromBookingDate={today.AddDays(-6):yyyy-MM-dd}&toBookingDate={today:yyyy-MM-dd}";

        using var first = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{First}/transactions-current?page=1&page-size=25&{period}");
        using var second = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{First}/transactions-current?page=2&page-size=25&{period}");
        var firstIds = (await first.ReadJsonAsync()).EnumerateArray().Select(item => item.GetProperty("transactionId").GetString()).ToList();
        var secondIds = (await second.ReadJsonAsync()).EnumerateArray().Select(item => item.GetProperty("transactionId").GetString()).ToList();

        Assert.Equal(25, firstIds.Count);
        Assert.Equal(5, secondIds.Count);
        Assert.Empty(firstIds.Intersect(secondIds));
        Assert.Equal("true", first.Header("x-pagination-has-next"));
        Assert.Equal("false", second.Header("x-pagination-has-next"));
        Assert.False(second.Headers.Contains("x-pagination-total-records"));
        Assert.Equal("25", second.Header("x-pagination-page-size"));
    }
}
