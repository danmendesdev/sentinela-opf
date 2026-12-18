using System.Net;
using OpenFinance.Product.Api.Massa;
using OpenFinance.Product.Tests.Support;

namespace OpenFinance.Product.Tests.Integration;

/// <summary>
/// Limite operacional: pedido acima do limite do produto é atendido com o tamanho do limite, e o
/// gateway fica sabendo pelo cabeçalho x-pagination-page-size.
/// </summary>
public sealed class OperationalLimitTests(ApiFactory factory) : IClassFixture<ApiFactory>
{
    private const string MaxPageSize = "accounts_api_max-page-size_test-module_v2-5-1";
    private static readonly string First = AccountsMassa.FirstAccountId;

    private static string Period()
    {
        var today = DateOnly.FromDateTime(DateTimeOffset.UtcNow.ToOffset(TimeSpan.FromHours(-3)).DateTime);
        return $"fromBookingDate={today.AddDays(-360):yyyy-MM-dd}&toBookingDate={today:yyyy-MM-dd}";
    }

    [Fact]
    public async Task Pedido_de_1000_com_limite_de_800_devolve_800_e_avisa_que_ha_proxima()
    {
        using var limited = factory.WithSettings(("OpenFinance:Pagination:OperationalLimits:transactions", "800"));
        var (client, _, _) = await ApiFactory.SetUpScenarioAsync(limited, MaxPageSize); // a massa segue o limite: 801 transações

        using var first = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{First}/transactions?page=1&page-size=1000&{Period()}");

        Assert.Equal(HttpStatusCode.OK, first.StatusCode);
        Assert.Equal(800, (await first.ReadJsonAsync()).GetArrayLength());
        Assert.Equal("800", first.Header("x-pagination-page-size"));
        Assert.Equal("true", first.Header("x-pagination-has-next"));

        using var second = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{First}/transactions?page=2&page-size=1000&{Period()}");
        Assert.Equal(1, (await second.ReadJsonAsync()).GetArrayLength());
        Assert.Equal("800", second.Header("x-pagination-page-size"));
        Assert.Equal("false", second.Header("x-pagination-has-next"));

        // Pedido dentro do limite não é alterado.
        using var small = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{First}/transactions?page-size=100&{Period()}");
        Assert.Equal(100, (await small.ReadJsonAsync()).GetArrayLength());
        Assert.Equal("100", small.Header("x-pagination-page-size"));
        Assert.Equal("true", small.Header("x-pagination-has-next"));

        // O limite é por rota: transactions-current não foi configurada e continua em 1000.
        var today = DateOnly.FromDateTime(DateTimeOffset.UtcNow.ToOffset(TimeSpan.FromHours(-3)).DateTime);
        using var current = await client.GetAsync(
            $"{ApiFactory.BasePath}/accounts/{First}/transactions-current?page-size=1000&fromBookingDate={today.AddDays(-6):yyyy-MM-dd}&toBookingDate={today:yyyy-MM-dd}");
        Assert.Equal("1000", current.Header("x-pagination-page-size"));
    }

    [Fact]
    public async Task Sem_configuracao_o_limite_e_1000()
    {
        var (client, _, _) = await factory.SetUpScenarioAsync(MaxPageSize); // 1001 transações

        using var response = await client.GetAsync($"{ApiFactory.BasePath}/accounts/{First}/transactions?page-size=1000&{Period()}");

        Assert.Equal(1000, (await response.ReadJsonAsync()).GetArrayLength());
        Assert.Equal("1000", response.Header("x-pagination-page-size"));
        Assert.Equal("true", response.Header("x-pagination-has-next"));
    }

    [Fact]
    public async Task Limite_tambem_vale_para_a_lista_de_contas_e_para_transacoes_recentes()
    {
        using var limited = factory.WithSettings(
            ("OpenFinance:Pagination:OperationalLimits:accounts", "30"),
            ("OpenFinance:Pagination:OperationalLimits:transactions-current", "25"));
        var (client, _, _) = await ApiFactory.SetUpScenarioAsync(limited, "accounts_api_operational-limits_test-module_v2-5-1");
        var today = DateOnly.FromDateTime(DateTimeOffset.UtcNow.ToOffset(TimeSpan.FromHours(-3)).DateTime);

        using var accounts = await client.GetAsync($"{ApiFactory.BasePath}/accounts?page-size=1000");
        Assert.Equal("30", accounts.Header("x-pagination-page-size"));

        using var current = await client.GetAsync(
            $"{ApiFactory.BasePath}/accounts/{First}/transactions-current?page-size=1000&fromBookingDate={today.AddDays(-6):yyyy-MM-dd}&toBookingDate={today:yyyy-MM-dd}");
        Assert.Equal(25, (await current.ReadJsonAsync()).GetArrayLength());
        Assert.Equal("25", current.Header("x-pagination-page-size"));
        Assert.Equal("true", current.Header("x-pagination-has-next"));

        // Na lista de contas (rota com totais), os totais são calculados com o tamanho do limite.
        Assert.Equal("1", accounts.Header("x-pagination-total-records"));
        Assert.Equal("1", accounts.Header("x-pagination-total-pages"));
    }
}
