using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.Options;
using OpenFinance.Gateway.Brands;
using OpenFinance.Gateway.Configuration;
using OpenFinance.Gateway.Headers;
using OpenFinance.Gateway.Routing;

namespace OpenFinance.Gateway.Tests.Unit;

public class RoutingAndHeadersTests
{
    private const string Base = "/open-banking/accounts/v2";

    private static GatewayRouteOptions Route(string family, string version, string pattern, string method = "GET") => new()
    {
        Family = family, Version = version, PathPattern = pattern, Method = method, ProductBaseAddress = $"http://{family}.interno:8080/",
    };

    private static RouteTable Table() => new(Options.Create(new GatewayOptions
    {
        Routes =
        [
            Route("accounts", "2.4.2", $"{Base}/accounts"),
            Route("accounts", "2.4.2", $"{Base}/accounts/{{accountId}}"),
            Route("accounts", "2.5.0", $"{Base}/accounts/{{accountId}}/transactions-current"),
            Route("accounts", "2.4.2", $"{Base}/{{**resto}}"),
            Route("loans", "2.3.0", "/open-banking/loans/v2/contracts", "get"),
            Route("payments", "4.0.0", "/open-banking/payments/v4/pix/payments", "POST"),
        ],
    }));

    [Theory]
    [InlineData("GET", Base + "/accounts", "accounts", "2.4.2", Base + "/accounts")]
    [InlineData("get", Base + "/accounts/abc-123", "accounts", "2.4.2", Base + "/accounts/{accountId}")]
    [InlineData("GET", Base + "/accounts/abc/transactions-current", "accounts", "2.5.0", Base + "/accounts/{accountId}/transactions-current")]
    [InlineData("GET", Base + "/accounts/abc/reserved-balances", "accounts", "2.4.2", Base + "/{**resto}")]
    [InlineData("GET", Base + "/qualquer", "accounts", "2.4.2", Base + "/{**resto}")]
    [InlineData("GET", Base + "/a/b/c/d/e", "accounts", "2.4.2", Base + "/{**resto}")]
    [InlineData("GET", "/open-banking/loans/v2/contracts", "loans", "2.3.0", "/open-banking/loans/v2/contracts")]
    [InlineData("POST", "/open-banking/payments/v4/pix/payments", "payments", "4.0.0", "/open-banking/payments/v4/pix/payments")]
    public void Tabela_resolve_familia_e_versao_x_v_pela_rota(string method, string path, string family, string version, string pattern)
    {
        var route = Table().Match(method, path);

        Assert.NotNull(route);
        Assert.Equal((family, version, pattern), (route.Family, route.Version, route.PathPattern));
    }

    [Theory]
    [InlineData("GET", "/")]
    [InlineData("GET", Base)]
    [InlineData("GET", Base + "/")]
    [InlineData("GET", "/open-banking/accounts/v3/accounts")]
    [InlineData("GET", "/OPEN-BANKING/accounts/v2/accounts")]
    [InlineData("GET", "/open-banking/loans/v2/contracts/123")]
    [InlineData("GET", "/open-banking/loans/v2")]
    [InlineData("POST", Base + "/accounts")]
    [InlineData("GET", "/open-banking/payments/v4/pix/payments")]
    [InlineData("GET", "/prefixo" + Base + "/accounts")]
    public void Caminho_ou_metodo_fora_da_tabela_nao_casa(string method, string path) =>
        Assert.Null(Table().Match(method, path));

    [Fact]
    public void Parametro_vazio_nao_casa_e_literal_parecido_com_parametro_e_literal()
    {
        var route = GatewayRoute.From(Route("accounts", "1", $"{Base}/accounts/{{accountId}}/x{{y"));

        Assert.False(route.Matches("GET", $"{Base}/accounts//x{{y"));
        Assert.True(route.Matches("GET", $"{Base}/accounts/1/x{{y"));
        Assert.False(route.Matches("GET", $"{Base}/accounts/1/outro"));
        Assert.False(GatewayRoute.From(Route("a", "1", "/a/{b")).Matches("GET", "/a/x"));
        Assert.False(GatewayRoute.From(Route("a", "1", "/a/b}")).Matches("GET", "/a/x"));
    }

    [Fact]
    public void Rota_e_montada_a_partir_da_configuracao()
    {
        var options = Route("accounts", "2.4.2", $"{Base}/accounts", "get");
        options.Paginated = true;
        options.IncludeTotals = false;
        options.Timeout = TimeSpan.FromSeconds(3);
        options.BookingDateMaxPastDays = 6;

        var route = GatewayRoute.From(options);

        Assert.Equal(("accounts", "2.4.2", "GET", $"{Base}/accounts"), (route.Family, route.Version, route.Method, route.PathPattern));
        Assert.Equal((true, false, "http://accounts.interno:8080", TimeSpan.FromSeconds(3), 6),
            (route.Paginated, route.IncludeTotals, route.ProductBaseAddress, route.Timeout, route.BookingDateMaxPastDays));
        Assert.Equal("accounts.interno:8080", route.Product);
        Assert.False(route.IsFallback);
        Assert.True(GatewayRoute.From(Route("accounts", "1", $"{Base}/{{**resto}}")).IsFallback);
        Assert.False(GatewayRoute.From(Route("accounts", "1", $"{Base}/{{resto}}")).IsFallback);
    }

    [Fact]
    public void Padroes_da_configuracao()
    {
        var options = new GatewayOptions();
        var route = new GatewayRouteOptions();

        Assert.Equal(("x-brand", "customerCode"), (options.BrandHeaderName, options.CustomerIdHeaderName));
        Assert.Equal(("GET", false, true, TimeSpan.FromSeconds(5), (int?)null), (route.Method, route.Paginated, route.IncludeTotals, route.Timeout, route.BookingDateMaxPastDays));
        Assert.Equal((StorageProvider.None, 10_000, 1_000), (options.Storage.Provider, options.Storage.QueueCapacity, options.Storage.MemoryCapacity));
        Assert.Equal((true, 0.1), (options.ContractValidation.Enabled, options.ContractValidation.SampleRate));
        Assert.Equal("Gateway", GatewayOptions.SectionName);
    }

    private static BrandResolver Resolver(string header = "x-brand") => new(Options.Create(new GatewayOptions
    {
        BrandHeaderName = header,
        Brands =
        {
            ["dream-bank"] = new BrandOptions { PublicBaseUrl = "https://api.dreambank.example/" },
            ["dream-invest"] = new BrandOptions { PublicBaseUrl = "https://api.dreaminvest.example" },
        },
    }));

    [Theory]
    [InlineData("dream-bank", "dream-bank", "https://api.dreambank.example")]
    [InlineData(" Dream-Invest ", "dream-invest", "https://api.dreaminvest.example")]
    public void Marca_e_resolvida_pelo_slug_do_cabecalho(string header, string slug, string url)
    {
        Assert.True(Resolver().TryResolve(new HeaderDictionary { ["x-brand"] = header }, out var brand));
        Assert.Equal(new Brand(slug, url), brand);
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData("outra-marca")]
    public void Marca_ausente_ou_desconhecida_nao_ganha_url_padrao(string? header)
    {
        var headers = new HeaderDictionary();
        if (header is not null)
        {
            headers["x-brand"] = header;
        }

        Assert.False(Resolver().TryResolve(headers, out var brand));
        Assert.Null(brand);
    }

    [Fact]
    public void Cabecalho_da_marca_e_configuravel()
    {
        Assert.True(Resolver("x-marca").TryResolve(new HeaderDictionary { ["x-marca"] = "dream-bank" }, out _));
        Assert.False(Resolver("x-marca").TryResolve(new HeaderDictionary { ["x-brand"] = "dream-bank" }, out _));
    }

    [Fact]
    public void Interaction_id_recebido_e_devolvido_como_veio()
    {
        Assert.Equal("5c2e9d6e-3a6f-4f0e-9b57-1b1f4f1f2a11", GatewayHeaders.ResolveInteractionId(new HeaderDictionary { ["x-fapi-interaction-id"] = " 5c2e9d6e-3a6f-4f0e-9b57-1b1f4f1f2a11 " }));
        Assert.Equal("nao-e-uuid", GatewayHeaders.ResolveInteractionId(new HeaderDictionary { ["X-FAPI-Interaction-ID"] = "nao-e-uuid" }));
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("  ")]
    public void Interaction_id_ausente_ou_vazio_e_gerado_como_uuid(string? received)
    {
        var headers = new HeaderDictionary();
        if (received is not null)
        {
            headers["x-fapi-interaction-id"] = received;
        }

        var first = GatewayHeaders.ResolveInteractionId(headers);
        var second = GatewayHeaders.ResolveInteractionId(headers);

        Assert.True(Guid.TryParseExact(first, "D", out var parsed));
        Assert.NotEqual(Guid.Empty, parsed);
        Assert.NotEqual(first, second);
    }

    [Fact]
    public void Nomes_dos_cabecalhos_do_contrato()
    {
        Assert.Equal("x-fapi-interaction-id", GatewayHeaders.InteractionId);
        Assert.Equal("x-v", GatewayHeaders.Version);
        Assert.Equal(("customerCode", "x-brand"), (GatewayHeaders.CustomerId, GatewayHeaders.Brand));
        Assert.Equal("x-pagination-", GatewayHeaders.PaginationPrefix);
        Assert.Equal("x-pagination-page-size", GatewayHeaders.PaginationPageSize);
        Assert.Equal("x-pagination-total-records", GatewayHeaders.PaginationTotalRecords);
        Assert.Equal("x-pagination-total-pages", GatewayHeaders.PaginationTotalPages);
        Assert.Equal("x-pagination-has-next", GatewayHeaders.PaginationHasNext);
    }

    private static GatewayOptions ValidOptions() => new()
    {
        Brands = { ["dream-bank"] = new BrandOptions { PublicBaseUrl = "https://api.dreambank.example" } },
        Routes = [Route("accounts", "2.4.2", $"{Base}/accounts")],
    };

    [Fact]
    public void Configuracao_completa_e_valida()
    {
        var options = ValidOptions();
        options.Brands["outra"] = new BrandOptions { PublicBaseUrl = "http://interno.example" };
        options.Routes.Add(Route("loans", "1", "/x"));

        Assert.True(GatewayOptionsValidation.IsValid(options));
        options.ContractValidation.SampleRate = 0;
        Assert.True(GatewayOptionsValidation.IsValid(options));
        options.ContractValidation.SampleRate = 1;
        Assert.True(GatewayOptionsValidation.IsValid(options));
        options.Routes.Clear();
        Assert.True(GatewayOptionsValidation.IsValid(options));
        options.Storage.ClickHouse.SensitiveRetentionDays = 1;
        options.Storage.ClickHouse.AuditRetentionDays = 1;
        Assert.True(GatewayOptionsValidation.IsValid(options));
        Assert.StartsWith("Configuração do gateway inválida: informe BrandHeaderName, CustomerIdHeaderName,", GatewayOptionsValidation.Message);
    }

    public static TheoryData<string, Action<GatewayOptions>> InvalidOptions => new()
    {
        { "cabeçalho da marca vazio", options => options.BrandHeaderName = " " },
        { "cabeçalho do cliente vazio", options => options.CustomerIdHeaderName = "" },
        { "nenhuma marca", options => options.Brands.Clear() },
        { "URL de marca relativa", options => options.Brands["b"] = new BrandOptions { PublicBaseUrl = "/relativa" } },
        { "URL de marca com outro esquema", options => options.Brands["b"] = new BrandOptions { PublicBaseUrl = "ftp://api.example" } },
        { "família vazia", options => options.Routes[0].Family = " " },
        { "versão vazia", options => options.Routes[0].Version = "" },
        { "método vazio", options => options.Routes[0].Method = " " },
        { "caminho sem barra", options => options.Routes[0].PathPattern = "accounts" },
        { "produto sem endereço absoluto", options => options.Routes[0].ProductBaseAddress = "contas" },
        { "produto com outro esquema", options => options.Routes[0].ProductBaseAddress = "ftp://contas" },
        { "timeout zero", options => options.Routes[0].Timeout = TimeSpan.Zero },
        { "timeout negativo", options => options.Routes[0].Timeout = TimeSpan.FromSeconds(-1) },
        { "segunda rota inválida", options => options.Routes.Add(new GatewayRouteOptions()) },
        { "amostra acima de 1", options => options.ContractValidation.SampleRate = 1.01 },
        { "amostra negativa", options => options.ContractValidation.SampleRate = -0.01 },
        { "prazo sensível zero", options => options.Storage.ClickHouse.SensitiveRetentionDays = 0 },
        { "prazo de auditoria zero", options => options.Storage.ClickHouse.AuditRetentionDays = 0 },
    };

    [Theory]
    [MemberData(nameof(InvalidOptions))]
    public void Configuracao_incompleta_e_invalida(string caso, Action<GatewayOptions> change)
    {
        var options = ValidOptions();
        change(options);

        Assert.False(GatewayOptionsValidation.IsValid(options), caso);
    }
}
