namespace OpenFinance.Product.Api.Contrato.Formatting;

/// <summary>
/// "Hoje" para as regras de período da especificação é o dia no horário de Brasília.
/// O Brasil não tem horário de verão desde 2019, então o deslocamento é fixo em UTC-3.
/// Usar deslocamento fixo evita depender do pacote de fusos (tzdata) dentro do contêiner.
/// </summary>
public static class BusinessCalendar
{
    public static readonly TimeSpan BrasiliaOffset = TimeSpan.FromHours(-3);

    public static DateOnly Today(TimeProvider time) => ToBusinessDate(time.GetUtcNow());

    public static DateOnly ToBusinessDate(DateTimeOffset value) =>
        DateOnly.FromDateTime(value.ToOffset(BrasiliaOffset).DateTime);
}
