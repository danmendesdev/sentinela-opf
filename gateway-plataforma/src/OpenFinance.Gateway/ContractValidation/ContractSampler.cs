using Microsoft.Extensions.Options;
using OpenFinance.Gateway.Configuration;

namespace OpenFinance.Gateway.ContractValidation;

/// <summary>Decide se uma resposta entra na amostra da validação assíncrona.</summary>
public sealed class ContractSampler(IOptions<GatewayOptions> options, Func<double>? random = null)
{
    private readonly ContractValidationOptions _options = options.Value.ContractValidation;
    private readonly Func<double> _random = random ?? Random.Shared.NextDouble;

    /// <summary>O sorteio vai de 0 (inclusive) a 1 (exclusive): taxa 1 valida tudo, taxa 0 não valida nada.</summary>
    public bool ShouldValidate() => _options.Enabled && _random() < _options.SampleRate;
}
