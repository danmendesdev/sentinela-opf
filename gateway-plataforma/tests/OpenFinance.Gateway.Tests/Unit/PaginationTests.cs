using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.WebUtilities;
using OpenFinance.Gateway.Pagination;

namespace OpenFinance.Gateway.Tests.Unit;

public class PaginationTests
{
    private const string PageDetail = "O parâmetro page deve ser um número inteiro maior ou igual a 1.";
    private const string SizeDetail = "O parâmetro page-size deve ser um número inteiro entre 1 e 1000.";
    private const string TooLargeDetail = "O parâmetro page-size não pode ser maior que 1000.";

    private static IQueryCollection Query(string query) => new QueryCollection(QueryHelpers.ParseQuery(query));

    [Theory]
    [InlineData("", 1, 25)]
    [InlineData("?page=3", 3, 25)]
    [InlineData("?page-size=1", 1, 1)]
    [InlineData("?page=1&page-size=1000", 1, 1000)]
    [InlineData("?page=2147483647&page-size=25", 2147483647, 25)]
    [InlineData("?page=007&page-size=010", 7, 10)]
    public void Pagina_valida_usa_o_recebido_ou_os_padroes_do_yaml(string query, int page, int pageSize)
    {
        var result = PaginationValidator.Validate(Query(query));

        Assert.True(result.IsValid);
        Assert.Equal(new PageRequest(page, pageSize), result.Page);
        Assert.Equal(200, result.StatusCode);
        Assert.Null(result.Detail);
    }

    [Theory]
    [InlineData("?page=0", 400, PageDetail)]
    [InlineData("?page=-1", 400, PageDetail)]
    [InlineData("?page=", 400, PageDetail)]
    [InlineData("?page=abc", 400, PageDetail)]
    [InlineData("?page=1.5", 400, PageDetail)]
    [InlineData("?page=%201", 400, PageDetail)]
    [InlineData("?page=1&page=2", 400, PageDetail)]
    [InlineData("?page=2147483648", 400, PageDetail)]
    [InlineData("?page=99999999999999999999999", 400, PageDetail)]
    [InlineData("?page-size=0", 400, SizeDetail)]
    [InlineData("?page-size=-10", 400, SizeDetail)]
    [InlineData("?page-size=", 400, SizeDetail)]
    [InlineData("?page-size=dez", 400, SizeDetail)]
    [InlineData("?page-size=10&page-size=20", 400, SizeDetail)]
    [InlineData("?page-size=1001", 422, TooLargeDetail)]
    [InlineData("?page-size=2147483648", 422, TooLargeDetail)]
    [InlineData("?page-size=99999999999999999999999", 422, TooLargeDetail)]
    [InlineData("?page=0&page-size=1001", 400, PageDetail)]
    public void Pagina_invalida_e_recusada_com_status_e_detalhe(string query, int status, string detail)
    {
        var result = PaginationValidator.Validate(Query(query));

        Assert.False(result.IsValid);
        Assert.Null(result.Page);
        Assert.Equal(status, result.StatusCode);
        Assert.Equal(detail, result.Detail);
    }

    [Fact]
    public void Constantes_da_regra_do_open()
    {
        Assert.Equal((1, 25, 1000), (PaginationValidator.DefaultPage, PaginationValidator.DefaultPageSize, PaginationValidator.MaxPageSize));
        Assert.Equal((400, 422), (PaginationValidator.InvalidStatus, PaginationValidator.PageSizeTooLargeStatus));
    }

    private static HeaderDictionary Headers(string? pageSize, string? totalRecords, string? totalPages)
    {
        var headers = new HeaderDictionary();
        if (pageSize is not null) headers["x-pagination-page-size"] = pageSize;
        if (totalRecords is not null) headers["x-pagination-total-records"] = totalRecords;
        if (totalPages is not null) headers["x-pagination-total-pages"] = totalPages;
        return headers;
    }

    [Theory]
    [InlineData("25", "0", "0", 25, 25, 0, 0)]
    [InlineData("800", "2000", "3", 1000, 800, 2000, 3)]
    [InlineData("1", "1", "1", 1, 1, 1, 1)]
    public void Cabecalhos_de_paginacao_do_produto_sao_lidos(string pageSize, string totalRecords, string totalPages, int requested, int size, int records, int pages)
    {
        Assert.True(ProductPagination.TryRead(Headers(pageSize, totalRecords, totalPages), requested, out var pagination, out var reason, out var problem));
        Assert.Equal(new ProductPagination(size, records, pages), pagination);
        Assert.Null(reason);
        Assert.Null(problem);
    }

    [Theory]
    [InlineData(null, "1", "1", "pagination_headers_missing", "Cabeçalho x-pagination-page-size ausente em endpoint paginado.")]
    [InlineData("25", null, "1", "pagination_headers_missing", "Cabeçalho x-pagination-total-records ausente em endpoint paginado.")]
    [InlineData("25", "1", null, "pagination_headers_missing", "Cabeçalho x-pagination-total-pages ausente em endpoint paginado.")]
    [InlineData("25", "-1", "1", "pagination_headers_invalid", "Cabeçalho x-pagination-total-records não é um inteiro não negativo: '-1'.")]
    [InlineData("25", "1", "1.0", "pagination_headers_invalid", "Cabeçalho x-pagination-total-pages não é um inteiro não negativo: '1.0'.")]
    [InlineData("vinte", "1", "1", "pagination_headers_invalid", "Cabeçalho x-pagination-page-size não é um inteiro não negativo: 'vinte'.")]
    [InlineData("0", "1", "1", "pagination_headers_invalid", "x-pagination-page-size=0 fora do intervalo de 1 até o page-size pedido (25).")]
    [InlineData("26", "1", "1", "pagination_headers_invalid", "x-pagination-page-size=26 fora do intervalo de 1 até o page-size pedido (25).")]
    public void Cabecalho_de_paginacao_ausente_ou_invalido_falha_com_motivo_e_problema(string? pageSize, string? totalRecords, string? totalPages, string expectedReason, string expected)
    {
        Assert.False(ProductPagination.TryRead(Headers(pageSize, totalRecords, totalPages), 25, out var pagination, out var reason, out var problem));
        Assert.Null(pagination);
        Assert.Equal((expectedReason, expected), (reason, problem));
    }

    [Theory]
    [InlineData("true", true)]
    [InlineData("True", true)]
    [InlineData("false", false)]
    [InlineData("FALSE", false)]
    public void Has_next_aceita_so_true_ou_false(string value, bool expected)
    {
        Assert.True(ProductPagination.TryReadHasNext(new HeaderDictionary { ["x-pagination-has-next"] = value }, out var hasNext, out var reason, out var problem));
        Assert.Equal((expected, null, null), (hasNext, reason, problem));
    }

    [Theory]
    [InlineData(null, "pagination_headers_missing", "Cabeçalho x-pagination-has-next ausente em endpoint paginado.")]
    [InlineData("", "pagination_headers_missing", "Cabeçalho x-pagination-has-next ausente em endpoint paginado.")]
    [InlineData("1", "pagination_headers_invalid", "Cabeçalho x-pagination-has-next não é true nem false: '1'.")]
    [InlineData("sim", "pagination_headers_invalid", "Cabeçalho x-pagination-has-next não é true nem false: 'sim'.")]
    public void Has_next_ausente_ou_invalido_falha_e_nunca_vira_true(string? value, string expectedReason, string expectedProblem)
    {
        var headers = new HeaderDictionary();
        if (value is not null)
        {
            headers["x-pagination-has-next"] = value;
        }

        Assert.False(ProductPagination.TryReadHasNext(headers, out var hasNext, out var reason, out var problem));
        Assert.Equal((false, expectedReason, expectedProblem), (hasNext, reason, problem));
    }

    [Theory]
    [InlineData("25", 25, true, 25, null, null)]
    [InlineData("1", 1000, true, 1, null, null)]
    [InlineData("800", 1000, true, 800, null, null)]
    [InlineData(null, 25, false, 0, "pagination_headers_missing", "Cabeçalho x-pagination-page-size ausente em endpoint paginado.")]
    [InlineData("x", 25, false, 0, "pagination_headers_invalid", "Cabeçalho x-pagination-page-size não é um inteiro não negativo: 'x'.")]
    [InlineData("0", 25, false, 0, "pagination_headers_invalid", "x-pagination-page-size=0 fora do intervalo de 1 até o page-size pedido (25).")]
    [InlineData("26", 25, false, 26, "pagination_headers_invalid", "x-pagination-page-size=26 fora do intervalo de 1 até o page-size pedido (25).")]
    public void Page_size_sozinho_segue_as_mesmas_regras(string? value, int requested, bool ok, int expected, string? expectedReason, string? expectedProblem)
    {
        Assert.Equal(ok, ProductPagination.TryReadPageSize(Headers(value, null, null), requested, out var pageSize, out var reason, out var problem));
        Assert.Equal((expected, expectedReason, expectedProblem), (pageSize, reason, problem));
    }

    // "Agora" é 02:00 UTC do dia 19, ou seja, 23:00 do dia 18 em Brasília: D-6 é 12/12.
    private static readonly DateTimeOffset Now = new(2026, 12, 19, 2, 0, 0, TimeSpan.Zero);

    [Theory]
    [InlineData("")]
    [InlineData("?fromBookingDate=2026-12-12&toBookingDate=2026-12-18")]
    [InlineData("?fromBookingDate=2026-12-12")]
    [InlineData("?fromBookingDate=2027-02-06&toBookingDate=2027-05-17")]
    [InlineData("?fromBookingDate=11/12/2026")]
    [InlineData("?fromBookingDate=ontem&toBookingDate=")]
    public void Periodo_dentro_da_janela_futuro_ou_ilegivel_nao_e_barrado(string query) =>
        Assert.Null(BookingPeriodValidator.Validate(Query(query), 6, Now));

    [Theory]
    [InlineData("?fromBookingDate=2026-12-11&toBookingDate=2026-12-18", "fromBookingDate")]
    [InlineData("?fromBookingDate=2026-11-18&toBookingDate=2026-11-28", "fromBookingDate")]
    [InlineData("?toBookingDate=2026-12-11", "toBookingDate")]
    [InlineData("?fromBookingDate=2026-12-18&toBookingDate=2020-01-01", "toBookingDate")]
    public void Periodo_anterior_a_d_menos_6_e_recusado(string query, string parameter) =>
        Assert.Equal($"O parâmetro {parameter} não pode ser anterior a 2026-12-12 (D-6).", BookingPeriodValidator.Validate(Query(query), 6, Now));

    [Fact]
    public void Janela_usa_a_data_de_brasilia_e_o_numero_de_dias_configurado()
    {
        var afterMidnightInBrasilia = new DateTimeOffset(2026, 12, 19, 3, 0, 0, TimeSpan.Zero);

        Assert.Null(BookingPeriodValidator.Validate(Query("?fromBookingDate=2026-12-13"), 6, afterMidnightInBrasilia));
        Assert.Equal(
            "O parâmetro fromBookingDate não pode ser anterior a 2026-12-13 (D-6).",
            BookingPeriodValidator.Validate(Query("?fromBookingDate=2026-12-12"), 6, afterMidnightInBrasilia));
        Assert.Equal(
            "O parâmetro fromBookingDate não pode ser anterior a 2026-12-18 (D-0).",
            BookingPeriodValidator.Validate(Query("?fromBookingDate=2026-12-17"), 0, Now));
        Assert.Equal(TimeSpan.FromHours(-3), BookingPeriodValidator.BrasiliaOffset);
    }
}
