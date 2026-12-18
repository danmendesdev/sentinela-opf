namespace OpenFinance.Product.Api.Contrato.Errors;

/// <summary>
/// Códigos usados no campo errors[].code das respostas de erro de negócio.
/// O YAML de Contas define o FORMATO do erro (code, title e detail, com tamanho máximo) e os
/// status possíveis de cada endpoint, mas não traz uma lista fechada de códigos.
/// PARAMETRO_INVALIDO e PARAMETRO_NAO_INFORMADO aparecem nas especificações oficiais.
/// Decidido com a Plataforma Open Finance: 404 usa NAO_ENCONTRADO e o 422 de período usa PARAMETRO_INVALIDO.
/// Os dois últimos (500 e 529) seguem "a confirmar".
/// </summary>
public static class ErrorCodes
{
    public const string InvalidParameter = "PARAMETRO_INVALIDO";
    public const string MissingParameter = "PARAMETRO_NAO_INFORMADO";

    public const string NotFound = "NAO_ENCONTRADO";

    // A confirmar com a Plataforma Open Finance.
    public const string InternalError = "INTERNAL_SERVER_ERROR";
    public const string SiteIsOverloaded = "SITE_IS_OVERLOADED";
}

/// <summary>Status HTTP usados pela camada, incluindo o 529, que não tem constante no .NET.</summary>
public static class OpenFinanceStatusCodes
{
    public const int BadRequest = 400;
    public const int NotFound = 404;
    public const int UnprocessableEntity = 422;
    public const int InternalServerError = 500;
    public const int SiteIsOverloaded = 529;
}
