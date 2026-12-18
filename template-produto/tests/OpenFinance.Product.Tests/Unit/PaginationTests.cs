using Microsoft.AspNetCore.Http;
using OpenFinance.Product.Api.Contrato.Errors;
using OpenFinance.Product.Api.Contrato.Pagination;

namespace OpenFinance.Product.Tests.Unit;

public sealed class PaginationTests
{
    [Fact]
    public void Sem_parametros_valem_os_padroes_do_yaml()
    {
        Assert.Equal(new PageRequest(1, 25), PageRequest.Parse(null, null));
        Assert.Equal(new PageRequest(3, 25), PageRequest.Parse("3", null));
        Assert.Equal(new PageRequest(1, 100), PageRequest.Parse(null, "100"));
    }

    [Theory]
    [InlineData("0", "10", "page")]
    [InlineData("-1", "10", "page")]
    [InlineData("abc", "10", "page")]
    [InlineData("1.5", "10", "page")]
    [InlineData("", "10", "page")]
    [InlineData(" 1", "10", "page")]
    [InlineData("1", "0", "page-size")]
    [InlineData("1", "x", "page-size")]
    [InlineData("1", "99999999999", "page-size")]
    public void Valor_que_nao_da_para_paginar_vira_400(string page, string pageSize, string parameter)
    {
        var error = Assert.Throws<OpenFinanceException>(() => PageRequest.Parse(page, pageSize));
        Assert.Equal(400, error.StatusCode);
        Assert.Equal("PARAMETRO_INVALIDO", error.Code);
        Assert.Equal($"O parâmetro '{parameter}' deve ser um número inteiro maior que zero.", error.Detail);
    }

    [Fact]
    public void Limite_operacional_reduz_so_o_pedido_que_passa_dele()
    {
        Assert.Equal(new PageRequest(2, 800), new PageRequest(2, 1000).WithLimit(800));
        Assert.Equal(new PageRequest(2, 800), new PageRequest(2, 800).WithLimit(800));
        Assert.Equal(new PageRequest(2, 801), new PageRequest(2, 801).WithLimit(1000));
        Assert.Equal(new PageRequest(2, 800), new PageRequest(2, 801).WithLimit(800));
        Assert.Equal(new PageRequest(1, 25), new PageRequest(1, 25).WithLimit(800));
    }

    [Fact]
    public void Offset_nao_estoura_com_pagina_enorme()
    {
        Assert.Equal(0, new PageRequest(1, 25).Offset);
        Assert.Equal(50, new PageRequest(3, 25).Offset);
        Assert.Equal(2147483646000L, new PageRequest(int.MaxValue, 1000).Offset);
    }

    [Fact]
    public void Sem_configuracao_o_limite_e_1000()
    {
        var options = new PaginationOptions();
        Assert.Equal(1000, options.LimitFor("transactions"));
        Assert.True(options.IsValid());

        options.OperationalLimits["transactions"] = 800;
        Assert.Equal(800, options.LimitFor("transactions"));
        Assert.Equal(800, options.LimitFor("TRANSACTIONS"));
        Assert.Equal(1000, options.LimitFor("accounts"));
    }

    [Theory]
    [InlineData(25, true)]
    [InlineData(1000, true)]
    [InlineData(24, false)]
    [InlineData(1001, false)]
    [InlineData(0, false)]
    public void Limite_configurado_fica_entre_25_e_1000(int limit, bool valid)
    {
        var options = new PaginationOptions();
        options.OperationalLimits["accounts"] = 500;
        options.OperationalLimits["transactions"] = limit;
        Assert.Equal(valid, options.IsValid());
    }

    [Theory]
    [InlineData(0, 25, 0)]
    [InlineData(-5, 25, 0)]
    [InlineData(1, 25, 1)]
    [InlineData(25, 25, 1)]
    [InlineData(26, 25, 2)]
    [InlineData(801, 800, 2)]
    [InlineData(1600, 800, 2)]
    [InlineData(int.MaxValue, 1, int.MaxValue)]
    [InlineData(int.MaxValue, 1000, 2147484)]
    public void Total_de_paginas(int totalRecords, int pageSize, int expected) =>
        Assert.Equal(expected, PageMath.TotalPages(totalRecords, pageSize));

    [Fact]
    public void Recorte_da_pagina_em_memoria()
    {
        var items = Enumerable.Range(1, 5).ToList();
        Assert.Equal([1, 2], PageMath.Slice(items, new PageRequest(1, 2)));
        Assert.Equal([3, 4], PageMath.Slice(items, new PageRequest(2, 2)));
        Assert.Equal([5], PageMath.Slice(items, new PageRequest(3, 2)));
        Assert.Empty(PageMath.Slice(items, new PageRequest(4, 2)));
        Assert.Empty(PageMath.Slice(items, new PageRequest(2, 5)));
        Assert.Empty(PageMath.Slice(items, new PageRequest(int.MaxValue, 1000)));
    }

    [Fact]
    public void Cabecalhos_de_paginacao_tem_os_nomes_do_contrato_e_valores_inteiros()
    {
        var http = new DefaultHttpContext();
        PaginationHeaders.Write(http.Response, pageSize: 800, totalRecords: 801);

        Assert.Equal("800", http.Response.Headers["x-pagination-page-size"]);
        Assert.Equal("801", http.Response.Headers["x-pagination-total-records"]);
        Assert.Equal("2", http.Response.Headers["x-pagination-total-pages"]);
        Assert.Equal("x-pagination-page-size", PaginationHeaders.PageSize);
        Assert.Equal("x-pagination-total-records", PaginationHeaders.TotalRecords);
        Assert.Equal("x-pagination-total-pages", PaginationHeaders.TotalPages);
        Assert.False(http.Response.Headers.ContainsKey("x-pagination-has-next"));
    }

    [Theory]
    [InlineData(true, "true")]
    [InlineData(false, "false")]
    public void Rota_sem_totais_manda_so_page_size_e_has_next(bool hasNext, string expected)
    {
        var http = new DefaultHttpContext();
        PaginationHeaders.WriteWithoutTotals(http.Response, pageSize: 100, hasNext);

        Assert.Equal("100", http.Response.Headers["x-pagination-page-size"]);
        Assert.Equal(expected, http.Response.Headers["x-pagination-has-next"]);
        Assert.Equal("x-pagination-has-next", PaginationHeaders.HasNext);
        Assert.False(http.Response.Headers.ContainsKey("x-pagination-total-records"));
        Assert.False(http.Response.Headers.ContainsKey("x-pagination-total-pages"));
    }
}
