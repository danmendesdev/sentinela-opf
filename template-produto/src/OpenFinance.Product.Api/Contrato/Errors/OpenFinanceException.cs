namespace OpenFinance.Product.Api.Contrato.Errors;

/// <summary>
/// Erro que vira resposta no formato errors[]. Lance de qualquer ponto do fluxo da requisição
/// (inclusive de dentro da fonte de dados do Produto): o <see cref="ErrorHandlingFilter"/>
/// converte no status e no corpo certos.
/// </summary>
public class OpenFinanceException(int statusCode, string code, string title, string detail)
    : Exception(detail)
{
    public int StatusCode { get; } = statusCode;

    public string Code { get; } = code;

    public string Title { get; } = title;

    public string Detail => Message;
}

/// <summary>
/// O produto não informou um dado obrigatório, ou informou fora do formato da especificação.
/// Regra da plataforma: ausência nunca vira valor bom. A API responde 500 em vez de inventar.
/// O detalhe cita só o nome do campo, nunca o valor (o valor pode ser dado pessoal).
/// </summary>
public sealed class ProductDataException(string field, string reason)
    : OpenFinanceException(
        OpenFinanceStatusCodes.InternalServerError,
        ErrorCodes.InternalError,
        "Erro interno",
        $"A fonte de dados do produto não informou um valor válido para '{field}': {reason}.")
{
    public string Field { get; } = field;

    public static ProductDataException Missing(string field) => new(field, "campo obrigatório ausente");

    public static ProductDataException Invalid(string field, string reason) => new(field, reason);
}

/// <summary>
/// A requisição chegou sem algo que o gateway deveria ter mandado (ex.: customerCode), ou a
/// configuração da camada não cobre o que chegou (ex.: marca desconhecida). É falha interna: 500.
/// </summary>
public sealed class GatewayContractException(string detail)
    : OpenFinanceException(OpenFinanceStatusCodes.InternalServerError, ErrorCodes.InternalError, "Erro interno", detail);

/// <summary>Atalhos para os erros de negócio mais comuns.</summary>
public static class OpenFinanceErrors
{
    public static OpenFinanceException InvalidParameter(string detail) =>
        new(OpenFinanceStatusCodes.BadRequest, ErrorCodes.InvalidParameter, "Parâmetro inválido", detail);

    public static OpenFinanceException MissingParameter(string detail) =>
        new(OpenFinanceStatusCodes.BadRequest, ErrorCodes.MissingParameter, "Parâmetro não informado", detail);

    public static OpenFinanceException Unprocessable(string code, string title, string detail) =>
        new(OpenFinanceStatusCodes.UnprocessableEntity, code, title, detail);

    public static OpenFinanceException NotFound(string detail) =>
        new(OpenFinanceStatusCodes.NotFound, ErrorCodes.NotFound, "Recurso não encontrado", detail);

    /// <summary>
    /// Lance quando o sistema do produto estiver saturado (circuito aberto, fila cheia).
    /// A API responde 529, como a especificação prevê.
    /// </summary>
    public static OpenFinanceException SiteIsOverloaded(string detail = "O serviço está sobrecarregado. Tente novamente mais tarde.") =>
        new(OpenFinanceStatusCodes.SiteIsOverloaded, ErrorCodes.SiteIsOverloaded, "Serviço sobrecarregado", detail);
}
