using System.Collections.Concurrent;
using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using Json.Schema;
using YamlDotNet.Core;
using YamlDotNet.RepresentationModel;

namespace OpenFinance.Product.Tests.Contract;

/// <summary>
/// Validador das respostas do PRODUTO contra o YAML oficial (contracts/accounts.yaml).
/// Bibliotecas: YamlDotNet (lê o YAML) e JsonSchema.Net, do json-everything (valida JSON Schema 2020-12).
///
/// O produto devolve só o conteúdo de "data", então a validação é contra o schema da propriedade
/// "data" da resposta que o YAML declara para a operação e o status:
/// 1. YamlDotNet lê o YAML e ele vira um JsonNode.
/// 2. Acha a operação (caminho + método), o status (ou default) e o schema da resposta.
/// 3. Os schemas de components/schemas viram $defs de um documento JSON Schema e o corpo é validado
///    contra #/$defs/{Resposta}/properties/data. Padrões (pattern), enums, obrigatórios e tamanhos valem.
/// 4. O modo estrito acrescenta additionalProperties: false em todo objeto: campo com nome errado
///    ou a mais reprova o teste.
/// 5. Se o "data" é uma lista, a resposta precisa trazer os cabeçalhos x-pagination-* do formato da rota:
///    com totais (três inteiros) ou, quando o meta do YAML não tem totais, page-size e has-next.
/// Em respostas de erro, o corpo tem que ser { "errors": [...] } e mais nada (o meta é do gateway),
/// e "errors" é validado contra a propriedade "errors" do schema de erro do YAML.
/// </summary>
public sealed class OpenApiContract
{
    private static readonly Lazy<OpenApiContract> Instance = new(() => Load(Path.Combine(AppContext.BaseDirectory, "contracts", "accounts.yaml")));

    private readonly JsonObject _document;
    private readonly ConcurrentDictionary<(string Schema, string Property), JsonSchema> _schemas = new();

    private OpenApiContract(JsonObject document) => _document = document;

    public static OpenApiContract Accounts => Instance.Value;

    /// <summary>Prefixo do servidor declarado no YAML (ex.: /open-banking/accounts/v2).</summary>
    public string BasePath =>
        new Uri(_document["servers"]![0]!["url"]!.GetValue<string>()).AbsolutePath.TrimEnd('/');

    /// <summary>Todas as operações (método, caminho) declaradas no YAML.</summary>
    public IEnumerable<(string Method, string Path)> Operations =>
        _document["paths"]!.AsObject()
            .SelectMany(path => path.Value!.AsObject().Select(operation => (operation.Key.ToUpperInvariant(), path.Key)));

    public static OpenApiContract Load(string path)
    {
        using var reader = new StreamReader(path, detectEncodingFromByteOrderMarks: true);
        var yaml = new YamlStream();
        yaml.Load(reader);
        var json = ToJson(yaml.Documents[0].RootNode) as JsonObject
            ?? throw new InvalidOperationException("O YAML não tem um objeto na raiz.");
        return new OpenApiContract(json);
    }

    /// <summary>
    /// Valida o status, o Content-Type e o corpo da resposta do produto. Devolve a lista de problemas (vazia = conforme).
    /// </summary>
    public async Task<IReadOnlyList<string>> ValidateProductResponseAsync(string method, string pathTemplate, HttpResponseMessage response)
    {
        var problems = new List<string>();
        var operation = _document["paths"]?[pathTemplate]?[method.ToLowerInvariant()]
            ?? throw new InvalidOperationException($"Operação {method} {pathTemplate} não existe no YAML.");

        var status = ((int)response.StatusCode).ToString(CultureInfo.InvariantCulture);
        var responses = operation["responses"]!.AsObject();
        var declared = responses[status] ?? responses["default"];
        if (declared is null)
        {
            problems.Add($"Status {status} não é declarado para {method} {pathTemplate}.");
            return problems;
        }

        var content = Resolve(declared)["content"]?.AsObject()
            ?? throw new InvalidOperationException($"Resposta {status} de {pathTemplate} sem content.");

        var contentType = response.Content.Headers.ContentType?.ToString() ?? string.Empty;
        var media = content.FirstOrDefault(item => MediaTypeMatches(item.Key, contentType));
        if (media.Value is null)
        {
            problems.Add($"Content-Type '{contentType}' não é um dos declarados: {string.Join(", ", content.Select(item => item.Key))}.");
            return problems;
        }

        var schemaRef = media.Value["schema"]?["$ref"]?.GetValue<string>()
            ?? throw new InvalidOperationException($"Resposta {status} de {pathTemplate} sem $ref de schema.");
        var schemaName = schemaRef[(schemaRef.LastIndexOf('/') + 1)..];
        var body = await response.Content.ReadAsStringAsync();

        if (status.StartsWith('2'))
        {
            problems.AddRange(ValidateProperty(schemaName, "data", body));
            if (IsList(schemaName))
            {
                problems.AddRange(ValidatePaginationHeaders(response, SchemaHasTotals(schemaName)));
            }

            return problems;
        }

        using var error = JsonDocument.Parse(body);
        var names = error.RootElement.ValueKind == JsonValueKind.Object
            ? error.RootElement.EnumerateObject().Select(property => property.Name).ToList()
            : [];
        if (names is not ["errors"])
        {
            problems.Add($"Corpo de erro deve ter só 'errors' (o meta é do gateway). Veio: {string.Join(", ", names)}.");
            return problems;
        }

        problems.AddRange(ValidateProperty(schemaName, "errors", error.RootElement.GetProperty("errors").GetRawText()));
        return problems;
    }

    /// <summary>Valores de um enum declarado em components/schemas (ex.: EnumAccountType).</summary>
    public IReadOnlyList<string> EnumValues(string schemaName) =>
        (_document["components"]?["schemas"]?[schemaName]?["enum"]?.AsArray()
            ?? throw new InvalidOperationException($"O YAML não tem o enum {schemaName}."))
        .Select(value => value!.GetValue<string>()).ToList();

    /// <summary>Operações cujo "data" de sucesso é uma lista: são as rotas paginadas.</summary>
    public IEnumerable<(string Method, string Path)> ListOperations =>
        Operations.Where(operation =>
        {
            var declared = _document["paths"]![operation.Path]![operation.Method.ToLowerInvariant()]!["responses"]!["200"];
            var schemaRef = declared is null ? null : Resolve(declared)["content"]?.AsObject().First().Value?["schema"]?["$ref"]?.GetValue<string>();
            return schemaRef is not null && IsList(schemaRef[(schemaRef.LastIndexOf('/') + 1)..]);
        });

    /// <summary>
    /// Regra do contrato com o gateway, que este teste aplica como BLOQUEIO antes de produção:
    /// - rota de lista cujo meta do YAML tem totais: x-pagination-page-size, -total-records e -total-pages (inteiros);
    /// - rota de lista cujo meta do YAML NÃO tem totais (transações): x-pagination-page-size (inteiro)
    ///   e x-pagination-has-next ("true" ou "false"), e nenhum cabeçalho de total.
    /// Sem eles o gateway não monta links nem meta.
    /// </summary>
    public static IReadOnlyList<string> ValidatePaginationHeaders(HttpResponseMessage response, bool withTotals)
    {
        var problems = new List<string>();
        foreach (var name in withTotals ? HeadersWithTotals : [PageSizeHeader])
        {
            if (!response.Headers.TryGetValues(name, out var values))
            {
                problems.Add($"Rota de lista sem o cabeçalho '{name}'.");
                continue;
            }

            var value = string.Join(",", values);
            if (!int.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out _))
            {
                problems.Add($"Cabeçalho '{name}' deve ser um inteiro não negativo. Veio: '{value}'.");
            }
        }

        if (withTotals)
        {
            return problems;
        }

        if (!response.Headers.TryGetValues(HasNextHeader, out var hasNext))
        {
            problems.Add($"Rota de lista sem totais precisa do cabeçalho '{HasNextHeader}'.");
        }
        else if (string.Join(",", hasNext) is not ("true" or "false"))
        {
            problems.Add($"Cabeçalho '{HasNextHeader}' deve ser 'true' ou 'false'. Veio: '{string.Join(",", hasNext)}'.");
        }

        problems.AddRange(HeadersWithTotals.Skip(1)
            .Where(name => response.Headers.Contains(name))
            .Select(name => $"Rota de lista sem totais não deve mandar '{name}'."));
        return problems;
    }

    /// <summary>Os nomes escritos aqui de propósito, sem usar as constantes da API: é o contrato.</summary>
    public const string PageSizeHeader = "x-pagination-page-size";
    public const string HasNextHeader = "x-pagination-has-next";

    public static IReadOnlyList<string> HeadersWithTotals { get; } =
        [PageSizeHeader, "x-pagination-total-records", "x-pagination-total-pages"];

    /// <summary>O meta que o YAML declara para a operação tem totalRecords? (Em transações, não tem.)</summary>
    public bool HasTotals(string method, string pathTemplate)
    {
        var declared = _document["paths"]![pathTemplate]![method.ToLowerInvariant()]!["responses"]!["200"]!;
        var schemaRef = Resolve(declared)["content"]!.AsObject().First().Value!["schema"]!["$ref"]!.GetValue<string>();
        return SchemaHasTotals(schemaRef[(schemaRef.LastIndexOf('/') + 1)..]);
    }

    private bool SchemaHasTotals(string responseSchema)
    {
        var meta = _document["components"]?["schemas"]?[responseSchema]?["properties"]?["meta"];
        return meta is not null && Resolve(meta)["properties"]?["totalRecords"] is not null;
    }

    private bool IsList(string responseSchema)
    {
        var data = _document["components"]?["schemas"]?[responseSchema]?["properties"]?["data"];
        return data is not null && Resolve(data)["type"]?.GetValue<string>() == "array";
    }

    /// <summary>Valida um JSON contra uma propriedade ("data" ou "errors") de um schema de resposta do YAML, em modo estrito.</summary>
    public IReadOnlyList<string> ValidateProperty(string responseSchema, string property, string json)
    {
        var schema = _schemas.GetOrAdd((responseSchema, property), key => BuildSchema(key.Schema, key.Property));
        using var instance = JsonDocument.Parse(json);
        var result = schema.Evaluate(instance.RootElement, new EvaluationOptions { OutputFormat = OutputFormat.List });
        if (result.IsValid)
        {
            return [];
        }

        return (result.Details ?? [])
            .Where(detail => detail.Errors is { Count: > 0 })
            .SelectMany(detail => detail.Errors!.Select(error => $"{detail.InstanceLocation} ({error.Key}): {error.Value}"))
            .DefaultIfEmpty($"Corpo inválido para {responseSchema}.{property}.")
            .ToList();
    }

    private JsonSchema BuildSchema(string responseSchema, string property)
    {
        var definitions = (JsonObject)_document["components"]!["schemas"]!.DeepClone();
        if (definitions[responseSchema]?["properties"]?[property] is null)
        {
            throw new InvalidOperationException($"O schema {responseSchema} do YAML não tem a propriedade '{property}'.");
        }

        RewriteRefs(definitions, strict: true);
        var root = new JsonObject
        {
            ["$schema"] = "https://json-schema.org/draft/2020-12/schema",
            ["$id"] = $"https://contratos.plataforma-open-finance.example/accounts/{responseSchema}/{property}",
            ["$defs"] = definitions,
            ["$ref"] = $"#/$defs/{responseSchema}/properties/{property}",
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

        return current ?? throw new InvalidOperationException($"Referência {reference} não encontrada.");
    }

    private static bool MediaTypeMatches(string declared, string actual)
    {
        static string Normalize(string value) =>
            string.Join(';', value.Split(';').Select(part => part.Trim().ToLowerInvariant()));

        var normalizedActual = Normalize(actual);
        return Normalize(declared) == normalizedActual
            || Normalize(declared) == normalizedActual.Split(';')[0];
    }

    /// <summary>Converte o nó YAML em JSON. Escalares sem aspas viram número, booleano ou null quando parecem.</summary>
    private static JsonNode? ToJson(YamlNode node) => node switch
    {
        YamlMappingNode mapping => new JsonObject(mapping.Children.Select(child =>
            KeyValuePair.Create(((YamlScalarNode)child.Key).Value!, ToJson(child.Value)))),
        YamlSequenceNode sequence => new JsonArray(sequence.Children.Select(ToJson).ToArray()),
        YamlScalarNode scalar => Scalar(scalar),
        _ => throw new InvalidOperationException($"Nó YAML não suportado: {node.NodeType}."),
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

        if (Regex.IsMatch(value, @"^-?\d+\.\d+$")
            && double.TryParse(value, NumberStyles.Float, CultureInfo.InvariantCulture, out var number))
        {
            return JsonValue.Create(number);
        }

        return JsonValue.Create(value);
    }
}
