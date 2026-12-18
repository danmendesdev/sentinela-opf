using System.Reflection;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace OpenFinance.Product.Api.Massa;

/// <summary>
/// Um cenário do motor de conformidade, como vem no arquivo da família.
/// "module" é o identificador exato do módulo no motor: é o nome que a rota de massa recebe.
/// </summary>
public sealed record ScenarioEntry
{
    [JsonPropertyName("module")]
    public string Module { get; init; } = string.Empty;

    [JsonPropertyName("description")]
    public string? Description { get; init; }

    /// <summary>O que o motor espera. Texto ou lista de textos.</summary>
    [JsonPropertyName("expected")]
    public JsonElement Expected { get; init; }

    /// <summary>produto, gateway ou seguranca.</summary>
    [JsonPropertyName("category")]
    public string Category { get; init; } = string.Empty;

    [JsonPropertyName("mixed")]
    public bool Mixed { get; init; }

    /// <summary>A massa que o cenário precisa: texto, true/false ou nulo (não precisa).</summary>
    [JsonPropertyName("needsData")]
    public JsonElement NeedsData { get; init; }

    [JsonPropertyName("testPlans")]
    public IReadOnlyList<string>? TestPlans { get; init; }

    /// <summary>Família do arquivo de onde o cenário veio (preenchida na carga).</summary>
    [JsonIgnore]
    public string Family { get; init; } = string.Empty;

    /// <summary>O cenário pede massa do produto? (needsData preenchido ou true.)</summary>
    [JsonIgnore]
    public bool RequiresData => NeedsData.ValueKind switch
    {
        JsonValueKind.True => true,
        JsonValueKind.String => !string.IsNullOrWhiteSpace(NeedsData.GetString()),
        _ => false,
    };

    [JsonIgnore]
    public string? NeedsDataText => NeedsData.ValueKind == JsonValueKind.String ? NeedsData.GetString() : null;

    [JsonIgnore]
    public IReadOnlyList<string> ExpectedItems => Expected.ValueKind switch
    {
        JsonValueKind.Array => Expected.EnumerateArray().Select(item => item.ToString()).ToList(),
        JsonValueKind.String => [Expected.GetString()!],
        _ => [],
    };
}

/// <summary>
/// Catálogo de cenários, genérico para qualquer família. Lê TODOS os arquivos de
/// Massa/Catalogs/*.json embutidos no assembly: um arquivo por família, gerado pela Plataforma
/// Open Finance a partir do motor de conformidade oficial. A lista de cenários não fica no código.
///
/// PARA OUTRA FAMÍLIA: ponha o arquivo dela em Massa/Catalogs/ e registre um IScenarioFamily.
/// </summary>
public sealed class ScenarioCatalog
{
    public const string ResourcePrefix = "Massa.Catalogs.";

    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web)
    {
        ReadCommentHandling = JsonCommentHandling.Skip,
        AllowTrailingCommas = true,
    };

    private readonly Dictionary<string, ScenarioEntry> _byModule;

    private ScenarioCatalog(IReadOnlyList<ScenarioEntry> scenarios)
    {
        Scenarios = scenarios;
        _byModule = scenarios.ToDictionary(scenario => scenario.Module, StringComparer.Ordinal);
    }

    public IReadOnlyList<ScenarioEntry> Scenarios { get; }

    public IReadOnlyList<string> Families => Scenarios.Select(scenario => scenario.Family).Distinct(StringComparer.Ordinal).ToList();

    public ScenarioEntry? Find(string module) => _byModule.GetValueOrDefault(module);

    public static ScenarioCatalog LoadEmbedded() => LoadEmbedded(typeof(ScenarioCatalog).Assembly);

    public static ScenarioCatalog LoadEmbedded(Assembly assembly)
    {
        var files = assembly.GetManifestResourceNames()
            .Where(name => name.StartsWith(ResourcePrefix, StringComparison.Ordinal) && name.EndsWith(".json", StringComparison.Ordinal))
            .Order(StringComparer.Ordinal)
            .Select(name =>
            {
                using var stream = assembly.GetManifestResourceStream(name)!;
                using var reader = new StreamReader(stream);
                return reader.ReadToEnd();
            })
            .ToList();

        return files.Count == 0
            ? throw new InvalidOperationException("Nenhum arquivo de cenários em Massa/Catalogs/.")
            : Parse([.. files]);
    }

    /// <summary>Lê um ou mais arquivos de família. Problema no arquivo derruba a carga com a mensagem.</summary>
    public static ScenarioCatalog Parse(params string[] familyFiles)
    {
        var all = new List<ScenarioEntry>();
        var modules = new HashSet<string>(StringComparer.Ordinal);

        foreach (var json in familyFiles)
        {
            var file = JsonSerializer.Deserialize<FamilyFile>(json, JsonOptions)
                ?? throw new InvalidOperationException("Arquivo de cenários vazio.");
            if (string.IsNullOrWhiteSpace(file.Family))
            {
                throw new InvalidOperationException("Arquivo de cenários sem 'family'.");
            }

            var scenarios = file.Scenarios
                ?? throw new InvalidOperationException($"Arquivo da família '{file.Family}' sem a lista 'scenarios'.");

            foreach (var scenario in scenarios)
            {
                if (string.IsNullOrWhiteSpace(scenario.Module) || string.IsNullOrWhiteSpace(scenario.Category))
                {
                    throw new InvalidOperationException($"Família '{file.Family}': todo cenário precisa de 'module' e 'category'.");
                }

                if (!modules.Add(scenario.Module))
                {
                    throw new InvalidOperationException($"Cenário '{scenario.Module}' aparece mais de uma vez.");
                }

                all.Add(scenario with { Family = file.Family });
            }
        }

        return new ScenarioCatalog(all);
    }

    private sealed record FamilyFile(
        [property: JsonPropertyName("family")] string? Family,
        [property: JsonPropertyName("scenarios")] IReadOnlyList<ScenarioEntry>? Scenarios);
}
