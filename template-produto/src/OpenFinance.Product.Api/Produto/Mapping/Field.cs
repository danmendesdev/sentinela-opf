using OpenFinance.Product.Api.Contrato.Accounts;
using OpenFinance.Product.Api.Contrato.Errors;
using OpenFinance.Product.Api.Contrato.Formatting;
using OpenFinance.Product.Api.Produto.Domain;

namespace OpenFinance.Product.Api.Produto.Mapping;

/// <summary>
/// Conferências de campo usadas pelo <see cref="AccountsMapper"/>. Nenhuma delas corrige o dado:
/// ou o valor está no formato da especificação, ou vira <see cref="ProductDataException"/>.
/// As mensagens citam o campo, nunca o valor (o valor pode ser dado pessoal).
/// </summary>
public static class Field
{
    public static string Text(string? value, string field, int maxLength)
    {
        if (string.IsNullOrWhiteSpace(value))
        {
            throw ProductDataException.Missing(field);
        }

        if (value.Length > maxLength)
        {
            throw ProductDataException.Invalid(field, $"mais de {maxLength} caracteres");
        }

        return value;
    }

    public static string Digits(string? value, string field, int minLength, int maxLength)
    {
        if (string.IsNullOrEmpty(value))
        {
            throw ProductDataException.Missing(field);
        }

        return SpecFormats.IsDigits(value, minLength, maxLength)
            ? value
            : throw ProductDataException.Invalid(field, DigitsRule(minLength, maxLength));
    }

    public static string? OptionalDigits(string? value, string field, int minLength, int maxLength) =>
        value is null ? null : Digits(value, field, minLength, maxLength);

    /// <summary>CPF (11 dígitos) ou CNPJ (14 dígitos), sem máscara.</summary>
    public static string? OptionalDocument(string? value, string field)
    {
        if (value is null)
        {
            return null;
        }

        return SpecFormats.IsDigits(value, 11, 11) || SpecFormats.IsDigits(value, 14, 14)
            ? value
            : throw ProductDataException.Invalid(field, "deve ter 11 (CPF) ou 14 (CNPJ) dígitos");
    }

    /// <summary>Dígito verificador: exatamente 1 caractere.</summary>
    public static string CheckDigit(string? value, string field)
    {
        if (string.IsNullOrEmpty(value))
        {
            throw ProductDataException.Missing(field);
        }

        return value.Length == 1 ? value : throw ProductDataException.Invalid(field, "deve ter 1 caractere");
    }

    public static string ResourceId(string? value, string field)
    {
        if (string.IsNullOrEmpty(value))
        {
            throw ProductDataException.Missing(field);
        }

        return SpecFormats.IsResourceId(value)
            ? value
            : throw ProductDataException.Invalid(field, "fora do padrão ^[a-zA-Z0-9][a-zA-Z0-9-]{0,99}$");
    }

    public static string Currency(string? value, string field)
    {
        if (string.IsNullOrEmpty(value))
        {
            throw ProductDataException.Missing(field);
        }

        return SpecFormats.IsCurrency(value)
            ? value
            : throw ProductDataException.Invalid(field, "moeda fora do padrão ISO-4217 (3 letras maiúsculas)");
    }

    public static string Enum<TEnum>(TEnum? value, IReadOnlyDictionary<TEnum, string> names, string field)
        where TEnum : struct, System.Enum
    {
        if (value is null)
        {
            throw ProductDataException.Missing(field);
        }

        return names.TryGetValue(value.Value, out var name)
            ? name
            : throw ProductDataException.Invalid(field, "valor sem correspondência na especificação");
    }

    public static string? OptionalEnum<TEnum>(TEnum? value, IReadOnlyDictionary<TEnum, string> names, string field)
        where TEnum : struct, System.Enum =>
        value is null ? null : Enum(value, names, field);

    /// <summary>Valor monetário obrigatório.</summary>
    public static AmountDto Amount(Money? money, string field, bool allowNegative)
    {
        if (money is null)
        {
            throw ProductDataException.Missing(field);
        }

        if (money.Amount is not { } amount)
        {
            throw ProductDataException.Missing($"{field}.amount");
        }

        var currency = Currency(money.Currency, $"{field}.currency");
        if (!MoneyFormatter.TryFormat(amount, allowNegative, out var formatted))
        {
            throw ProductDataException.Invalid($"{field}.amount",
                allowNegative ? "mais de 15 dígitos inteiros" : "negativo ou com mais de 15 dígitos inteiros");
        }

        return new AmountDto(formatted, currency);
    }

    /// <summary>Valor monetário opcional e não negativo (limites). Se vier, precisa vir completo.</summary>
    public static AmountDto? OptionalAmount(Money? money, string field) =>
        money is null ? null : Amount(money, field, allowNegative: false);

    private static string DigitsRule(int minLength, int maxLength) =>
        minLength == maxLength
            ? $"deve ter {minLength} dígitos"
            : $"deve ter de {minLength} a {maxLength} dígitos";
}
