using Microsoft.AspNetCore.Http.HttpResults;
using OpenFinance.Product.Api.Contrato.Formatting;

namespace OpenFinance.Product.Api.Contrato.Errors;

/// <summary>
/// Converte qualquer exceção das rotas do Open Finance em resposta no formato errors[] (sem meta).
/// Fica no grupo de rotas da família; não interfere no tratamento de erros do template base.
/// </summary>
public sealed class ErrorHandlingFilter(ILogger<ErrorHandlingFilter> logger) : IEndpointFilter
{
    public const string UnexpectedDetail = "Erro inesperado ao processar a requisição.";
    public const string NotImplementedDetail = "Funcionalidade ainda não implementada pela fonte de dados do produto.";

    public async ValueTask<object?> InvokeAsync(EndpointFilterInvocationContext context, EndpointFilterDelegate next)
    {
        var http = context.HttpContext;
        try
        {
            return await next(context);
        }
        catch (OpenFinanceException ex)
        {
            if (ex.StatusCode >= OpenFinanceStatusCodes.InternalServerError)
            {
                logger.LogError(ex, "Erro {Code} ao processar {Path}", ex.Code, http.Request.Path);
            }
            else
            {
                logger.LogInformation("Requisição recusada com {Status} {Code}: {Detail}", ex.StatusCode, ex.Code, ex.Detail);
            }

            return Error(ex.StatusCode, ex.Code, ex.Title, ex.Detail);
        }
        catch (OperationCanceledException) when (http.RequestAborted.IsCancellationRequested)
        {
            throw; // quem chamou desistiu; não há para quem responder
        }
        catch (NotImplementedException ex)
        {
            logger.LogError(ex, "Fonte de dados do produto ainda não implementada em {Path}", http.Request.Path);
            return Error(OpenFinanceStatusCodes.InternalServerError, ErrorCodes.InternalError, "Erro interno", NotImplementedDetail);
        }
        catch (Exception ex)
        {
            logger.LogError(ex, "Erro inesperado em {Path}", http.Request.Path);
            return Error(OpenFinanceStatusCodes.InternalServerError, ErrorCodes.InternalError, "Erro interno", UnexpectedDetail);
        }
    }

    /// <summary>Resposta de erro no formato do contrato com o gateway.</summary>
    public static JsonHttpResult<ErrorResponse> Error(int statusCode, string code, string title, string detail) =>
        TypedResults.Json(
            ErrorResponse.Create(code, title, detail),
            OpenFinanceJson.Options,
            OpenFinanceJson.ErrorContentType,
            statusCode);
}
