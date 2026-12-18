using System.Diagnostics.CodeAnalysis;
using Microsoft.Extensions.Options;
using OpenFinance.Gateway.Configuration;

namespace OpenFinance.Gateway.Brands;

/// <summary>Marca resolvida: o slug recebido e a URL pública base usada nos links.</summary>
public sealed record Brand(string Slug, string PublicBaseUrl);

/// <summary>
/// Resolve a marca pelo cabeçalho configurado (x-brand). [validar] Hoje a marca chega como slug
/// e a URL é resolvida em configuração.
/// </summary>
public sealed class BrandResolver(IOptions<GatewayOptions> options)
{
    private readonly GatewayOptions _options = options.Value;

    /// <summary>Marca ausente ou desconhecida não tem URL: devolve false, nunca uma URL padrão.</summary>
    public bool TryResolve(IHeaderDictionary headers, [NotNullWhen(true)] out Brand? brand)
    {
        brand = null;
        var slug = headers[_options.BrandHeaderName].ToString().Trim();
        if (slug.Length == 0 || !_options.Brands.TryGetValue(slug, out var found))
        {
            return false;
        }

        brand = new Brand(slug.ToLowerInvariant(), found.PublicBaseUrl.TrimEnd('/'));
        return true;
    }
}
