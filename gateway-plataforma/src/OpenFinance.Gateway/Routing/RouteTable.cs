using Microsoft.Extensions.Options;
using OpenFinance.Gateway.Configuration;

namespace OpenFinance.Gateway.Routing;

/// <summary>Uma rota da tabela, já pronta para casar com requisições.</summary>
public sealed record GatewayRoute(
    string Family,
    string Version,
    string Method,
    string PathPattern,
    bool Paginated,
    bool IncludeTotals,
    string ProductBaseAddress,
    TimeSpan Timeout,
    int? BookingDateMaxPastDays = null)
{
    /// <summary>Último segmento de uma rota de repasse: casa com o resto do caminho.</summary>
    public const string CatchAllPrefix = "{**";

    private readonly string[] _segments = PathPattern.Split('/');

    /// <summary>
    /// Rota de repasse da família (termina em {**resto}): recurso que não está na tabela vai para o produto,
    /// que é quem sabe o que oferta. O gateway só repassa os erros de negócio dele (ex.: 404), com o meta.
    /// </summary>
    public bool IsFallback { get; } = PathPattern.Split('/')[^1].StartsWith(CatchAllPrefix, StringComparison.Ordinal);

    /// <summary>Nome do produto nas métricas: host e porta da API do produto.</summary>
    public string Product { get; } = new Uri(ProductBaseAddress).Authority;

    public static GatewayRoute From(GatewayRouteOptions options) => new(
        options.Family,
        options.Version,
        options.Method.ToUpperInvariant(),
        options.PathPattern,
        options.Paginated,
        options.IncludeTotals,
        options.ProductBaseAddress.TrimEnd('/'),
        options.Timeout,
        options.BookingDateMaxPastDays);

    /// <summary>Casa método e caminho. Um segmento {parametro} aceita qualquer valor não vazio.</summary>
    public bool Matches(string method, string path)
    {
        if (!string.Equals(method, Method, StringComparison.OrdinalIgnoreCase))
        {
            return false;
        }

        var segments = path.Split('/');
        if (IsFallback ? segments.Length < _segments.Length : segments.Length != _segments.Length)
        {
            return false;
        }

        // Na rota de repasse, o último segmento do padrão casa com o primeiro segmento do resto.
        for (var index = 0; index < _segments.Length; index++)
        {
            var expected = _segments[index];
            var isParameter = expected.StartsWith('{') && expected.EndsWith('}');
            var matches = isParameter ? segments[index].Length > 0 : string.Equals(expected, segments[index], StringComparison.Ordinal);
            if (!matches)
            {
                return false;
            }
        }

        return true;
    }
}

/// <summary>
/// Tabela de rotas do gateway: família + rota → versão (x-v) e API do produto.
/// Caminho fora de qualquer rota configurada recebe o 404 genérico do gateway. Recurso de uma família
/// configurada que não tem rota própria cai na rota de repasse da família e vai para o produto.
/// </summary>
public sealed class RouteTable
{
    private readonly IReadOnlyList<GatewayRoute> _routes;

    public RouteTable(IOptions<GatewayOptions> options) => _routes = options.Value.Routes.Select(GatewayRoute.From).ToList();

    /// <summary>A primeira rota da tabela que casa, na ordem da configuração; null se nenhuma casar.</summary>
    public GatewayRoute? Match(string method, string path) =>
        _routes.FirstOrDefault(route => route.Matches(method, path));
}
