using System.Text.Json;
using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Testing;
using OpenFinance.Product.Api.Contrato.Errors;
using OpenFinance.Product.Api.Contrato.Formatting;

namespace OpenFinance.Product.Tests.Unit;

public sealed class ErrorsTests
{
    [Fact]
    public void Corpo_de_erro_tem_so_errors_sem_meta()
    {
        var json = JsonSerializer.Serialize(ErrorResponse.Create("COD", "Título", "Detalhe"), OpenFinanceJson.Options);
        Assert.Equal("""{"errors":[{"code":"COD","title":"T\u00EDtulo","detail":"Detalhe"}]}""", json);
    }

    [Fact]
    public void Textos_sao_cortados_nos_limites_da_spec()
    {
        var error = ErrorResponse.Create(new string('c', 256), new string('t', 256), new string('d', 2049)).Errors.Single();
        Assert.Equal(255, error.Code.Length);
        Assert.Equal(255, error.Title.Length);
        Assert.Equal(2048, error.Detail.Length);

        var exact = ErrorResponse.Create(new string('c', 255), new string('t', 255), new string('d', 2048)).Errors.Single();
        Assert.Equal(255, exact.Code.Length);
        Assert.Equal(2048, exact.Detail.Length);
    }

    [Fact]
    public void Atalhos_de_erro_tem_status_e_codigo_certos()
    {
        AssertError(OpenFinanceErrors.InvalidParameter("d"), 400, "PARAMETRO_INVALIDO", "Parâmetro inválido", "d");
        AssertError(OpenFinanceErrors.MissingParameter("d"), 400, "PARAMETRO_NAO_INFORMADO", "Parâmetro não informado", "d");
        AssertError(OpenFinanceErrors.Unprocessable("X", "T", "d"), 422, "X", "T", "d");
        AssertError(OpenFinanceErrors.NotFound("d"), 404, "NAO_ENCONTRADO", "Recurso não encontrado", "d");
        AssertError(OpenFinanceErrors.SiteIsOverloaded(), 529, "SITE_IS_OVERLOADED", "Serviço sobrecarregado",
            "O serviço está sobrecarregado. Tente novamente mais tarde.");
        AssertError(new GatewayContractException("d"), 500, "INTERNAL_SERVER_ERROR", "Erro interno", "d");
    }

    [Fact]
    public void Dado_ausente_do_produto_vira_500_citando_so_o_campo()
    {
        var missing = ProductDataException.Missing("availableAmount");
        AssertError(missing, 500, "INTERNAL_SERVER_ERROR", "Erro interno",
            "A fonte de dados do produto não informou um valor válido para 'availableAmount': campo obrigatório ausente.");
        Assert.Equal("availableAmount", missing.Field);

        var invalid = ProductDataException.Invalid("number", "deve ter 8 dígitos");
        Assert.Equal("A fonte de dados do produto não informou um valor válido para 'number': deve ter 8 dígitos.", invalid.Detail);
    }

    [Fact]
    public async Task Filtro_converte_erro_de_negocio_e_registra_como_informacao()
    {
        var (result, logs) = await RunAsync(() => throw OpenFinanceErrors.NotFound("Conta não encontrada."));

        Assert.Equal(404, result.StatusCode);
        Assert.Equal("application/json; charset=utf-8", result.ContentType);
        Assert.Equal(new ErrorItem("NAO_ENCONTRADO", "Recurso não encontrado", "Conta não encontrada."), result.Value!.Errors.Single());
        Assert.Equal(LogLevel.Information, logs.Single().Level);
        Assert.Contains("404", logs.Single().Message);
    }

    [Fact]
    public async Task Filtro_registra_erro_500_como_erro()
    {
        var (result, logs) = await RunAsync(() => throw ProductDataException.Missing("x"));

        Assert.Equal(500, result.StatusCode);
        Assert.Equal(LogLevel.Error, logs.Single().Level);
        Assert.IsType<ProductDataException>(logs.Single().Exception);
    }

    [Fact]
    public async Task Filtro_converte_stub_nao_implementado_em_500_sem_vazar_detalhe()
    {
        var (result, logs) = await RunAsync(() => throw new NotImplementedException("TODO interno"));

        Assert.Equal(500, result.StatusCode);
        Assert.Equal(new ErrorItem("INTERNAL_SERVER_ERROR", "Erro interno", ErrorHandlingFilter.NotImplementedDetail), result.Value!.Errors.Single());
        Assert.Equal(LogLevel.Error, logs.Single().Level);
    }

    [Fact]
    public async Task Filtro_converte_erro_inesperado_em_500_sem_vazar_a_mensagem()
    {
        var (result, logs) = await RunAsync(() => throw new InvalidOperationException("segredo do banco de dados"));

        Assert.Equal(500, result.StatusCode);
        var error = result.Value!.Errors.Single();
        Assert.Equal("INTERNAL_SERVER_ERROR", error.Code);
        Assert.Equal(ErrorHandlingFilter.UnexpectedDetail, error.Detail);
        Assert.DoesNotContain("segredo", JsonSerializer.Serialize(result.Value));
        Assert.Equal(LogLevel.Error, logs.Single().Level);
    }

    [Fact]
    public async Task Filtro_deixa_passar_o_resultado_de_sucesso()
    {
        var filter = new ErrorHandlingFilter(new FakeLogger<ErrorHandlingFilter>());
        var context = EndpointFilterInvocationContext.Create(new DefaultHttpContext());
        Assert.Equal("ok", await filter.InvokeAsync(context, _ => ValueTask.FromResult<object?>("ok")));
    }

    [Fact]
    public async Task Filtro_propaga_cancelamento_de_quem_chamou_e_converte_os_demais()
    {
        var filter = new ErrorHandlingFilter(new FakeLogger<ErrorHandlingFilter>());
        using var aborted = new CancellationTokenSource();
        await aborted.CancelAsync();
        var http = new DefaultHttpContext { RequestAborted = aborted.Token };
        await Assert.ThrowsAsync<OperationCanceledException>(async () =>
            await filter.InvokeAsync(EndpointFilterInvocationContext.Create(http), _ => throw new OperationCanceledException()));

        // Cancelamento interno (ex.: timeout do banco), com quem chamou ainda esperando: vira 500.
        var (result, _) = await RunAsync(() => throw new OperationCanceledException());
        Assert.Equal(500, result.StatusCode);
    }

    private static async Task<(Microsoft.AspNetCore.Http.HttpResults.JsonHttpResult<ErrorResponse> Result, IReadOnlyList<FakeLogRecord> Logs)> RunAsync(Func<object?> handler)
    {
        var logger = new FakeLogger<ErrorHandlingFilter>();
        var filter = new ErrorHandlingFilter(logger);
        var context = EndpointFilterInvocationContext.Create(new DefaultHttpContext());
        var result = await filter.InvokeAsync(context, _ => ValueTask.FromResult(handler()));
        return (Assert.IsType<Microsoft.AspNetCore.Http.HttpResults.JsonHttpResult<ErrorResponse>>(result), logger.Collector.GetSnapshot());
    }

    private static void AssertError(OpenFinanceException exception, int status, string code, string title, string detail)
    {
        Assert.Equal(status, exception.StatusCode);
        Assert.Equal(code, exception.Code);
        Assert.Equal(title, exception.Title);
        Assert.Equal(detail, exception.Detail);
    }
}
