using System.Text;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.WebUtilities;
using OpenFinance.Gateway.Envelope;
using OpenFinance.Gateway.Pagination;

namespace OpenFinance.Gateway.Tests.Unit;

public class EnvelopeTests
{
    private const string Url = "https://api.dreambank.example";
    private const string Path = "/open-banking/accounts/v2/accounts";
    private static readonly DateTimeOffset Now = new(2026, 12, 18, 23, 59, 59, 999, TimeSpan.FromHours(-3));

    private static IQueryCollection Query(string query) => new QueryCollection(QueryHelpers.ParseQuery(query));

    private static Links Paginated(int page, int pageSize, int totalPages, string query = "") =>
        LinksBuilder.Paginated(Url, Path, Query(query), new PageRequest(page, pageSize), totalPages);

    private static string At(int page, int pageSize = 25) => $"{Url}{Path}?page={page}&page-size={pageSize}";

    [Fact]
    public void Primeira_pagina_tem_self_next_e_last() =>
        Assert.Equal(new Links(At(1), null, null, At(2), At(3)), Paginated(1, 25, 3));

    [Fact]
    public void Pagina_do_meio_tem_todos_os_links() =>
        Assert.Equal(new Links(At(2), At(1), At(1), At(3), At(4)), Paginated(2, 25, 4));

    [Fact]
    public void Ultima_pagina_tem_self_first_e_prev() =>
        Assert.Equal(new Links(At(3), At(1), At(2), null, null), Paginated(3, 25, 3));

    [Theory]
    [InlineData(1)]
    [InlineData(0)]
    public void Pagina_unica_ou_lista_vazia_tem_so_o_self(int totalPages) =>
        Assert.Equal(new Links(At(1)), Paginated(1, 25, totalPages));

    [Fact]
    public void Page_size_efetivo_menor_que_o_pedido_aparece_em_todos_os_links() =>
        Assert.Equal(
            new Links(At(2, 800), At(1, 800), At(1, 800), At(3, 800), At(3, 800)),
            Paginated(2, 800, 3, query: "?page=2&page-size=1000"));

    [Fact]
    public void Rota_sem_totais_tem_next_so_quando_o_produto_diz_que_ha_proxima_e_nunca_last()
    {
        Assert.Equal(new Links(At(1), null, null, At(2), null), LinksBuilder.WithoutTotals(Url, Path, Query(""), new PageRequest(1, 25), hasNext: true));
        Assert.Equal(new Links(At(1)), LinksBuilder.WithoutTotals(Url, Path, Query(""), new PageRequest(1, 25), hasNext: false));
        Assert.Equal(new Links(At(3, 800), At(1, 800), At(2, 800), At(4, 800), null), LinksBuilder.WithoutTotals(Url, Path, Query("?page-size=1000"), new PageRequest(3, 800), hasNext: true));
        Assert.Equal(new Links(At(2), At(1), At(1), null, null), LinksBuilder.WithoutTotals(Url, Path, Query(""), new PageRequest(2, 25), hasNext: false));
    }

    [Fact]
    public void Demais_parametros_ficam_na_ordem_recebida_com_escape_e_a_pagina_vai_no_fim() =>
        Assert.Equal(
            "?fromBookingDate=2026-01-01&nome=a%20b%26c&vazio=&PAGE-SIZE-X=1&page=7&page-size=50",
            LinksBuilder.QueryFor(Query("?page=2&fromBookingDate=2026-01-01&Page-Size=10&nome=a%20b%26c&vazio=&PAGE-SIZE-X=1&PAGE=9"), new PageRequest(7, 50)));

    [Fact]
    public void Recurso_unico_tem_so_o_self_com_a_query_como_chegou()
    {
        Assert.Equal(new Links($"{Url}{Path}/abc"), LinksBuilder.Single(Url, $"{Path}/abc", QueryString.Empty));
        Assert.Equal(new Links($"{Url}{Path}/abc?x=1&y=2"), LinksBuilder.Single(Url, $"{Path}/abc", new QueryString("?x=1&y=2")));
    }

    [Fact]
    public void Meta_escreve_request_date_time_em_utc_sem_fracao()
    {
        Assert.Equal("2026-12-19T02:59:59Z", new Meta(Now).RequestDateTimeText);
        Assert.Equal(new Meta(Now, 1, 1), Meta.Single(Now, includeTotals: true));
        Assert.Equal(new Meta(Now), Meta.Single(Now, includeTotals: false));
        Assert.Equal(new Meta(Now, 1, 1), Meta.ForError(Now, includeTotals: true));
        Assert.Equal(new Meta(Now), Meta.ForError(Now, includeTotals: false));
    }

    [Fact]
    public void Envelope_de_sucesso_envolve_o_corpo_em_data_sem_alterar_e_omite_links_ausentes()
    {
        var data = Encoding.UTF8.GetBytes("""[ {"a":"é&<>",  "b":1.50} ]""");
        var body = EnvelopeWriter.Success(data, new Links("https://x/y?a=1&b=2", Next: "https://x/y?page=2"), new Meta(Now, 10, 2));

        Assert.Equal(
            """{"data":[ {"a":"é&<>",  "b":1.50} ],"links":{"self":"https://x/y?a=1&b=2","next":"https://x/y?page=2"},"meta":{"totalRecords":10,"totalPages":2,"requestDateTime":"2026-12-19T02:59:59Z"}}""",
            Encoding.UTF8.GetString(body!));
    }

    [Fact]
    public void Envelope_de_sucesso_com_todos_os_links_e_meta_sem_totais()
    {
        var body = EnvelopeWriter.Success("{}"u8.ToArray(), new Links("s", "f", "p", "n", "l"), new Meta(Now));

        Assert.Equal(
            """{"data":{},"links":{"self":"s","first":"f","prev":"p","next":"n","last":"l"},"meta":{"requestDateTime":"2026-12-19T02:59:59Z"}}""",
            Encoding.UTF8.GetString(body!));
    }

    [Theory]
    [InlineData("")]
    [InlineData("nao e json")]
    [InlineData("\"texto\"")]
    [InlineData("42")]
    [InlineData("null")]
    [InlineData("true")]
    [InlineData("{\"a\":1")]
    public void Corpo_que_nao_e_objeto_nem_lista_nao_vira_envelope(string data) =>
        Assert.Null(EnvelopeWriter.Success(Encoding.UTF8.GetBytes(data), new Links("s"), new Meta(Now)));

    [Theory]
    [InlineData("[]", 0)]
    [InlineData("[1,[2,3],{\"a\":[4,5]}]", 3)]
    [InlineData("{}", 1)]
    [InlineData("{\"a\":[1,2,3]}", 1)]
    [InlineData("\"x\"", null)]
    [InlineData("7", null)]
    [InlineData("null", null)]
    [InlineData("", null)]
    [InlineData("[1,", null)]
    public void Conta_os_itens_do_corpo_do_produto(string data, int? expected) =>
        Assert.Equal(expected, EnvelopeWriter.CountItems(Encoding.UTF8.GetBytes(data)));

    [Fact]
    public void Erro_do_gateway_tem_errors_e_meta()
    {
        var body = EnvelopeWriter.Error(new ErrorItem("COD", "Título é", "Detalhe & tal"), new Meta(Now, 1, 1));

        Assert.Equal(
            """{"errors":[{"code":"COD","title":"Título é","detail":"Detalhe & tal"}],"meta":{"totalRecords":1,"totalPages":1,"requestDateTime":"2026-12-19T02:59:59Z"}}""",
            Encoding.UTF8.GetString(body));
        Assert.Equal(
            """{"errors":[{"code":"C","title":"T","detail":"D"}],"meta":{"requestDateTime":"2026-12-19T02:59:59Z"}}""",
            Encoding.UTF8.GetString(EnvelopeWriter.Error(new ErrorItem("C", "T", "D"), new Meta(Now))));
    }

    [Fact]
    public void Erro_de_negocio_mantem_errors_e_ganha_meta()
    {
        const string product = """{"errors":[{"code":"X","title":"Não é","detail":"a&b"},{"code":"Y","title":"t","detail":"d"}]}""";

        Assert.Equal(
            product[..^1] + ""","meta":{"requestDateTime":"2026-12-19T02:59:59Z"}}""",
            Encoding.UTF8.GetString(EnvelopeWriter.BusinessError(Encoding.UTF8.GetBytes(product), new Meta(Now))!));
        Assert.Equal(
            product[..^1] + ""","meta":{"totalRecords":1,"totalPages":1,"requestDateTime":"2026-12-19T02:59:59Z"}}""",
            Encoding.UTF8.GetString(EnvelopeWriter.BusinessError(Encoding.UTF8.GetBytes(product), new Meta(Now, 1, 1))!));
    }

    [Fact]
    public void Meta_so_leva_totais_quando_tem_os_dois()
    {
        const string onlyDate = ""","meta":{"requestDateTime":"2026-12-19T02:59:59Z"}}""";
        const string product = """{"errors":[{"code":"X","title":"t","detail":"d"}]}""";

        Assert.EndsWith(onlyDate, Encoding.UTF8.GetString(EnvelopeWriter.BusinessError(Encoding.UTF8.GetBytes(product), new Meta(Now, 5, null))!));
        Assert.EndsWith(onlyDate, Encoding.UTF8.GetString(EnvelopeWriter.BusinessError(Encoding.UTF8.GetBytes(product), new Meta(Now, null, 5))!));
        Assert.EndsWith(onlyDate, Encoding.UTF8.GetString(EnvelopeWriter.Error(new ErrorItem("C", "T", "D"), new Meta(Now, 5, null))));
        Assert.EndsWith(onlyDate, Encoding.UTF8.GetString(EnvelopeWriter.Error(new ErrorItem("C", "T", "D"), new Meta(Now, null, 5))));
    }

    [Theory]
    [InlineData("")]
    [InlineData("Not Found")]
    [InlineData("[]")]
    [InlineData("{}")]
    [InlineData("""{"errors":[]}""")]
    [InlineData("""{"errors":{"code":"X"}}""")]
    [InlineData("""{"errors":"X"}""")]
    [InlineData("null")]
    public void Erro_de_negocio_sem_errors_em_json_esta_fora_do_contrato(string product) =>
        Assert.Null(EnvelopeWriter.BusinessError(Encoding.UTF8.GetBytes(product), new Meta(Now)));
}
