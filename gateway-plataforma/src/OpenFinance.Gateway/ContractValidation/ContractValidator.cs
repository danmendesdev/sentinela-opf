using System.Collections.Concurrent;
using Microsoft.Extensions.Options;
using OpenFinance.Gateway.Configuration;

namespace OpenFinance.Gateway.ContractValidation;

/// <summary>Resultado de uma validação: conforme, divergente (com os problemas) ou não validada.</summary>
public sealed record ContractCheck(string Result, IReadOnlyList<string> Problems)
{
    public const string Valid = "valid";
    public const string Divergent = "divergent";
    public const string Skipped = "skipped";

    public static ContractCheck Skip(string reason) => new(Skipped, [reason]);

    public static ContractCheck From(IReadOnlyList<string> problems) => new(problems.Count == 0 ? Valid : Divergent, problems);
}

/// <summary>Valida respostas do gateway contra o YAML oficial da família (carregado na primeira vez).</summary>
public sealed class ContractValidator(IOptions<GatewayOptions> options)
{
    private readonly ContractValidationOptions _options = options.Value.ContractValidation;
    private readonly ConcurrentDictionary<string, Lazy<OpenApiSpec>> _specs = new(StringComparer.OrdinalIgnoreCase);

    public ContractCheck Validate(string family, string method, string routePattern, int statusCode, string body)
    {
        if (!_options.Specs.TryGetValue(family, out var file))
        {
            return ContractCheck.Skip($"Família '{family}' sem YAML configurado.");
        }

        var spec = _specs.GetOrAdd(family, _ => new Lazy<OpenApiSpec>(() => OpenApiSpec.Load(Path.Combine(AppContext.BaseDirectory, file)))).Value;
        return spec.Check(method, routePattern, statusCode, body);
    }
}
