using System.Collections.Concurrent;
using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using Json.Schema;
using YamlDotNet.Core;
using YamlDotNet.RepresentationModel;

namespace OpenFinance.Gateway.ContractValidation;

/// <summary>
/// Um YAML oficial do Open Finance, pronto para validar corpos de resposta.
///
/// 1. O YamlDotNet lê o YAML, que vira um JsonNode.
/// 2. Para cada resposta, acha a operação (caminho + método), o status (ou default) e o schema do corpo.
/// 3. Os schemas de components/schemas viram $defs de um JSON Schema 2020-12, validado pelo JsonSchema.Net.
/// 4. Nas respostas 2xx, o modo estrito fecha os objetos (additionalProperties: false): campo com nome
///    errado ou a mais (ex.: totalRecords no meta de transações) vira divergência.
/// </summary>
public sealed partial class OpenApiSpec
{
    private readonly JsonObject _document;
    private readonly ConcurrentDictionary<(string Schema, bool Strict), JsonSchema> _schemas = new();

    // O JsonSchema.Net registra cada schema pelo $id em um registro global e não aceita repetição:
    // cada YAML carregado ganha um prefixo próprio.
    private readonly string _schemaIdPrefix = $"https://contratos.plataforma-open-finance.example/{Guid.NewGuid():N}";

    private OpenApiSpec(JsonObject document)
    {
        _document = document;
        BasePath = new Uri(document["servers"]![0]!["url"]!.GetValue<string>()).AbsolutePath.TrimEnd('/');
    }

    /// <summary>Prefixo do servidor declarado no YAML (ex.: /open-banking/accounts/v2).</summary>
    public string BasePath { get; }

    public static OpenApiSpec Load(string path)
    {
        using var reader = new StreamReader(path, detectEncodingFromByteOrderMarks: true);
        var yaml = new YamlStream();
        yaml.Load(reader);
        return new OpenApiSpec((JsonObject)ToJson(yaml.Documents[0].RootNode)!);
    }

    /// <summary>Valida o corpo de uma resposta. O padrão da rota é o caminho público completo, com {parametros}.</summary>
    public ContractCheck Check(string method, string routePattern, int statusCode, string body)
    {
        var operation = FindOperation(method, routePattern);
        if (operation is null)
        {
            return ContractCheck.Skip($"Operação {method} {routePattern} não existe no YAML.");
        }

        var status = statusCode.ToString(CultureInfo.InvariantCulture);
        var responses = operation["responses"]!.AsObject();
        var declared = responses[status] ?? responses["default"];
        if (declared is null)
        {
            return ContractCheck.From([$"Status {status} não é declarado para {method} {routePattern}."]);
        }

        var schemaRef = Resolve(declared)["content"]?.AsObject().FirstOrDefault().Value?["schema"]?["$ref"]?.GetValue<string>();
        if (schemaRef is null)
        {
            return ContractCheck.Skip($"Resposta {status} sem schema de corpo no YAML.");
        }

        var schemaName = schemaRef[(schemaRef.LastIndexOf('/') + 1)..];
        return ContractCheck.From(ValidateBody(schemaName, body, strict: status.StartsWith('2')));
    }

    /// <summary>Valida um JSON contra um schema de components/schemas. Lista vazia = conforme.</summary>
    public IReadOnlyList<string> ValidateBody(string schemaName, string json, bool strict)
    {
        JsonDocument instance;
        try
        {
            instance = JsonDocument.Parse(json);
        }
        catch (JsonException)
        {
            return ["O corpo não é JSON válido."];
        }

        using (instance)
        {
            var schema = _schemas.GetOrAdd((schemaName, strict), key => BuildSchema(key.Schema, key.Strict));
            var result = schema.Evaluate(instance.RootElement, new EvaluationOptions { OutputFormat = OutputFormat.List });
            if (result.IsValid)
            {
                return [];
            }

            // "properties" e "items" só repetem, no nó pai, que um filho falhou: fica o erro do filho.
            return (result.Details ?? [])
                .Where(detail => detail.Errors is { Count: > 0 })
                .SelectMany(detail => detail.Errors!
                    .Where(error => error.Key is not ("properties" or "items"))
                    .Select(error => $"{detail.InstanceLocation} ({error.Key}): {error.Value}"))
                .DefaultIfEmpty($"Corpo inválido para {schemaName}.")
                .ToList();
        }
    }

    private JsonNode? FindOperation(string method, string routePattern)
    {
        if (!routePattern.StartsWith(BasePath + "/", StringComparison.Ordinal))
        {
            return null;
        }

        var wanted = ParameterName().Replace(routePattern[BasePath.Length..], "{}");
        var path = _document["paths"]!.AsObject().FirstOrDefault(item => ParameterName().Replace(item.Key, "{}") == wanted);
        return path.Value?[method.ToLowerInvariant()];
    }

    private JsonSchema BuildSchema(string schemaName, bool strict)
    {
        var definitions = (JsonObject)_document["components"]!["schemas"]!.DeepClone();
        RewriteRefs(definitions, strict);
        var root = new JsonObject
        {
            ["$schema"] = "https://json-schema.org/draft/2020-12/schema",
            ["$id"] = $"{_schemaIdPrefix}/{schemaName}/{(strict ? "estrito" : "padrao")}",
            ["$defs"] = definitions,
            ["$ref"] = $"#/$defs/{schemaName}",
        };
        return JsonSchema.FromText(root.ToJsonString());
    }

    /// <summary>Troca #/components/schemas/X por #/$defs/X e, no modo estrito, fecha os objetos.</summary>
    private static void RewriteRefs(JsonNode? node, bool strict)
    {
        switch (node)
        {
            case JsonObject obj:
                if (obj["$ref"] is JsonValue reference)
                {
                    obj["$ref"] = reference.GetValue<string>().Replace("#/components/schemas/", "#/$defs/", StringComparison.Ordinal);
                }

                if (strict && obj["properties"] is JsonObject && obj["additionalProperties"] is null)
                {
                    obj["additionalProperties"] = false;
                }

                foreach (var child in obj.Select(item => item.Value).ToList())
                {
                    RewriteRefs(child, strict);
                }

                break;
            case JsonArray array:
                foreach (var child in array)
                {
                    RewriteRefs(child, strict);
                }

                break;
        }
    }

    private JsonNode Resolve(JsonNode node)
    {
        var reference = node["$ref"]?.GetValue<string>();
        if (reference is null)
        {
            return node;
        }

        JsonNode? current = _document;
        foreach (var segment in reference.TrimStart('#', '/').Split('/'))
        {
            current = current?[segment];
        }

        return current ?? throw new InvalidOperationException($"Referência {reference} não encontrada no YAML.");
    }

    /// <summary>Converte o nó YAML em JSON. Escalares sem aspas viram número, booleano ou null quando parecem.</summary>
    private static JsonNode? ToJson(YamlNode node) => node switch
    {
        YamlMappingNode mapping => new JsonObject(mapping.Children.Select(child =>
            KeyValuePair.Create(((YamlScalarNode)child.Key).Value!, ToJson(child.Value)))),
        YamlSequenceNode sequence => new JsonArray(sequence.Children.Select(ToJson).ToArray()),
        _ => Scalar((YamlScalarNode)node),
    };

    private static JsonNode? Scalar(YamlScalarNode scalar)
    {
        var value = scalar.Value ?? string.Empty;
        if (scalar.Style != ScalarStyle.Plain)
        {
            return JsonValue.Create(value);
        }

        if (value is "null" or "~" or "")
        {
            return null;
        }

        if (value is "true" or "false")
        {
            return JsonValue.Create(value == "true");
        }

        if (long.TryParse(value, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var integer))
        {
            return JsonValue.Create(integer);
        }

        if (DecimalNumber().IsMatch(value)
            && double.TryParse(value, NumberStyles.Float, CultureInfo.InvariantCulture, out var number))
        {
            return JsonValue.Create(number);
        }

        return JsonValue.Create(value);
    }

    [GeneratedRegex(@"\{[^}]*\}")]
    private static partial Regex ParameterName();

    [GeneratedRegex(@"^-?\d+\.\d+$")]
    private static partial Regex DecimalNumber();
}
