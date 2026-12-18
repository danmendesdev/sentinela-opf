namespace OpenFinance.Product.Api.Contrato.Gateway;

/// <summary>
/// Cabeçalhos internos que o gateway da plataforma manda para a API do produto
/// (docs/CONTRATO-GATEWAY.md). Os nomes são do contrato: não mude sem combinar com a plataforma.
/// O produto NÃO recebe consentimento: isso é tratado pela camada de segurança, antes do gateway.
/// </summary>
public static class GatewayHeaders
{
    /// <summary>Sempre presente. Entra no escopo de log; o produto não precisa guardar.</summary>
    public const string InteractionId = "x-fapi-interaction-id";

    /// <summary>
    /// Código do cliente. O fornecedor de segurança já autenticou a instituição e autorizou o
    /// consentimento; para dentro só seguem este código e o interaction id (token, IP e data não chegam).
    /// O gateway repassa ao produto com este mesmo nome.
    /// </summary>
    public const string CustomerCode = "customerCode";

    /// <summary>Slug da marca.</summary>
    public const string Brand = "x-brand";
}
