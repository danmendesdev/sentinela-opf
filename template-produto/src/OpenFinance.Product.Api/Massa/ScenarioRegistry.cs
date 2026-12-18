namespace OpenFinance.Product.Api.Massa;

/// <summary>O que um cenário recebe para montar a massa.</summary>
/// <param name="CustomerId">Cliente de teste que vai receber a massa.</param>
/// <param name="Now">Instante da rodada. As datas da massa são sempre relativas a ele, nunca fixas.</param>
/// <param name="Services">Serviços da API (a fonte fake, o repositório de teste do time, opções...).</param>
public sealed record ScenarioContext(string CustomerId, DateTimeOffset Now, IServiceProvider Services);

/// <summary>O que foi criado: os identificadores dos recursos, na ordem em que a API os lista.</summary>
public sealed record ScenarioResult(IReadOnlyList<string> ResourceIds);

/// <summary>Como montar a massa de um cenário no sistema do time.</summary>
public delegate Task<ScenarioResult> ScenarioSetup(ScenarioContext context, CancellationToken cancellationToken);

/// <summary>
/// Os cenários de uma família que o time sabe montar. Um por família; registre em
/// MassaExtensions.AddMassaDeDados.
/// </summary>
public interface IScenarioFamily
{
    string Family { get; }

    void Register(ScenarioRegistry registry);
}

/// <summary>
/// Registro genérico: nome do cenário (o "module" do arquivo da família) → como montar a massa.
/// Cenário que o time ainda não consegue montar é declarado com <see cref="Pending"/> e o motivo:
/// assim a pendência fica escrita, e o teste de pendências acusa só o que ninguém olhou.
/// </summary>
public sealed class ScenarioRegistry
{
    private readonly Dictionary<string, ScenarioSetup> _setups = new(StringComparer.Ordinal);
    private readonly Dictionary<string, string> _pending = new(StringComparer.Ordinal);

    public ScenarioRegistry()
    {
    }

    public ScenarioRegistry(IEnumerable<IScenarioFamily> families)
    {
        foreach (var family in families)
        {
            family.Register(this);
        }
    }

    public IReadOnlyCollection<string> Implemented => _setups.Keys;

    public IReadOnlyDictionary<string, string> PendingReasons => _pending;

    public ScenarioRegistry Implement(string module, ScenarioSetup setup)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(module);
        ArgumentNullException.ThrowIfNull(setup);
        EnsureNew(module);
        _setups.Add(module, setup);
        return this;
    }

    public ScenarioRegistry Pending(string module, string reason)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(module);
        ArgumentException.ThrowIfNullOrWhiteSpace(reason);
        EnsureNew(module);
        _pending.Add(module, reason);
        return this;
    }

    public ScenarioSetup? Find(string module) => _setups.GetValueOrDefault(module);

    private void EnsureNew(string module)
    {
        if (_setups.ContainsKey(module) || _pending.ContainsKey(module))
        {
            throw new InvalidOperationException($"Cenário '{module}' registrado mais de uma vez.");
        }
    }
}

/// <summary>
/// Compara o arquivo da família com o que o time registrou. É a lista de pendências do time.
/// </summary>
/// <param name="Implemented">Cenários com massa pronta.</param>
/// <param name="DeclaredPending">Cenários declarados pendentes, com o motivo.</param>
/// <param name="Missing">Cenários do arquivo que pedem massa e ninguém registrou nem declarou.</param>
/// <param name="Orphans">Registros cujo nome não existe no arquivo (nome errado ou cenário removido do motor).</param>
public sealed record ScenarioPendencies(
    IReadOnlyList<string> Implemented,
    IReadOnlyDictionary<string, string> DeclaredPending,
    IReadOnlyList<string> Missing,
    IReadOnlyList<string> Orphans)
{
    public static ScenarioPendencies Compute(ScenarioCatalog catalog, ScenarioRegistry registry)
    {
        var required = catalog.Scenarios.Where(scenario => scenario.RequiresData).Select(scenario => scenario.Module).ToList();
        var known = catalog.Scenarios.Select(scenario => scenario.Module).ToHashSet(StringComparer.Ordinal);

        return new ScenarioPendencies(
            required.Where(module => registry.Find(module) is not null).ToList(),
            registry.PendingReasons.Where(pair => known.Contains(pair.Key)).ToDictionary(pair => pair.Key, pair => pair.Value, StringComparer.Ordinal),
            required.Where(module => registry.Find(module) is null && !registry.PendingReasons.ContainsKey(module)).ToList(),
            registry.Implemented.Concat(registry.PendingReasons.Keys).Where(module => !known.Contains(module)).Order(StringComparer.Ordinal).ToList());
    }

    /// <summary>Texto da lista de pendências, para a saída do teste.</summary>
    public string Describe()
    {
        var lines = new List<string>
        {
            $"Cenários com massa pronta: {Implemented.Count}",
            $"Pendentes declarados: {DeclaredPending.Count}",
        };
        lines.AddRange(DeclaredPending.OrderBy(pair => pair.Key, StringComparer.Ordinal).Select(pair => $"  - {pair.Key}: {pair.Value}"));
        lines.Add($"Sem registro (FALTA implementar ou declarar): {Missing.Count}");
        lines.AddRange(Missing.Select(module => $"  - {module}"));
        lines.Add($"Registrados que não existem no arquivo: {Orphans.Count}");
        lines.AddRange(Orphans.Select(module => $"  - {module}"));
        return string.Join(Environment.NewLine, lines);
    }
}
