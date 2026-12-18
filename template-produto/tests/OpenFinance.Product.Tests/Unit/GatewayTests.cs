using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Testing;
using OpenFinance.Product.Api.Contrato.Errors;
using OpenFinance.Product.Api.Contrato.Gateway;

namespace OpenFinance.Product.Tests.Unit;

public sealed class GatewayTests
{
    private static HttpRequest Request(params (string Name, string Value)[] headers)
    {
        var http = new DefaultHttpContext();
        foreach (var (name, value) in headers)
        {
            http.Request.Headers.Append(name, value);
        }

        return http.Request;
    }

    [Fact]
    public void Nomes_dos_cabecalhos_sao_os_do_contrato()
    {
        Assert.Equal("x-fapi-interaction-id", GatewayHeaders.InteractionId);
        Assert.Equal("customerCode", GatewayHeaders.CustomerCode);
        Assert.Equal("x-brand", GatewayHeaders.Brand);
    }

    [Fact]
    public void Le_cliente_marca_e_interaction_id()
    {
        var context = GatewayContext.Read(Request(
            ("customerCode", " cliente-1 "),
            ("x-brand", " dream-bank "),
            ("x-fapi-interaction-id", "abc-123")));

        Assert.Equal(new GatewayContext("cliente-1", "dream-bank", "abc-123"), context);
    }

    [Fact]
    public void Cabecalhos_opcionais_ausentes_ficam_nulos()
    {
        var context = GatewayContext.Read(Request(("customerCode", "cliente-1"), ("x-brand", "  ")));

        Assert.Null(context.Brand);
        Assert.Null(context.InteractionId);
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("   ")]
    public void Sem_cliente_e_falha_interna_500(string? customerId)
    {
        var request = customerId is null ? Request() : Request(("customerCode", customerId));
        var error = Assert.Throws<GatewayContractException>(() => GatewayContext.Read(request));
        Assert.Equal(500, error.StatusCode);
        Assert.Equal("O gateway não informou o cliente (cabeçalho 'customerCode').", error.Detail);
    }

    [Fact]
    public void Conta_que_o_produto_nao_conhece_e_404_de_negocio()
    {
        var error = GatewayContext.AccountNotFound();
        Assert.Equal(404, error.StatusCode);
        Assert.Equal("NAO_ENCONTRADO", error.Code);
        Assert.Equal("Conta não encontrada para o cliente.", error.Detail);
    }

    [Fact]
    public async Task Filtro_abre_escopo_de_log_com_o_interaction_id()
    {
        var logger = new FakeLogger<InteractionIdLogScopeFilter>();
        var filter = new InteractionIdLogScopeFilter(logger);
        var http = new DefaultHttpContext();
        http.Request.Headers["x-fapi-interaction-id"] = "interacao-42";

        var result = await filter.InvokeAsync(EndpointFilterInvocationContext.Create(http), _ =>
        {
            logger.LogInformation("dentro do handler");
            return ValueTask.FromResult<object?>("ok");
        });

        Assert.Equal("ok", result);
        var scope = Assert.Single(logger.LatestRecord.Scopes);
        var values = Assert.IsAssignableFrom<IEnumerable<KeyValuePair<string, object?>>>(scope);
        Assert.Equal(new KeyValuePair<string, object?>("FapiInteractionId", "interacao-42"), Assert.Single(values));
    }

    [Fact]
    public async Task Filtro_de_escopo_nao_falha_sem_o_cabecalho()
    {
        var filter = new InteractionIdLogScopeFilter(new FakeLogger<InteractionIdLogScopeFilter>());
        Assert.Equal("ok", await filter.InvokeAsync(EndpointFilterInvocationContext.Create(new DefaultHttpContext()), _ => ValueTask.FromResult<object?>("ok")));
    }

    [Fact]
    public void Contexto_e_lido_uma_vez_por_requisicao()
    {
        var http = new DefaultHttpContext();
        Assert.Throws<GatewayContractException>(() => http.GetGatewayContext());

        http.Request.Headers["customerCode"] = "cliente-1";
        var first = http.GetGatewayContext();
        http.Request.Headers["customerCode"] = "cliente-2";

        Assert.Equal("cliente-1", first.CustomerId);
        Assert.Same(first, http.GetGatewayContext());
    }

    [Fact]
    public void Marca_e_resolvida_pelo_slug_sem_diferenciar_maiusculas()
    {
        var brands = new BrandsOptions { ["dream-bank"] = new Brand { Name = "Dream Bank", CompanyCnpj = "11222333000181" } };

        Assert.Equal("Dream Bank", brands.Resolve("DREAM-BANK").Name);
        Assert.True(brands.IsValid());
        Assert.True(new BrandsOptions().IsValid());
    }

    [Fact]
    public void Marca_ausente_ou_desconhecida_e_erro_nunca_um_nome_padrao()
    {
        var brands = new BrandsOptions { ["dream-bank"] = new Brand { Name = "Dream Bank", CompanyCnpj = "11222333000181" } };

        var missing = Assert.Throws<GatewayContractException>(() => brands.Resolve(null));
        Assert.Equal("O gateway não informou a marca (cabeçalho 'x-brand').", missing.Detail);
        var unknown = Assert.Throws<GatewayContractException>(() => brands.Resolve("outra"));
        Assert.Equal("Marca 'outra' sem configuração em OpenFinance:Brands.", unknown.Detail);
        Assert.Equal(500, unknown.StatusCode);
    }

    [Theory]
    [InlineData(null, "11222333000181")]
    [InlineData(" ", "11222333000181")]
    [InlineData("Dream Bank", null)]
    [InlineData("Dream Bank", "1122233300018")]
    [InlineData("Dream Bank", "112223330001811")]
    [InlineData("Dream Bank", "1122233300018X")]
    public void Marca_incompleta_e_configuracao_invalida(string? name, string? cnpj)
    {
        var brands = new BrandsOptions
        {
            ["boa"] = new Brand { Name = "Dream Bank", CompanyCnpj = "11222333000181" },
            ["ruim"] = new Brand { Name = name, CompanyCnpj = cnpj },
        };
        Assert.False(brands.IsValid());
    }

    [Fact]
    public void Nome_da_marca_tem_no_maximo_80_caracteres()
    {
        Assert.True(new BrandsOptions { ["a"] = new Brand { Name = new string('n', 80), CompanyCnpj = "11222333000181" } }.IsValid());
        Assert.False(new BrandsOptions { ["a"] = new Brand { Name = new string('n', 81), CompanyCnpj = "11222333000181" } }.IsValid());
    }

    [Fact]
    public void Recurso_e_ofertado_ate_a_configuracao_dizer_que_nao()
    {
        var resources = new ResourcesOptions();
        Assert.True(resources.IsOffered("overdraft-limits"));

        resources["overdraft-limits"] = new ResourceOptions { Offered = false };
        resources["balances"] = new ResourceOptions();
        Assert.False(resources.IsOffered("overdraft-limits"));
        Assert.False(resources.IsOffered("OVERDRAFT-LIMITS"));
        Assert.True(resources.IsOffered("balances"));
        Assert.True(resources.IsOffered("transactions"));
    }

    [Fact]
    public async Task Filtro_de_recurso_nao_ofertado_responde_404_de_negocio()
    {
        var resources = new ResourcesOptions { ["overdraft-limits"] = new ResourceOptions { Offered = false } };
        var context = EndpointFilterInvocationContext.Create(new DefaultHttpContext());

        var error = Assert.Throws<OpenFinanceException>(() =>
            new ResourceOfferedFilter("overdraft-limits", resources).InvokeAsync(context, _ => ValueTask.FromResult<object?>("ok")));
        Assert.Equal(404, error.StatusCode);
        Assert.Equal("NAO_ENCONTRADO", error.Code);
        Assert.Equal("Recurso não ofertado por esta instituição.", error.Detail);

        Assert.Equal("ok", await new ResourceOfferedFilter("balances", resources).InvokeAsync(context, _ => ValueTask.FromResult<object?>("ok")));
    }
}
