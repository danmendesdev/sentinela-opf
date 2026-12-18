using System.Diagnostics.Metrics;
using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Diagnostics.Metrics.Testing;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Testing;
using OpenFinance.Gateway.Observability;
using OpenFinance.Gateway.Tests.Support;

namespace OpenFinance.Gateway.Tests.Integration;

/// <summary>Erros de negócio do produto (com meta acrescentado) e erros do próprio gateway.</summary>
public class ErrorTests
{
    private const string Id = FakeProduct.AccountId;
    private const string Meta11 = $$$""","meta":{"totalRecords":1,"totalPages":1,"requestDateTime":"{{{GatewayFactory.NowText}}}"}}""";
    private const string MetaOnlyDate = $$$""","meta":{"requestDateTime":"{{{GatewayFactory.NowText}}}"}}""";

    private static string Error(string code, string title, string detail, string meta = Meta11) =>
        $$$"""{"errors":[{"code":"{{{code}}}","title":"{{{title}}}","detail":"{{{detail}}}"}]{{{meta}}}""";

    private static void AssertGatewayError(HttpResponseMessage response, int status)
    {
        Assert.Equal(status, (int)response.StatusCode);
        Assert.Equal("application/json; charset=utf-8", response.Content.Headers.ContentType!.ToString());
        Assert.Equal("5c2e9d6e-3a6f-4f0e-9b57-1b1f4f1f2a11", response.Headers.GetValues("x-fapi-interaction-id").Single());
    }

    [Fact]
    public async Task Erro_de_negocio_do_produto_e_repassado_com_meta_acrescentado()
    {
        await using var factory = new GatewayFactory();
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts/conta-inexistente/balances");

        AssertGatewayError(response, 404);
        Assert.Equal(FakeProduct.NotFoundJson[..^1] + Meta11, body);
        Assert.Equal("2.4.2", response.Headers.GetValues("x-v").Single());
        Assert.Equal("produto-contas", response.Headers.GetValues("x-product-trace").Single());
    }

    [Fact]
    public async Task Erro_de_negocio_em_transacoes_recebe_meta_so_com_data_e_substitui_meta_do_produto()
    {
        await using var factory = new GatewayFactory();
        factory.Product.Override = context => FakeProduct.WriteAsync(
            context, 422, """{"errors":[{"code":"DATA_INVALIDA","title":"Período inválido","detail":"fromBookingDate depois de toBookingDate."}],"meta":{"requestDateTime":"1999-01-01T00:00:00Z"}}""");
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts/{Id}/transactions");

        AssertGatewayError(response, 422);
        Assert.Equal(Error("DATA_INVALIDA", "Período inválido", "fromBookingDate depois de toBookingDate.", MetaOnlyDate), body);
    }

    [Fact]
    public async Task Recurso_nao_ofertado_vai_para_o_produto_e_o_404_dele_volta_com_meta()
    {
        await using var factory = new GatewayFactory();
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts/{Id}/reserved-balances?page-size=10");

        AssertGatewayError(response, 404);
        Assert.Equal(FakeProduct.NotFoundJson[..^1] + Meta11, body);
        Assert.Equal("2.4.2", response.Headers.GetValues("x-v").Single());
        var call = Assert.Single(factory.Product.Calls);
        Assert.Equal(($"{FakeProduct.Base}/accounts/{Id}/reserved-balances", "?page-size=10"), (call.Path, call.Query));
    }

    [Fact]
    public async Task Recurso_sem_rota_propria_que_responde_200_vira_500_registrado()
    {
        await using var factory = new GatewayFactory();
        factory.Product.Override = context => FakeProduct.WriteAsync(context, 200, "[]");
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts/{Id}/reserved-balances");

        AssertGatewayError(response, 500);
        Assert.Equal(Error("RESPOSTA_FORA_DO_CONTRATO", "Erro interno", "A resposta do serviço responsável pelo recurso é inválida."), body);
        await GatewayFactory.WaitAsync(() => factory.Store.Interactions.Count == 1, "interação guardada");
        Assert.Equal("Recurso respondeu 200 pela rota de repasse: falta a rota dele na tabela do gateway.", factory.Store.Interactions[0].Problem);
    }

    [Theory]
    [InlineData("GET", "/open-banking/credit-cards-accounts/v2/accounts")]
    [InlineData("GET", "/open-banking/accounts/v2")]
    [InlineData("GET", "/open-banking/accounts/v2/")]
    [InlineData("POST", "/open-banking/accounts/v2/accounts")]
    public async Task Rota_fora_da_configuracao_recebe_404_generico_do_gateway_sem_chamar_o_produto(string method, string path)
    {
        await using var factory = new GatewayFactory();
        var response = await factory.CreateGatewayClient().SendAsync(new HttpRequestMessage(new HttpMethod(method), path));

        AssertGatewayError(response, 404);
        Assert.Equal(Error("NAO_ENCONTRADO", "Recurso não encontrado", "O recurso solicitado não existe ou não é ofertado."), await response.Content.ReadAsStringAsync());
        Assert.False(response.Headers.Contains("x-v"));
        Assert.Empty(factory.Product.Calls);
    }

    [Theory]
    [InlineData("page=0", 400, "O parâmetro page deve ser um número inteiro maior ou igual a 1.")]
    [InlineData("page=abc", 400, "O parâmetro page deve ser um número inteiro maior ou igual a 1.")]
    [InlineData("page-size=0", 400, "O parâmetro page-size deve ser um número inteiro entre 1 e 1000.")]
    [InlineData("page-size=-5", 400, "O parâmetro page-size deve ser um número inteiro entre 1 e 1000.")]
    public async Task Pagina_invalida_e_recusada_sem_chamar_o_produto(string query, int status, string detail)
    {
        await using var factory = new GatewayFactory();
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts?{query}");

        AssertGatewayError(response, status);
        Assert.Equal(Error("PARAMETRO_PAGINACAO_INVALIDO", "Parâmetro de paginação inválido", detail), body);
        Assert.Equal("2.4.2", response.Headers.GetValues("x-v").Single());
        Assert.Empty(factory.Product.Calls);
    }

    [Theory]
    [InlineData("accounts")]
    [InlineData("accounts/" + Id + "/transactions")]
    public async Task Page_size_acima_de_1000_e_recusado_com_422_e_o_codigo_de_parametro_invalido(string resource)
    {
        await using var factory = new GatewayFactory();
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/{resource}?page-size=1001");

        AssertGatewayError(response, 422);
        Assert.Equal(
            Error("PARAMETRO_INVALIDO", "Parâmetro inválido", "O parâmetro page-size não pode ser maior que 1000.", resource == "accounts" ? Meta11 : MetaOnlyDate),
            body);
        Assert.Empty(factory.Product.Calls);
    }

    public static TheoryData<string?, string?, string?, string?, string?> HasNext => new()
    {
        { "true", "next", null, null, "25" },
        { "TRUE", "next", null, null, "25" },
        { "false", null, null, null, "25" },
        { null, null, "pagination_headers_missing", "Cabeçalho x-pagination-has-next ausente em endpoint paginado.", "25" },
        { "talvez", null, "pagination_headers_invalid", "Cabeçalho x-pagination-has-next não é true nem false: 'talvez'.", "25" },
        { "1", null, "pagination_headers_invalid", "Cabeçalho x-pagination-has-next não é true nem false: '1'.", "25" },
        { "true", "next", "pagination_headers_missing", "Cabeçalho x-pagination-page-size ausente em endpoint paginado.", null },
        { null, null, "pagination_headers_invalid", "x-pagination-page-size=26 fora do intervalo de 1 até o page-size pedido (25).", "26" },
    };

    [Theory]
    [MemberData(nameof(HasNext))]
    public async Task Transacoes_tem_next_so_com_has_next_true_e_cabecalho_ausente_ou_invalido_vira_violacao(
        string? hasNext, string? expectedNext, string? reason, string? problem, string? pageSize)
    {
        await using var factory = new GatewayFactory();
        using var violations = new MetricCollector<long>(factory.Services.GetRequiredService<IMeterFactory>(), GatewayMetrics.MeterName, "gateway.contract.violations");
        factory.Product.Override = context =>
        {
            if (pageSize is not null)
            {
                context.Response.Headers["x-pagination-page-size"] = pageSize;
            }

            if (hasNext is not null)
            {
                context.Response.Headers["x-pagination-has-next"] = hasNext;
            }

            // Totais que o contrato não pede nesta rota são ignorados.
            context.Response.Headers["x-pagination-total-pages"] = "99";
            return FakeProduct.WriteAsync(context, 200, $"[{FakeProduct.TransactionJson},{FakeProduct.TransactionJson}]");
        };
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts/{Id}/transactions");

        Assert.Equal(200, (int)response.StatusCode);
        // Sem page-size confiável, o efetivo é o número de itens devolvidos (2).
        var size = pageSize == "25" ? 25 : 2;
        var url = $"{GatewayFactory.PublicUrl}{FakeProduct.Base}/accounts/{Id}/transactions";
        var next = expectedNext is null ? string.Empty : $",\"next\":\"{url}?page=2&page-size={size}\"";
        Assert.EndsWith(
            $$$""","links":{"self":"{{{url}}}?page=1&page-size={{{size}}}"{{{next}}}},"meta":{"requestDateTime":"{{{GatewayFactory.NowText}}}"}}""",
            body);
        Assert.DoesNotContain(response.Headers, header => header.Key.StartsWith("x-pagination", StringComparison.OrdinalIgnoreCase));

        await GatewayFactory.WaitAsync(() => factory.Store.Interactions.Count == 1, "interação guardada");
        var record = factory.Store.Interactions[0];
        Assert.Equal((reason, problem, size), (record.ContractViolation, record.Problem, record.EffectivePageSize));
        if (reason is null)
        {
            Assert.Empty(violations.GetMeasurementSnapshot());
        }
        else
        {
            var violation = Assert.Single(violations.GetMeasurementSnapshot());
            Assert.Equal(("contas.produto.internal:8080", "/open-banking/accounts/v2/accounts/{accountId}/transactions", reason),
                (violation.Tags["product"], violation.Tags["route"], violation.Tags["reason"]));
        }
    }

    [Fact]
    public async Task Rota_nao_paginada_nao_valida_parametros_de_pagina()
    {
        await using var factory = new GatewayFactory();
        var response = await factory.CreateGatewayClient().GetAsync($"{FakeProduct.Base}/accounts/{Id}/balances?page-size=5000");

        Assert.Equal(200, (int)response.StatusCode);
        Assert.Equal("?page-size=5000", Assert.Single(factory.Product.Calls).Query);
    }

    [Fact]
    public async Task Periodo_fora_da_janela_em_transactions_current_e_recusado_com_422_sem_chamar_o_produto()
    {
        await using var factory = new GatewayFactory();
        var (response, body) = await GatewayFactory.GetAsync(
            factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts/{Id}/transactions-current?fromBookingDate=2026-11-18&toBookingDate=2026-11-28");

        AssertGatewayError(response, 422);
        Assert.Equal(Error("PARAMETRO_INVALIDO", "Parâmetro inválido", "O parâmetro fromBookingDate não pode ser anterior a 2026-12-12 (D-6).", MetaOnlyDate), body);
        Assert.Empty(factory.Product.Calls);
    }

    [Theory]
    [InlineData("")]
    [InlineData("?fromBookingDate=2026-12-12&toBookingDate=2026-12-18")]
    [InlineData("?fromBookingDate=2027-02-06&toBookingDate=2027-05-17")]
    public async Task Periodo_dentro_da_janela_ou_futuro_em_transactions_current_segue_para_o_produto(string query)
    {
        await using var factory = new GatewayFactory();
        var response = await factory.CreateGatewayClient().GetAsync($"{FakeProduct.Base}/accounts/{Id}/transactions-current{query}");

        Assert.Equal(200, (int)response.StatusCode);
        Assert.Single(factory.Product.Calls);
    }

    [Fact]
    public async Task Periodo_antigo_em_transactions_comum_nao_e_barrado_pelo_gateway()
    {
        await using var factory = new GatewayFactory();
        var response = await factory.CreateGatewayClient().GetAsync($"{FakeProduct.Base}/accounts/{Id}/transactions?fromBookingDate=2026-01-01&toBookingDate=2026-06-01");

        Assert.Equal(200, (int)response.StatusCode);
    }

    [Theory]
    [InlineData(null)]
    [InlineData("marca-desconhecida")]
    public async Task Marca_ausente_ou_desconhecida_vira_500_sem_chamar_o_produto(string? brand)
    {
        await using var factory = new GatewayFactory();
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(brand), $"{FakeProduct.Base}/accounts/{Id}");

        AssertGatewayError(response, 500);
        Assert.Equal(Error("MARCA_NAO_IDENTIFICADA", "Erro interno", "Não foi possível identificar a marca da requisição."), body);
        Assert.Empty(factory.Product.Calls);
    }

    [Theory]
    [InlineData(500)]
    [InlineData(503)]
    public async Task Produto_com_erro_5xx_vira_500_do_gateway_sem_vazar_corpo_nem_cabecalhos(int productStatus)
    {
        await using var factory = new GatewayFactory();
        factory.Product.Override = context =>
        {
            context.Response.Headers["x-interno"] = "stack trace";
            return FakeProduct.WriteAsync(context, productStatus, "NullReferenceException at Produto.cs:42", "text/plain");
        };
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts/{Id}");

        AssertGatewayError(response, 500);
        Assert.Equal(Error("PRODUTO_INDISPONIVEL", "Serviço indisponível", "O serviço responsável pelo recurso está indisponível."), body);
        Assert.False(response.Headers.Contains("x-interno"));
        Assert.Equal("2.4.2", response.Headers.GetValues("x-v").Single());
        await GatewayFactory.WaitAsync(() => factory.Store.Interactions.Count == 1, "interação guardada");
        Assert.Equal($"O produto respondeu {productStatus}.", factory.Store.Interactions[0].Problem);
    }

    [Fact]
    public async Task Produto_fora_do_ar_vira_500()
    {
        await using var factory = new GatewayFactory();
        factory.Product.Override = _ => throw new HttpRequestException("Connection refused");
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts");

        AssertGatewayError(response, 500);
        Assert.Equal(Error("PRODUTO_INDISPONIVEL", "Serviço indisponível", "O serviço responsável pelo recurso está indisponível."), body);
    }

    [Fact]
    public async Task Conexao_recusada_pelo_produto_com_o_cliente_http_real_vira_500()
    {
        await using var factory = new GatewayFactory { UseRealInvoker = true };
        // Porta 9 (discard) em loopback: nada escuta, a conexão é recusada.
        factory.Settings["Gateway:Routes:0:ProductBaseAddress"] = "http://127.0.0.1:9";
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts");

        AssertGatewayError(response, 500);
        Assert.Equal(Error("PRODUTO_INDISPONIVEL", "Serviço indisponível", "O serviço responsável pelo recurso está indisponível."), body);
        await GatewayFactory.WaitAsync(() => factory.Store.Interactions.Count == 1, "interação guardada");
        Assert.False(string.IsNullOrWhiteSpace(factory.Store.Interactions[0].Problem));
    }

    [Fact]
    public async Task Produto_que_nao_responde_a_tempo_vira_504()
    {
        await using var factory = new GatewayFactory();
        factory.Product.Override = context => Task.Delay(TimeSpan.FromSeconds(30), context.RequestAborted);
        var watch = System.Diagnostics.Stopwatch.StartNew();
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts/{Id}/transactions");

        AssertGatewayError(response, 504);
        Assert.Equal(Error("PRODUTO_TEMPO_ESGOTADO", "Tempo de resposta esgotado", "O serviço responsável pelo recurso não respondeu a tempo.", MetaOnlyDate), body);
        Assert.InRange(watch.Elapsed, TimeSpan.FromMilliseconds(400), TimeSpan.FromSeconds(10));
    }

    public static TheoryData<int, string, string, string> OutOfContract => new()
    {
        { 200, "<html>erro</html>", "body_not_json", "O corpo do produto não é um objeto nem uma lista JSON." },
        { 200, "\"texto\"", "body_not_json", "O corpo do produto não é um objeto nem uma lista JSON." },
        { 200, "", "body_not_json", "O corpo do produto não é um objeto nem uma lista JSON." },
        { 204, "", "unexpected_status", "Status 204 não previsto no contrato." },
        { 302, "", "unexpected_status", "Status 302 não previsto no contrato." },
        { 404, "Not Found", "error_without_errors", "Erro 404 do produto sem errors[] em JSON." },
        { 422, """{"errors":[]}""", "error_without_errors", "Erro 422 do produto sem errors[] em JSON." },
        { 400, """["errors"]""", "error_without_errors", "Erro 400 do produto sem errors[] em JSON." },
    };

    [Theory]
    [MemberData(nameof(OutOfContract))]
    public async Task Corpo_do_produto_fora_do_contrato_vira_500_registrado(int status, string productBody, string reason, string problem)
    {
        await using var factory = new GatewayFactory();
        using var violations = new MetricCollector<long>(factory.Services.GetRequiredService<IMeterFactory>(), GatewayMetrics.MeterName, "gateway.contract.violations");
        factory.Product.Override = context =>
        {
            context.Response.Headers["x-pagination-page-size"] = "1";
            context.Response.Headers["x-pagination-total-records"] = "0";
            context.Response.Headers["x-pagination-total-pages"] = "0";
            return productBody.Length == 0 ? Task.FromResult(context.Response.StatusCode = status) : FakeProduct.WriteAsync(context, status, productBody);
        };
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts");

        AssertGatewayError(response, 500);
        Assert.Equal(Error("RESPOSTA_FORA_DO_CONTRATO", "Erro interno", "A resposta do serviço responsável pelo recurso é inválida."), body);
        Assert.DoesNotContain(response.Headers, header => header.Key.StartsWith("x-pagination", StringComparison.OrdinalIgnoreCase));
        await GatewayFactory.WaitAsync(() => factory.Store.Interactions.Count == 1, "interação guardada");
        var record = factory.Store.Interactions[0];
        Assert.Equal((500, "product_contract_violation", problem, reason), (record.StatusCode, record.Outcome, record.Problem, record.ContractViolation));
        var violation = Assert.Single(violations.GetMeasurementSnapshot());
        Assert.Equal((1L, "contas.produto.internal:8080", "/open-banking/accounts/v2/accounts", reason),
            (violation.Value, violation.Tags["product"], violation.Tags["route"], violation.Tags["reason"]));
    }

    public static TheoryData<string?, string?, string?, string, string> BrokenPagination => new()
    {
        { null, null, null, "pagination_headers_missing", "Cabeçalho x-pagination-page-size ausente em endpoint paginado." },
        { "3", null, "1", "pagination_headers_missing", "Cabeçalho x-pagination-total-records ausente em endpoint paginado." },
        { "3", "3", null, "pagination_headers_missing", "Cabeçalho x-pagination-total-pages ausente em endpoint paginado." },
        { "abc", "3", "1", "pagination_headers_invalid", "Cabeçalho x-pagination-page-size não é um inteiro não negativo: 'abc'." },
        { "26", "500", "20", "pagination_headers_invalid", "x-pagination-page-size=26 fora do intervalo de 1 até o page-size pedido (25)." },
    };

    [Theory]
    [MemberData(nameof(BrokenPagination))]
    public async Task Cabecalhos_de_paginacao_ausentes_ou_invalidos_viram_pagina_unica_com_violacao_registrada(
        string? pageSize, string? totalRecords, string? totalPages, string reason, string problem)
    {
        await using var factory = new GatewayFactory();
        using var violations = new MetricCollector<long>(factory.Services.GetRequiredService<IMeterFactory>(), GatewayMetrics.MeterName, "gateway.contract.violations");
        var list = $"[{FakeProduct.AccountJson},{FakeProduct.AccountJson},{FakeProduct.AccountJson}]";
        factory.Product.Override = context =>
        {
            foreach (var (name, value) in new[] { ("x-pagination-page-size", pageSize), ("x-pagination-total-records", totalRecords), ("x-pagination-total-pages", totalPages) })
            {
                if (value is not null)
                {
                    context.Response.Headers[name] = value;
                }
            }

            return FakeProduct.WriteAsync(context, 200, list);
        };
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts");

        // O cliente recebe 200 com a lista como página única: page-size efetivo e total = itens devolvidos.
        Assert.Equal(200, (int)response.StatusCode);
        Assert.Equal(
            $$$"""{"data":{{{list}}},"links":{"self":"{{{GatewayFactory.PublicUrl}}}{{{FakeProduct.Base}}}/accounts?page=1&page-size=3"},"meta":{"totalRecords":3,"totalPages":1,"requestDateTime":"{{{GatewayFactory.NowText}}}"}}""",
            body);
        Assert.DoesNotContain(response.Headers, header => header.Key.StartsWith("x-pagination", StringComparison.OrdinalIgnoreCase));

        // A violação fica registrada contra o produto e a rota: métrica, log e guarda.
        var violation = Assert.Single(violations.GetMeasurementSnapshot());
        Assert.Equal((1L, "contas.produto.internal:8080", "/open-banking/accounts/v2/accounts", reason),
            (violation.Value, violation.Tags["product"], violation.Tags["route"], violation.Tags["reason"]));
        var log = Assert.Single(factory.Services.GetFakeLogCollector().GetSnapshot(), entry => entry.Level == LogLevel.Warning && entry.Category!.EndsWith("GatewayEndpoint", StringComparison.Ordinal));
        Assert.Equal(
            $"Violação de contrato do produto contas.produto.internal:8080 em GET /open-banking/accounts/v2/accounts (interação 5c2e9d6e-3a6f-4f0e-9b57-1b1f4f1f2a11, motivo {reason}, status 200): {problem}",
            log.Message);
        Assert.Equal("contas.produto.internal:8080", log.GetStructuredStateValue("Product"));
        Assert.Equal(reason, log.GetStructuredStateValue("Reason"));
        await GatewayFactory.WaitAsync(() => factory.Store.Interactions.Count == 1, "interação guardada");
        var record = factory.Store.Interactions[0];
        Assert.Equal((200, "success", problem, reason, 1, 25, 1, 3),
            (record.StatusCode, record.Outcome, record.Problem, record.ContractViolation, record.RequestedPage, record.RequestedPageSize, record.EffectivePage, record.EffectivePageSize));
    }

    [Fact]
    public async Task Lista_vazia_sem_cabecalhos_de_paginacao_mantem_o_page_size_pedido_e_total_zero()
    {
        await using var factory = new GatewayFactory();
        factory.Product.Override = context => FakeProduct.WriteAsync(context, 200, "[]");
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{FakeProduct.Base}/accounts/{Id}/transactions?page=2&page-size=50");

        Assert.Equal(200, (int)response.StatusCode);
        var url = $"{GatewayFactory.PublicUrl}{FakeProduct.Base}/accounts/{Id}/transactions";
        Assert.Equal(
            $$$"""{"data":[],"links":{"self":"{{{url}}}?page=2&page-size=50","first":"{{{url}}}?page=1&page-size=50","prev":"{{{url}}}?page=1&page-size=50"},"meta":{"requestDateTime":"{{{GatewayFactory.NowText}}}"}}""",
            body);
    }

    [Fact]
    public async Task Resposta_dentro_do_contrato_nao_registra_violacao()
    {
        await using var factory = new GatewayFactory();
        using var violations = new MetricCollector<long>(factory.Services.GetRequiredService<IMeterFactory>(), GatewayMetrics.MeterName, "gateway.contract.violations");
        await factory.CreateGatewayClient().GetAsync($"{FakeProduct.Base}/accounts");
        await factory.CreateGatewayClient().GetAsync($"{FakeProduct.Base}/accounts/nao-existe");

        await GatewayFactory.WaitAsync(() => factory.Store.Interactions.Count == 2, "interações guardadas");
        Assert.Empty(violations.GetMeasurementSnapshot());
        Assert.All(factory.Store.Interactions, record => Assert.Null(record.ContractViolation));
    }

    [Theory]
    [InlineData(null)]
    [InlineData("   ")]
    public async Task Codigo_do_cliente_ausente_vira_erro_do_gateway_sem_chamar_o_produto(string? customerId)
    {
        await using var factory = new GatewayFactory();
        var client = factory.CreateGatewayClient(customerId: null);
        if (customerId is not null)
        {
            client.DefaultRequestHeaders.TryAddWithoutValidation("customerCode", customerId);
        }

        var (response, body) = await GatewayFactory.GetAsync(client, $"{FakeProduct.Base}/accounts/{Id}/transactions");

        AssertGatewayError(response, 500);
        Assert.Equal(Error("CLIENTE_NAO_IDENTIFICADO", "Erro interno", "Não foi possível identificar o cliente da requisição.", MetaOnlyDate), body);
        Assert.Equal("2.4.2", response.Headers.GetValues("x-v").Single());
        Assert.Empty(factory.Product.Calls);
        await GatewayFactory.WaitAsync(() => factory.Store.Interactions.Count == 1, "interação guardada");
        var record = factory.Store.Interactions[0];
        Assert.Equal(("customer_not_identified", "Cabeçalho do código do cliente ausente.", "dream-bank"), (record.Outcome, record.Problem, record.Brand));
    }

    [Fact]
    public async Task Falha_inesperada_do_proprio_gateway_vira_500_no_formato_do_open()
    {
        await using var factory = new GatewayFactory { TimeOverride = new BrokenClock() };
        var response = await factory.CreateGatewayClient().GetAsync($"{FakeProduct.Base}/accounts");
        var body = await response.Content.ReadAsStringAsync();

        AssertGatewayError(response, 500);
        Assert.StartsWith("""{"errors":[{"code":"ERRO_INTERNO","title":"Erro interno","detail":"Ocorreu um erro inesperado."}],"meta":{"totalRecords":1,"totalPages":1,"requestDateTime":""", body);
    }

    [Fact]
    public async Task Configuracao_invalida_impede_o_gateway_de_subir()
    {
        await using var factory = new GatewayFactory();
        factory.Settings["Gateway:Routes:0:ProductBaseAddress"] = "contas";

        // A subida falha na validação das opções (as regras, uma a uma, estão nos testes de unidade).
        Assert.ThrowsAny<Exception>(() => factory.CreateClient());
        Assert.Empty(factory.Product.Calls);
    }

    private sealed class BrokenClock : TimeProvider
    {
        public override DateTimeOffset GetUtcNow() => throw new InvalidOperationException("relógio quebrado");
    }
}
