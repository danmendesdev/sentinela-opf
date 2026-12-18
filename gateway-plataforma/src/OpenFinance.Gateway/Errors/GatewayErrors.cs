using OpenFinance.Gateway.Envelope;

namespace OpenFinance.Gateway.Errors;

/// <summary>
/// Erros gerados pelo próprio gateway. [validar] Os códigos e os status exatos no padrão de erros do Open.
/// O detalhe que vai ao cliente é genérico; o motivo técnico fica no log e na guarda.
/// </summary>
public static class GatewayErrors
{
    public static readonly ErrorItem RouteNotFound = new(
        "NAO_ENCONTRADO", "Recurso não encontrado", "O recurso solicitado não existe ou não é ofertado.");

    public static readonly ErrorItem BrandNotIdentified = new(
        "MARCA_NAO_IDENTIFICADA", "Erro interno", "Não foi possível identificar a marca da requisição.");

    public static readonly ErrorItem CustomerNotIdentified = new(
        "CLIENTE_NAO_IDENTIFICADO", "Erro interno", "Não foi possível identificar o cliente da requisição.");

    public static readonly ErrorItem ProductUnavailable = new(
        "PRODUTO_INDISPONIVEL", "Serviço indisponível", "O serviço responsável pelo recurso está indisponível.");

    public static readonly ErrorItem ProductTimeout = new(
        "PRODUTO_TEMPO_ESGOTADO", "Tempo de resposta esgotado", "O serviço responsável pelo recurso não respondeu a tempo.");

    public static readonly ErrorItem ProductContractViolation = new(
        "RESPOSTA_FORA_DO_CONTRATO", "Erro interno", "A resposta do serviço responsável pelo recurso é inválida.");

    public static readonly ErrorItem Unexpected = new(
        "ERRO_INTERNO", "Erro interno", "Ocorreu um erro inesperado.");

    /// <summary>Código dos 422 do gateway (page-size acima do máximo e período fora da janela): o mesmo que o produto usa.</summary>
    public static ErrorItem InvalidParameter(string detail) =>
        new("PARAMETRO_INVALIDO", "Parâmetro inválido", detail);

    public static ErrorItem InvalidPagination(string detail) =>
        new("PARAMETRO_PAGINACAO_INVALIDO", "Parâmetro de paginação inválido", detail);
}
