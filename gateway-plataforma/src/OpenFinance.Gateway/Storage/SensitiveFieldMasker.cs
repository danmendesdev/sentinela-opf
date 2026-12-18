using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace OpenFinance.Gateway.Storage;

/// <summary>
/// Mascara, em qualquer nível do JSON, o valor dos campos sensíveis configurados para a família.
/// O resultado é a cópia do corpo guardada para auditoria; o corpo completo tem vida curta.
/// [validar com segurança e jurídico] Quais campos são sensíveis.
/// </summary>
public static class SensitiveFieldMasker
{
    public const string Mask = "***";

    private static readonly JsonSerializerOptions Options = new() { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

    /// <summary>
    /// Devolve null quando não há lista de campos (nada não classificado vai para a guarda de auditoria)
    /// ou quando o corpo não é JSON.
    /// </summary>
    public static string? Apply(string json, IReadOnlyCollection<string>? sensitiveFields)
    {
        if (sensitiveFields is null || sensitiveFields.Count == 0)
        {
            return null;
        }

        JsonNode? root;
        try
        {
            root = JsonNode.Parse(json);
        }
        catch (JsonException)
        {
            return null;
        }

        var names = new HashSet<string>(sensitiveFields, StringComparer.Ordinal);
        MaskNode(root, names);
        return root?.ToJsonString(Options);
    }

    private static void MaskNode(JsonNode? node, HashSet<string> names)
    {
        switch (node)
        {
            case JsonObject obj:
                foreach (var property in obj.ToList())
                {
                    if (names.Contains(property.Key))
                    {
                        obj[property.Key] = Mask;
                    }
                    else
                    {
                        MaskNode(property.Value, names);
                    }
                }

                break;
            case JsonArray array:
                foreach (var item in array)
                {
                    MaskNode(item, names);
                }

                break;
        }
    }
}
