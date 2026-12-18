using System.Text.Json.Serialization;

namespace OpenFinance.Product.Api.Contrato.Errors;

/// <summary>
/// Corpo de erro que o produto devolve ao gateway: { "errors": [ { code, title, detail } ] }.
/// SEM "meta": quem acrescenta o meta (requestDateTime) e os cabeçalhos do ecossistema é o gateway.
/// </summary>
public sealed record ErrorResponse
{
    /// <summary>Limites de tamanho da especificação.</summary>
    public const int CodeMaxLength = 255;
    public const int TitleMaxLength = 255;
    public const int DetailMaxLength = 2048;

    [JsonPropertyName("errors")]
    public required IReadOnlyList<ErrorItem> Errors { get; init; }

    public static ErrorResponse Create(string code, string title, string detail) => new()
    {
        Errors = [new ErrorItem(Truncate(code, CodeMaxLength), Truncate(title, TitleMaxLength), Truncate(detail, DetailMaxLength))],
    };

    private static string Truncate(string value, int max) => value.Length <= max ? value : value[..max];
}

public sealed record ErrorItem(
    [property: JsonPropertyName("code")] string Code,
    [property: JsonPropertyName("title")] string Title,
    [property: JsonPropertyName("detail")] string Detail);
