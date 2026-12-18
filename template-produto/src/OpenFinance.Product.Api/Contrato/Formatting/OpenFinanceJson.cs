using System.Text.Json;
using System.Text.Json.Serialization;

namespace OpenFinance.Product.Api.Contrato.Formatting;

/// <summary>
/// Opções de serialização de todas as respostas do Open Finance.
/// São independentes da configuração JSON do template base, para que nada de lá mude o contrato.
/// Campos nulos são omitidos: a especificação trata campo ausente e campo nulo como coisas diferentes.
/// </summary>
public static class OpenFinanceJson
{
    /// <summary>Content-Type que a especificação define para as respostas de erro.</summary>
    public const string ErrorContentType = "application/json; charset=utf-8";

    public static JsonSerializerOptions Options { get; } = new(JsonSerializerDefaults.Web)
    {
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
    };
}
