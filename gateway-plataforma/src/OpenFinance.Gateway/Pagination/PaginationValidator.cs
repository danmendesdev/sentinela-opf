using System.Globalization;

namespace OpenFinance.Gateway.Pagination;

/// <summary>Página e tamanho de página, já validados.</summary>
public readonly record struct PageRequest(int Page, int PageSize);

/// <summary>Resultado da validação: a página pedida ou o status e o detalhe da recusa.</summary>
public sealed record PaginationResult(PageRequest? Page, int StatusCode, string? Detail)
{
    public bool IsValid => Page is not null;
}

/// <summary>
/// Validação de page e page-size pela regra do Open, antes de chamar o produto.
/// Padrões do YAML: page=1 e page-size=25. Máximo de page-size: 1000.
/// </summary>
public static class PaginationValidator
{
    public const string PageParameter = "page";
    public const string PageSizeParameter = "page-size";
    public const int DefaultPage = 1;
    public const int DefaultPageSize = 25;
    public const int MaxPageSize = 1000;

    /// <summary>Status para parâmetro malformado ou menor que 1. [validar] Código exato no padrão de erros do Open.</summary>
    public const int InvalidStatus = StatusCodes.Status400BadRequest;

    /// <summary>
    /// Status para page-size acima de 1000. O contrato interno propôs 400, mas o motor de conformidade
    /// oficial (módulo accounts_api_big-page-size) espera 422: o gateway segue o motor.
    /// </summary>
    public const int PageSizeTooLargeStatus = StatusCodes.Status422UnprocessableEntity;

    public static PaginationResult Validate(IQueryCollection query)
    {
        if (!TryRead(query, PageParameter, DefaultPage, out var page) || page < 1 || page > int.MaxValue)
        {
            return new PaginationResult(null, InvalidStatus, "O parâmetro page deve ser um número inteiro maior ou igual a 1.");
        }

        if (!TryRead(query, PageSizeParameter, DefaultPageSize, out var pageSize) || pageSize < 1)
        {
            return new PaginationResult(null, InvalidStatus, "O parâmetro page-size deve ser um número inteiro entre 1 e 1000.");
        }

        if (pageSize > MaxPageSize)
        {
            return new PaginationResult(null, PageSizeTooLargeStatus, "O parâmetro page-size não pode ser maior que 1000.");
        }

        return new PaginationResult(new PageRequest((int)page, (int)pageSize), StatusCodes.Status200OK, null);
    }

    /// <summary>Lê um inteiro sem sinal. Ausente vale o padrão; repetido, vazio ou não numérico é inválido.</summary>
    private static bool TryRead(IQueryCollection query, string name, int defaultValue, out long value)
    {
        value = defaultValue;
        if (!query.TryGetValue(name, out var values))
        {
            return true;
        }

        // Só dígitos, mas grande demais para long: continua sendo "maior que o máximo", não "malformado".
        var text = values.Count == 1 ? values[0]! : string.Empty;
        if (text.Length == 0 || !text.All(char.IsAsciiDigit))
        {
            return false;
        }

        if (!long.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out value))
        {
            value = long.MaxValue;
        }

        return true;
    }
}
