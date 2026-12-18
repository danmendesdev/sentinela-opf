using System.Globalization;
using OpenFinance.Product.Api.Contrato.Errors;

namespace OpenFinance.Product.Api.Contrato.Pagination;

/// <summary>
/// Página pedida pelo gateway. A regra do Open (page ≥ 1, page-size de 1 a 1000) já foi validada
/// lá: aqui a leitura é só defensiva. Sem os parâmetros, valem os padrões do YAML (1 e 25).
/// Valor que não dá para paginar (não numérico, menor que 1) vira 400 no formato errors[].
/// O teto do page-size NÃO é validado aqui: quem aplica é o limite operacional (<see cref="PaginationOptions"/>).
/// </summary>
public readonly record struct PageRequest(int Page, int PageSize)
{
    public const int DefaultPage = 1;
    public const int DefaultPageSize = 25;

    public static PageRequest Parse(string? page, string? pageSize) =>
        new(ParseOne(page, "page", DefaultPage), ParseOne(pageSize, "page-size", DefaultPageSize));

    /// <summary>Quantos registros pular para chegar nesta página.</summary>
    public long Offset => ((long)Page - 1) * PageSize;

    /// <summary>A mesma página, com o page-size reduzido ao limite operacional quando o pedido passa dele.</summary>
    public PageRequest WithLimit(int operationalLimit) =>
        PageSize > operationalLimit ? this with { PageSize = operationalLimit } : this;

    private static int ParseOne(string? raw, string name, int defaultValue)
    {
        if (raw is null)
        {
            return defaultValue;
        }

        if (!int.TryParse(raw, NumberStyles.None, CultureInfo.InvariantCulture, out var value) || value < 1)
        {
            throw OpenFinanceErrors.InvalidParameter($"O parâmetro '{name}' deve ser um número inteiro maior que zero.");
        }

        return value;
    }
}
