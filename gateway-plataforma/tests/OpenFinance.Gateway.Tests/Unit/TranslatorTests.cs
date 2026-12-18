using System.Text;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.WebUtilities;
using OpenFinance.Gateway.Brands;
using OpenFinance.Gateway.Errors;
using OpenFinance.Gateway.Pagination;
using OpenFinance.Gateway.Product;
using OpenFinance.Gateway.Routing;

namespace OpenFinance.Gateway.Tests.Unit;

/// <summary>Tradução da resposta do produto na resposta do ecossistema.</summary>
public class TranslatorTests
{
    private const string Path = "/open-banking/accounts/v2/accounts";
    private const string Url = "https://api.dreambank.example";
    private const string Date = "\"requestDateTime\":\"2026-12-18T13:20:05Z\"";
    private const string Meta11 = $"\"meta\":{{\"totalRecords\":1,\"totalPages\":1,{Date}}}";
    private static readonly DateTimeOffset Now = new(2026, 12, 18, 13, 20, 5, TimeSpan.Zero);

    private static GatewayRoute Route(bool paginated = false, bool includeTotals = true, string pattern = Path) =>
        new("accounts", "2.4.2", "GET", pattern, paginated, includeTotals, "http://contas.interno", TimeSpan.FromSeconds(1));

    private static GatewayRequest Request(GatewayRoute route, string query = "", PageRequest? requested = null) =>
        new(route, new Brand("dream-bank", Url), Path, new QueryCollection(QueryHelpers.ParseQuery(query)), new QueryString(query), requested, Now);

    private static ProductResult Product(int status, string body, ProductCallStatus callStatus = ProductCallStatus.Responded, string? problem = null, params (string Name, string Value)[] headers)
    {
        var dictionary = new HeaderDictionary();
        foreach (var (name, value) in headers)
        {
            dictionary[name] = value;
        }

        return new ProductResult(callStatus, status, Encoding.UTF8.GetBytes(body), dictionary, TimeSpan.FromMilliseconds(12), problem);
    }

    private static (string Name, string Value)[] Pagination(int pageSize, int totalRecords, int totalPages) =>
    [
        ("x-pagination-page-size", pageSize.ToString()), ("x-pagination-total-records", totalRecords.ToString()), ("x-pagination-total-pages", totalPages.ToString()),
    ];

    private static string Text(GatewayResponse response) => Encoding.UTF8.GetString(response.Body);

    private static string Error(Envelope.ErrorItem error, string meta = Meta11) =>
        $"{{\"errors\":[{{\"code\":\"{error.Code}\",\"title\":\"{error.Title}\",\"detail\":\"{error.Detail}\"}}],{meta}}}";

    [Fact]
    public void Sucesso_de_recurso_unico_vira_envelope_com_self_e_meta_1_1()
    {
        var response = ProductResponseTranslator.Translate(Product(200, "{\"a\":1}"), Request(Route(), "?x=1"));

        Assert.Equal((200, "success", true, (PageRequest?)null, (string?)null), (response.StatusCode, response.Outcome, response.KeepProductHeaders, response.Effective, response.Problem));
        Assert.Equal($"{{\"data\":{{\"a\":1}},\"links\":{{\"self\":\"{Url}{Path}?x=1\"}},{Meta11}}}", Text(response));
    }

    [Fact]
    public void Sucesso_de_recurso_unico_sem_totais_tem_meta_so_com_data()
    {
        var response = ProductResponseTranslator.Translate(Product(200, "{}"), Request(Route(includeTotals: false)));

        Assert.Equal($"{{\"data\":{{}},\"links\":{{\"self\":\"{Url}{Path}\"}},\"meta\":{{{Date}}}}}", Text(response));
    }

    [Fact]
    public void Sucesso_paginado_usa_o_page_size_efetivo_e_os_totais_do_produto()
    {
        var response = ProductResponseTranslator.Translate(
            Product(200, "[]", headers: Pagination(800, 2000, 3)),
            Request(Route(paginated: true), "?page=2&page-size=1000", new PageRequest(2, 1000)));

        Assert.Equal((200, "success", true, new PageRequest(2, 800)), (response.StatusCode, response.Outcome, response.KeepProductHeaders, response.Effective));
        Assert.Equal(
            $"{{\"data\":[],\"links\":{{\"self\":\"{Url}{Path}?page=2&page-size=800\",\"first\":\"{Url}{Path}?page=1&page-size=800\",\"prev\":\"{Url}{Path}?page=1&page-size=800\",\"next\":\"{Url}{Path}?page=3&page-size=800\",\"last\":\"{Url}{Path}?page=3&page-size=800\"}},\"meta\":{{\"totalRecords\":2000,\"totalPages\":3,{Date}}}}}",
            Text(response));
    }

    [Fact]
    public void Sucesso_paginado_sem_totais_nao_tem_last_nem_totais_no_meta()
    {
        var response = ProductResponseTranslator.Translate(
            Product(200, "[]", headers: [("x-pagination-page-size", "25"), ("x-pagination-has-next", "true")]),
            Request(Route(paginated: true, includeTotals: false), "", new PageRequest(1, 25)));

        Assert.Equal((200, new PageRequest(1, 25), null, null), (response.StatusCode, response.Effective, response.ViolationReason, response.Problem));
        Assert.Equal(
            $"{{\"data\":[],\"links\":{{\"self\":\"{Url}{Path}?page=1&page-size=25\",\"next\":\"{Url}{Path}?page=2&page-size=25\"}},\"meta\":{{{Date}}}}}",
            Text(response));
    }

    [Theory]
    [InlineData("[1,2,3]", 2, 3, 3, 3)]
    [InlineData("[7]", 1, 1, 1, 1)]
    [InlineData("{\"a\":1}", 1, 1, 1, 1)]
    [InlineData("[]", 1, 25, 0, 25)]
    public void Paginado_sem_cabecalhos_vira_pagina_unica_com_a_violacao_anotada(string data, int page, int effectiveSize, int total, int selfSize)
    {
        var response = ProductResponseTranslator.Translate(Product(200, data), Request(Route(paginated: true), "", new PageRequest(page, 25)));

        Assert.Equal((200, "success", true, new PageRequest(page, effectiveSize)), (response.StatusCode, response.Outcome, response.KeepProductHeaders, response.Effective));
        Assert.Equal(("pagination_headers_missing", "Cabeçalho x-pagination-page-size ausente em endpoint paginado."), (response.ViolationReason, response.Problem));
        Assert.Contains($"\"self\":\"{Url}{Path}?page={page}&page-size={selfSize}\"", Text(response));
        Assert.EndsWith($"\"meta\":{{\"totalRecords\":{total},\"totalPages\":1,{Date}}}}}", Text(response));
        Assert.Equal(page > 1, Text(response).Contains("\"prev\""));
        Assert.DoesNotContain("\"next\"", Text(response));
    }

    [Fact]
    public void Paginado_com_cabecalho_invalido_tambem_vira_pagina_unica()
    {
        var response = ProductResponseTranslator.Translate(
            Product(200, "[1,2]", headers: [("x-pagination-page-size", "26"), ("x-pagination-has-next", "false")]),
            Request(Route(paginated: true, includeTotals: false), "", new PageRequest(1, 25)));

        Assert.Equal((200, new PageRequest(1, 2), "pagination_headers_invalid"), (response.StatusCode, response.Effective, response.ViolationReason));
        Assert.Equal("x-pagination-page-size=26 fora do intervalo de 1 até o page-size pedido (25).", response.Problem);
        Assert.Equal($"{{\"data\":[1,2],\"links\":{{\"self\":\"{Url}{Path}?page=1&page-size=2\"}},\"meta\":{{{Date}}}}}", Text(response));
    }

    [Theory]
    [InlineData("true", 3, true, null)]
    [InlineData("false", 3, false, null)]
    [InlineData("False", 1, false, null)]
    [InlineData(null, 2, false, "pagination_headers_missing")]
    [InlineData("sim", 2, false, "pagination_headers_invalid")]
    public void Rota_sem_totais_monta_next_so_com_has_next_true_e_nunca_last(string? hasNext, int page, bool next, string? reason)
    {
        var headers = hasNext is null
            ? new[] { ("x-pagination-page-size", "10") }
            : new[] { ("x-pagination-page-size", "10"), ("x-pagination-has-next", hasNext) };
        var response = ProductResponseTranslator.Translate(
            Product(200, "[1]", headers: headers), Request(Route(paginated: true, includeTotals: false), "?page-size=10", new PageRequest(page, 10)));

        var text = Text(response);
        Assert.Equal((200, new PageRequest(page, 10), reason), (response.StatusCode, response.Effective, response.ViolationReason));
        Assert.Contains($"\"self\":\"{Url}{Path}?page={page}&page-size=10\"", text);
        Assert.Equal(next, text.Contains($"\"next\":\"{Url}{Path}?page={page + 1}&page-size=10\""));
        Assert.Equal(next, text.Contains("\"next\""));
        Assert.Equal(page > 1, text.Contains($"\"first\":\"{Url}{Path}?page=1&page-size=10\",\"prev\":\"{Url}{Path}?page={page - 1}&page-size=10\""));
        Assert.DoesNotContain("\"last\"", text);
        Assert.EndsWith($"\"meta\":{{{Date}}}}}", text);
    }

    [Fact]
    public void Paginado_sem_cabecalhos_e_com_corpo_ilegivel_vira_500_fora_do_contrato()
    {
        var response = ProductResponseTranslator.Translate(Product(200, "<html>"), Request(Route(paginated: true), "", new PageRequest(1, 25)));

        Assert.Equal((500, "product_contract_violation", false, (PageRequest?)null), (response.StatusCode, response.Outcome, response.KeepProductHeaders, response.Effective));
        Assert.Equal(("body_not_json", "O corpo do produto não é um objeto nem uma lista JSON."), (response.ViolationReason, response.Problem));
        Assert.Equal(Error(GatewayErrors.ProductContractViolation), Text(response));
    }

    [Fact]
    public void Resposta_dentro_do_contrato_nao_tem_violacao()
    {
        var ok = ProductResponseTranslator.Translate(Product(200, "[]", headers: Pagination(25, 0, 0)), Request(Route(paginated: true), "", new PageRequest(1, 25)));
        var unavailable = ProductResponseTranslator.Translate(Product(503, ""), Request(Route()));
        var timeout = ProductResponseTranslator.Translate(Product(0, "", ProductCallStatus.Timeout), Request(Route()));

        Assert.Equal((null, null), (ok.ViolationReason, ok.Problem));
        Assert.Null(unavailable.ViolationReason);
        Assert.Null(timeout.ViolationReason);
    }

    [Fact]
    public void Corpo_que_nao_e_json_vira_500_fora_do_contrato()
    {
        var response = ProductResponseTranslator.Translate(Product(200, "<html>"), Request(Route(includeTotals: false)));

        Assert.Equal((500, "product_contract_violation", "O corpo do produto não é um objeto nem uma lista JSON."), (response.StatusCode, response.Outcome, response.Problem));
        Assert.Equal("body_not_json", response.ViolationReason);
        Assert.Equal(Error(GatewayErrors.ProductContractViolation, $"\"meta\":{{{Date}}}"), Text(response));
    }

    [Fact]
    public void Rota_de_repasse_com_200_vira_500_e_com_404_repassa_o_erro_do_produto()
    {
        var fallback = Route(pattern: "/open-banking/accounts/v2/{**resto}");
        var ok = ProductResponseTranslator.Translate(Product(200, "[]"), Request(fallback));
        var notFound = ProductResponseTranslator.Translate(Product(404, "{\"errors\":[{\"code\":\"X\",\"title\":\"t\",\"detail\":\"d\"}]}"), Request(fallback));

        Assert.Equal((500, "product_contract_violation", "Recurso respondeu 200 pela rota de repasse: falta a rota dele na tabela do gateway."), (ok.StatusCode, ok.Outcome, ok.Problem));
        Assert.Equal("route_missing", ok.ViolationReason);
        Assert.Equal((404, "business_error", null), (notFound.StatusCode, notFound.Outcome, notFound.ViolationReason));
    }

    [Theory]
    [InlineData(400)]
    [InlineData(404)]
    [InlineData(422)]
    [InlineData(499)]
    public void Erro_de_negocio_mantem_o_status_e_ganha_meta(int status)
    {
        var response = ProductResponseTranslator.Translate(Product(status, "{\"errors\":[{\"code\":\"X\",\"title\":\"t\",\"detail\":\"d\"}]}"), Request(Route()));

        Assert.Equal((status, "business_error", true, (string?)null), (response.StatusCode, response.Outcome, response.KeepProductHeaders, response.Problem));
        Assert.Equal($"{{\"errors\":[{{\"code\":\"X\",\"title\":\"t\",\"detail\":\"d\"}}],{Meta11}}}", Text(response));
    }

    [Fact]
    public void Erro_de_negocio_em_rota_sem_totais_ganha_meta_so_com_data()
    {
        var response = ProductResponseTranslator.Translate(Product(404, "{\"errors\":[{\"code\":\"X\",\"title\":\"t\",\"detail\":\"d\"}]}"), Request(Route(includeTotals: false)));

        Assert.Equal($"{{\"errors\":[{{\"code\":\"X\",\"title\":\"t\",\"detail\":\"d\"}}],\"meta\":{{{Date}}}}}", Text(response));
    }

    [Fact]
    public void Erro_4xx_sem_errors_vira_500_fora_do_contrato()
    {
        var response = ProductResponseTranslator.Translate(Product(404, "Not Found"), Request(Route()));

        Assert.Equal((500, "product_contract_violation", false, "Erro 404 do produto sem errors[] em JSON."), (response.StatusCode, response.Outcome, response.KeepProductHeaders, response.Problem));
        Assert.Equal("error_without_errors", response.ViolationReason);
    }

    [Theory]
    [InlineData(500)]
    [InlineData(502)]
    [InlineData(599)]
    public void Erro_5xx_do_produto_vira_500_produto_indisponivel(int status)
    {
        var response = ProductResponseTranslator.Translate(Product(status, "{\"errors\":[{\"code\":\"X\",\"title\":\"t\",\"detail\":\"d\"}]}"), Request(Route()));

        Assert.Equal((500, "product_unavailable", false, $"O produto respondeu {status}."), (response.StatusCode, response.Outcome, response.KeepProductHeaders, response.Problem));
        Assert.Equal(Error(GatewayErrors.ProductUnavailable), Text(response));
    }

    [Theory]
    [InlineData(100)]
    [InlineData(199)]
    [InlineData(201)]
    [InlineData(204)]
    [InlineData(301)]
    [InlineData(399)]
    public void Status_nao_previsto_vira_500_fora_do_contrato(int status)
    {
        var response = ProductResponseTranslator.Translate(Product(status, "{}"), Request(Route()));

        Assert.Equal((500, "product_contract_violation", $"Status {status} não previsto no contrato."), (response.StatusCode, response.Outcome, response.Problem));
        Assert.Equal("unexpected_status", response.ViolationReason);
    }

    [Fact]
    public void Conexao_recusada_vira_500_e_timeout_vira_504()
    {
        var unavailable = ProductResponseTranslator.Translate(Product(0, "", ProductCallStatus.Unavailable, "Connection refused"), Request(Route()));
        var timeout = ProductResponseTranslator.Translate(Product(200, "{}", ProductCallStatus.Timeout, "tempo"), Request(Route(includeTotals: false)));

        Assert.Equal((500, "product_unavailable", "Connection refused"), (unavailable.StatusCode, unavailable.Outcome, unavailable.Problem));
        Assert.Equal(Error(GatewayErrors.ProductUnavailable), Text(unavailable));
        Assert.Equal((504, "product_timeout", "tempo", false), (timeout.StatusCode, timeout.Outcome, timeout.Problem, timeout.KeepProductHeaders));
        Assert.Equal(Error(GatewayErrors.ProductTimeout, $"\"meta\":{{{Date}}}"), Text(timeout));
    }

    [Fact]
    public void Cliente_que_desistiu_nao_recebe_corpo_e_fica_registrado_como_499()
    {
        var response = ProductResponseTranslator.Translate(Product(200, "{}", ProductCallStatus.ClientAborted), Request(Route()));

        Assert.Equal((499, "client_aborted", false), (response.StatusCode, response.Outcome, response.KeepProductHeaders));
        Assert.Empty(response.Body);
    }

    [Fact]
    public void Catalogo_de_erros_do_gateway()
    {
        Assert.Equal(new Envelope.ErrorItem("NAO_ENCONTRADO", "Recurso não encontrado", "O recurso solicitado não existe ou não é ofertado."), GatewayErrors.RouteNotFound);
        Assert.Equal(new Envelope.ErrorItem("MARCA_NAO_IDENTIFICADA", "Erro interno", "Não foi possível identificar a marca da requisição."), GatewayErrors.BrandNotIdentified);
        Assert.Equal(new Envelope.ErrorItem("PRODUTO_INDISPONIVEL", "Serviço indisponível", "O serviço responsável pelo recurso está indisponível."), GatewayErrors.ProductUnavailable);
        Assert.Equal(new Envelope.ErrorItem("PRODUTO_TEMPO_ESGOTADO", "Tempo de resposta esgotado", "O serviço responsável pelo recurso não respondeu a tempo."), GatewayErrors.ProductTimeout);
        Assert.Equal(new Envelope.ErrorItem("RESPOSTA_FORA_DO_CONTRATO", "Erro interno", "A resposta do serviço responsável pelo recurso é inválida."), GatewayErrors.ProductContractViolation);
        Assert.Equal(new Envelope.ErrorItem("CLIENTE_NAO_IDENTIFICADO", "Erro interno", "Não foi possível identificar o cliente da requisição."), GatewayErrors.CustomerNotIdentified);
        Assert.Equal(new Envelope.ErrorItem("ERRO_INTERNO", "Erro interno", "Ocorreu um erro inesperado."), GatewayErrors.Unexpected);
        Assert.Equal(new Envelope.ErrorItem("PARAMETRO_PAGINACAO_INVALIDO", "Parâmetro de paginação inválido", "x"), GatewayErrors.InvalidPagination("x"));
        Assert.Equal(new Envelope.ErrorItem("PARAMETRO_INVALIDO", "Parâmetro inválido", "y"), GatewayErrors.InvalidParameter("y"));
    }
}
