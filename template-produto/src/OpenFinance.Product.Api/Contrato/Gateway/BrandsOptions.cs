using OpenFinance.Product.Api.Contrato.Errors;
using OpenFinance.Product.Api.Contrato.Formatting;

namespace OpenFinance.Product.Api.Contrato.Gateway;

/// <summary>Dados da marca que entram no "data" (brandName e companyCnpj da lista de contas).</summary>
public sealed record Brand
{
    /// <summary>Nome da marca, como o cliente conhece (até 80 caracteres).</summary>
    public string? Name { get; init; }

    /// <summary>CNPJ da instituição, 14 dígitos, sem máscara.</summary>
    public string? CompanyCnpj { get; init; }
}

/// <summary>
/// Tabela slug da marca → dados da marca (seção "OpenFinance:Brands").
///
/// Por que existe: o gateway manda só o slug em x-brand, mas o "data" de GET /accounts exige
/// brandName e companyCnpj. Enquanto o contrato não disser quem informa esses dois campos, eles
/// saem desta configuração. Marca ausente ou desconhecida vira erro: nunca um nome padrão.
///
/// "OpenFinance": { "Brands": { "minha-marca": { "Name": "...", "CompanyCnpj": "..." } } }
/// </summary>
public sealed class BrandsOptions : Dictionary<string, Brand>
{
    public const string SectionName = "OpenFinance:Brands";

    public const int NameMaxLength = 80;

    public BrandsOptions()
        : base(StringComparer.OrdinalIgnoreCase)
    {
    }

    public bool IsValid() => Values.All(brand =>
        !string.IsNullOrWhiteSpace(brand.Name)
        && brand.Name.Length <= NameMaxLength
        && SpecFormats.IsDigits(brand.CompanyCnpj, 14, 14));

    /// <summary>Resolve a marca informada pelo gateway. Sem x-brand ou com slug fora da tabela: 500.</summary>
    public Brand Resolve(string? slug)
    {
        if (slug is null)
        {
            throw new GatewayContractException($"O gateway não informou a marca (cabeçalho '{GatewayHeaders.Brand}').");
        }

        return TryGetValue(slug, out var brand)
            ? brand
            : throw new GatewayContractException($"Marca '{slug}' sem configuração em {SectionName}.");
    }
}
