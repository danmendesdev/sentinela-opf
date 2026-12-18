namespace OpenFinance.Gateway.Configuration;

/// <summary>Validação da configuração na subida: configuração incompleta impede o gateway de subir.</summary>
public static class GatewayOptionsValidation
{
    public const string Message =
        "Configuração do gateway inválida: informe BrandHeaderName, CustomerIdHeaderName, ao menos uma marca com PublicBaseUrl absoluta e, em cada rota, " +
        "Family, Version, PathPattern começando com '/', ProductBaseAddress absoluto e Timeout maior que zero; SampleRate entre 0 e 1; prazos de guarda de pelo menos 1 dia.";

    public static bool IsValid(GatewayOptions options) =>
        !string.IsNullOrWhiteSpace(options.BrandHeaderName)
        && !string.IsNullOrWhiteSpace(options.CustomerIdHeaderName)
        && options.Brands.Count > 0
        && options.Brands.Values.All(brand => IsAbsoluteHttp(brand.PublicBaseUrl))
        && options.Routes.All(IsValid)
        && options.ContractValidation.SampleRate is >= 0 and <= 1
        && options.Storage.ClickHouse.SensitiveRetentionDays >= 1
        && options.Storage.ClickHouse.AuditRetentionDays >= 1;

    private static bool IsValid(GatewayRouteOptions route) =>
        !string.IsNullOrWhiteSpace(route.Family)
        && !string.IsNullOrWhiteSpace(route.Version)
        && !string.IsNullOrWhiteSpace(route.Method)
        && route.PathPattern.StartsWith('/')
        && IsAbsoluteHttp(route.ProductBaseAddress)
        && route.Timeout > TimeSpan.Zero;

    private static bool IsAbsoluteHttp(string value) =>
        Uri.TryCreate(value, UriKind.Absolute, out var uri) && (uri.Scheme == Uri.UriSchemeHttp || uri.Scheme == Uri.UriSchemeHttps);
}
