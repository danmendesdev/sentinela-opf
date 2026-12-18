namespace OpenFinance.Product.Api.Contrato.Pagination;

/// <summary>
/// Limite operacional de página, por rota (seção "OpenFinance:Pagination").
///
/// Regra do Open: o page-size máximo é 1000. A transmissora pode definir um limite menor; se o
/// pedido passar desse limite, ela responde com os dados usando o page-size do seu limite.
/// O gateway fica sabendo do tamanho usado pelo cabeçalho x-pagination-page-size.
///
/// Exemplo de configuração:
/// "OpenFinance": { "Pagination": { "OperationalLimits": { "transactions": 800 } } }
/// Rota sem configuração: 1000.
/// </summary>
public sealed class PaginationOptions
{
    public const string SectionName = "OpenFinance:Pagination";

    /// <summary>Máximo da especificação e valor de quem não configura nada.</summary>
    public const int SpecMaximum = 1000;

    /// <summary>
    /// Piso: enquanto houver mais de 25 registros a enviar, a especificação pede no mínimo 25 por
    /// página, então um limite operacional abaixo disso não é aceito.
    /// (Confirme na seção de paginação da especificação vigente.)
    /// </summary>
    public const int Minimum = 25;

    /// <summary>Nome da rota (ex.: "accounts", "transactions") → limite.</summary>
    public Dictionary<string, int> OperationalLimits { get; set; } = new(StringComparer.OrdinalIgnoreCase);

    /// <summary>Limite da rota, ou 1000 quando não há configuração para ela.</summary>
    public int LimitFor(string routeName) =>
        OperationalLimits.TryGetValue(routeName, out var limit) ? limit : SpecMaximum;

    /// <summary>Todo limite configurado precisa estar entre 25 e 1000.</summary>
    public bool IsValid() => OperationalLimits.Values.All(limit => limit is >= Minimum and <= SpecMaximum);
}
