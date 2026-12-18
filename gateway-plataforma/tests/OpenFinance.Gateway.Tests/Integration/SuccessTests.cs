using OpenFinance.Gateway.Tests.Support;

namespace OpenFinance.Gateway.Tests.Integration;

/// <summary>Sucesso: envelope completo, cabeçalhos do ecossistema e repasse dos cabeçalhos internos.</summary>
public class SuccessTests
{
    private const string Id = FakeProduct.AccountId;
    private const string Accounts = $"{GatewayFactory.PublicUrl}{FakeProduct.Base}/accounts";

    [Fact]
    public async Task Recurso_unico_devolve_envelope_completo_e_cabecalhos_do_ecossistema()
    {
        await using var factory = new GatewayFactory();
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts/{Id}/balances");

        Assert.Equal(200, (int)response.StatusCode);
        Assert.Equal(
            $$$"""{"data":{{{FakeProduct.BalancesJson}}},"links":{"self":"{{{Accounts}}}/{{{Id}}}/balances"},"meta":{"totalRecords":1,"totalPages":1,"requestDateTime":"{{{GatewayFactory.NowText}}}"}}""",
            body);
        Assert.Equal("application/json", response.Content.Headers.ContentType!.ToString());
        Assert.Equal(body.Length, response.Content.Headers.ContentLength);
        Assert.Equal("2.4.2", response.Headers.GetValues("x-v").Single());
        Assert.Equal("5c2e9d6e-3a6f-4f0e-9b57-1b1f4f1f2a11", response.Headers.GetValues("x-fapi-interaction-id").Single());
        Assert.Equal("produto-contas", response.Headers.GetValues("x-product-trace").Single());
    }

    [Fact]
    public async Task Produto_recebe_mesmo_caminho_e_so_os_tres_cabecalhos_internos()
    {
        await using var factory = new GatewayFactory();
        var client = factory.CreateGatewayClient(brand: "Dream-Bank");
        client.DefaultRequestHeaders.Add("Accept-Encoding", "gzip");
        client.DefaultRequestHeaders.Add("Authorization", "Bearer segredo");
        client.DefaultRequestHeaders.Add("x-fapi-auth-date", "Fri, 18 Dec 2026 13:20:05 GMT");
        client.DefaultRequestHeaders.Add("x-qualquer", "1");
        await client.GetAsync($"{FakeProduct.Base}/accounts/{Id}?x=1");

        var call = Assert.Single(factory.Product.Calls);
        Assert.Equal("GET", call.Method);
        Assert.Equal($"{FakeProduct.Base}/accounts/{Id}", call.Path);
        Assert.Equal("?x=1", call.Query);
        Assert.Equal("5c2e9d6e-3a6f-4f0e-9b57-1b1f4f1f2a11", call.Headers["x-fapi-interaction-id"]);
        Assert.Equal("cliente-123", call.Headers["customerCode"]);
        Assert.Equal("dream-bank", call.Headers["x-brand"]);
        Assert.Equal("contas.produto.internal:8080", call.Headers["Host"]);
        Assert.Equal(["Host", "customerCode", "x-brand", "x-fapi-interaction-id"], call.Headers.Keys.Order(StringComparer.Ordinal));
    }

    [Fact]
    public async Task Nome_do_cabecalho_do_codigo_do_cliente_e_configuravel_e_o_produto_recebe_customerCode()
    {
        await using var factory = new GatewayFactory();
        factory.Settings["Gateway:CustomerIdHeaderName"] = "x-codigo-cliente";
        var client = factory.CreateGatewayClient(customerId: null);
        client.DefaultRequestHeaders.Add("x-codigo-cliente", " 987 ");
        var response = await client.GetAsync($"{FakeProduct.Base}/accounts/{Id}");

        Assert.Equal(200, (int)response.StatusCode);
        var call = Assert.Single(factory.Product.Calls);
        Assert.Equal("987", call.Headers["customerCode"]);
        Assert.False(call.Headers.ContainsKey("x-codigo-cliente"));
    }

    [Fact]
    public async Task Sem_interaction_id_o_gateway_gera_um_uuid_e_manda_o_mesmo_ao_produto()
    {
        await using var factory = new GatewayFactory();
        var response = await factory.CreateGatewayClient(interactionId: null).GetAsync($"{FakeProduct.Base}/accounts/{Id}");

        var generated = response.Headers.GetValues("x-fapi-interaction-id").Single();
        Assert.True(Guid.TryParseExact(generated, "D", out _));
        Assert.Equal(generated, Assert.Single(factory.Product.Calls).Headers["x-fapi-interaction-id"]);
    }

    [Fact]
    public async Task Lista_sem_parametros_manda_os_padroes_ao_produto_e_esconde_os_cabecalhos_internos()
    {
        await using var factory = new GatewayFactory();
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts?accountType=CONTA_POUPANCA");

        Assert.Equal("?accountType=CONTA_POUPANCA&page=1&page-size=25", Assert.Single(factory.Product.Calls).Query);
        Assert.Equal(
            $$$"""{"data":[{{{FakeProduct.AccountJson}}}],"links":{"self":"{{{Accounts}}}?accountType=CONTA_POUPANCA&page=1&page-size=25"},"meta":{"totalRecords":1,"totalPages":1,"requestDateTime":"{{{GatewayFactory.NowText}}}"}}""",
            body);
        Assert.DoesNotContain(response.Headers, header => header.Key.StartsWith("x-pagination", StringComparison.OrdinalIgnoreCase));
        Assert.Equal("produto-contas", response.Headers.GetValues("x-product-trace").Single());
    }

    [Fact]
    public async Task Limite_operacional_pedido_de_1000_e_produto_usa_800_links_e_meta_com_800()
    {
        await using var factory = new GatewayFactory();
        factory.Product.OperationalLimit = 800;
        factory.Product.TotalRecords = 2000;
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts?page=2&page-size=1000");

        Assert.Equal(200, (int)response.StatusCode);
        Assert.Equal("?page=2&page-size=1000", Assert.Single(factory.Product.Calls).Query);
        Assert.EndsWith(
            $$$""","links":{"self":"{{{Accounts}}}?page=2&page-size=800","first":"{{{Accounts}}}?page=1&page-size=800","prev":"{{{Accounts}}}?page=1&page-size=800","next":"{{{Accounts}}}?page=3&page-size=800","last":"{{{Accounts}}}?page=3&page-size=800"},"meta":{"totalRecords":2000,"totalPages":3,"requestDateTime":"{{{GatewayFactory.NowText}}}"}}""",
            body);

        await GatewayFactory.WaitAsync(() => factory.Store.Interactions.Count == 1, "interação guardada");
        var record = factory.Store.Interactions[0];
        Assert.Equal((2, 1000, 2, 800), (record.RequestedPage, record.RequestedPageSize, record.EffectivePage, record.EffectivePageSize));
    }

    [Fact]
    public async Task Transacoes_tem_self_com_page_size_efetivo_next_sem_last_e_meta_sem_totais()
    {
        await using var factory = new GatewayFactory();
        factory.Product.OperationalLimit = 800;
        factory.Product.TotalRecords = 801;
        var url = $"{Accounts}/{Id}/transactions?fromBookingDate=2026-01-01&toBookingDate=2026-12-18";
        var (_, body) = await GatewayFactory.GetAsync(
            factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts/{Id}/transactions?page-size=1000&fromBookingDate=2026-01-01&toBookingDate=2026-12-18");

        Assert.Equal(
            $$$"""{"data":[{{{FakeProduct.TransactionJson}}}],"links":{"self":"{{{url}}}&page=1&page-size=800","next":"{{{url}}}&page=2&page-size=800"},"meta":{"requestDateTime":"{{{GatewayFactory.NowText}}}"}}""",
            body);
    }

    [Fact]
    public async Task Links_usam_a_url_publica_da_marca_da_requisicao()
    {
        await using var factory = new GatewayFactory();
        var (_, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(brand: "DREAM-INVEST"), $"{FakeProduct.Base}/accounts/{Id}");

        Assert.Contains($"\"self\":\"https://api.dreaminvest.example{FakeProduct.Base}/accounts/{Id}\"", body);
    }

    [Fact]
    public async Task Health_responde_200()
    {
        await using var factory = new GatewayFactory();
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateClient(), "/health");

        Assert.Equal(200, (int)response.StatusCode);
        Assert.Equal("""{"status":"ok"}""", body);
        Assert.Empty(factory.Product.Calls);
    }
}
