using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace OpenFinance.Gateway.Envelope;

/// <summary>Um item de errors[] no padrão do Open.</summary>
public sealed record ErrorItem(string Code, string Title, string Detail);

/// <summary>Escreve os corpos que saem do gateway: envelope de sucesso e erros com meta.</summary>
public static class EnvelopeWriter
{
    private static readonly JsonWriterOptions WriterOptions = new() { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };
    private static readonly JsonSerializerOptions NodeOptions = new() { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

    /// <summary>
    /// Envolve o corpo do produto em data e acrescenta links e meta.
    /// Devolve null se o corpo não for um objeto ou uma lista JSON (fora do contrato).
    /// </summary>
    public static byte[]? Success(ReadOnlyMemory<byte> data, Links links, Meta meta)
    {
        if (CountItems(data) is null)
        {
            return null;
        }

        using var buffer = new MemoryStream(data.Length + 512);
        using (var writer = new Utf8JsonWriter(buffer, WriterOptions))
        {
            writer.WriteStartObject();
            writer.WritePropertyName("data");
            writer.WriteRawValue(data.Span, skipInputValidation: true);
            writer.WriteStartObject("links");
            writer.WriteString("self", links.Self);
            WriteOptional(writer, "first", links.First);
            WriteOptional(writer, "prev", links.Prev);
            WriteOptional(writer, "next", links.Next);
            WriteOptional(writer, "last", links.Last);
            writer.WriteEndObject();
            WriteMeta(writer, meta);
            writer.WriteEndObject();
        }

        return buffer.ToArray();
    }

    /// <summary>Erro gerado pelo próprio gateway: errors[] + meta.</summary>
    public static byte[] Error(ErrorItem error, Meta meta)
    {
        using var buffer = new MemoryStream(512);
        using (var writer = new Utf8JsonWriter(buffer, WriterOptions))
        {
            writer.WriteStartObject();
            writer.WriteStartArray("errors");
            writer.WriteStartObject();
            writer.WriteString("code", error.Code);
            writer.WriteString("title", error.Title);
            writer.WriteString("detail", error.Detail);
            writer.WriteEndObject();
            writer.WriteEndArray();
            WriteMeta(writer, meta);
            writer.WriteEndObject();
        }

        return buffer.ToArray();
    }

    /// <summary>
    /// Erro de negócio do produto: mantém errors[] como veio e acrescenta (ou substitui) o meta.
    /// Devolve null se o corpo não for um objeto JSON com errors[] não vazio (fora do contrato).
    /// </summary>
    public static byte[]? BusinessError(ReadOnlyMemory<byte> productBody, Meta meta)
    {
        JsonNode? node;
        try
        {
            node = JsonNode.Parse(productBody.Span);
        }
        catch (JsonException)
        {
            return null;
        }

        if (node is not JsonObject body || body["errors"] is not JsonArray { Count: > 0 })
        {
            return null;
        }

        var metaNode = new JsonObject();
        if (meta.TotalRecords is { } totalRecords && meta.TotalPages is { } totalPages)
        {
            metaNode["totalRecords"] = totalRecords;
            metaNode["totalPages"] = totalPages;
        }

        metaNode["requestDateTime"] = meta.RequestDateTimeText;
        body["meta"] = metaNode;
        return JsonSerializer.SerializeToUtf8Bytes(body, NodeOptions);
    }

    /// <summary>
    /// Quantos itens o corpo do produto traz: o tamanho da lista, ou 1 para um objeto.
    /// Devolve null se o corpo não for um objeto nem uma lista JSON.
    /// </summary>
    public static int? CountItems(ReadOnlyMemory<byte> json)
    {
        try
        {
            using var document = JsonDocument.Parse(json);
            return document.RootElement.ValueKind switch
            {
                JsonValueKind.Array => document.RootElement.GetArrayLength(),
                JsonValueKind.Object => 1,
                _ => null,
            };
        }
        catch (JsonException)
        {
            return null;
        }
    }

    private static void WriteOptional(Utf8JsonWriter writer, string name, string? value)
    {
        if (value is not null)
        {
            writer.WriteString(name, value);
        }
    }

    private static void WriteMeta(Utf8JsonWriter writer, Meta meta)
    {
        writer.WriteStartObject("meta");
        if (meta.TotalRecords is { } totalRecords && meta.TotalPages is { } totalPages)
        {
            writer.WriteNumber("totalRecords", totalRecords);
            writer.WriteNumber("totalPages", totalPages);
        }

        writer.WriteString("requestDateTime", meta.RequestDateTimeText);
        writer.WriteEndObject();
    }
}
