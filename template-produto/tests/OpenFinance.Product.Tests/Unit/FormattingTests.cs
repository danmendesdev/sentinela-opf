using System.Text.Json;
using Microsoft.Extensions.Time.Testing;
using OpenFinance.Product.Api.Contrato.Formatting;

namespace OpenFinance.Product.Tests.Unit;

public sealed class FormattingTests
{
    [Theory]
    [InlineData("0", "0.00")]
    [InlineData("1", "1.00")]
    [InlineData("1.5", "1.50")]
    [InlineData("1.234", "1.234")]
    [InlineData("1.23456", "1.2346")]
    [InlineData("1.23455", "1.2346")]
    [InlineData("1.23454", "1.2345")]
    [InlineData("-0.00001", "0.00")]
    [InlineData("-12.3", "-12.30")]
    [InlineData("999999999999999.9999", "999999999999999.9999")]
    [InlineData("-999999999999999.9999", "-999999999999999.9999")]
    public void Valor_vira_texto_com_2_a_4_casas(string amount, string expected)
    {
        Assert.True(MoneyFormatter.TryFormat(decimal.Parse(amount, System.Globalization.CultureInfo.InvariantCulture), allowNegative: true, out var formatted));
        Assert.Equal(expected, formatted);
    }

    [Theory]
    [InlineData("1000000000000000", true)]
    [InlineData("-1000000000000000", true)]
    [InlineData("-0.01", false)]
    [InlineData("-0.0001", false)]
    public void Valor_que_nao_cabe_no_formato_e_recusado_sem_texto(string amount, bool allowNegative)
    {
        Assert.False(MoneyFormatter.TryFormat(decimal.Parse(amount, System.Globalization.CultureInfo.InvariantCulture), allowNegative, out var formatted));
        Assert.Null(formatted);
    }

    [Fact]
    public void Zero_e_aceito_em_campo_sem_sinal()
    {
        Assert.True(MoneyFormatter.TryFormat(0m, allowNegative: false, out var zero));
        Assert.Equal("0.00", zero);
        Assert.True(MoneyFormatter.TryFormat(-0.00001m, allowNegative: false, out var negativeZero));
        Assert.Equal("0.00", negativeZero);
    }

    [Fact]
    public void Datas_saem_em_utc_com_z()
    {
        var value = new DateTimeOffset(2026, 1, 15, 22, 30, 5, 374, TimeSpan.FromHours(-3));
        Assert.Equal("2026-01-16T01:30:05Z", OpenFinanceDateTime.Format(value));
        Assert.Equal("2026-01-16T01:30:05.374Z", OpenFinanceDateTime.FormatWithMilliseconds(value));
    }

    [Theory]
    [InlineData("2026-01-15", true)]
    [InlineData("2026-1-15", false)]
    [InlineData("15/01/2026", false)]
    [InlineData("2026-02-30", false)]
    [InlineData("", false)]
    [InlineData(null, false)]
    public void Data_de_filtro_so_no_formato_iso(string? text, bool expected)
    {
        Assert.Equal(expected, OpenFinanceDateTime.TryParseDate(text, out var date));
        if (expected)
        {
            Assert.Equal(new DateOnly(2026, 1, 15), date);
        }
    }

    [Fact]
    public void Hoje_e_o_dia_de_brasilia()
    {
        // 02:59 UTC ainda é o dia anterior em Brasília; 03:00 UTC já é o dia seguinte.
        Assert.Equal(new DateOnly(2026, 1, 14), BusinessCalendar.ToBusinessDate(new DateTimeOffset(2026, 1, 15, 2, 59, 0, TimeSpan.Zero)));
        Assert.Equal(new DateOnly(2026, 1, 15), BusinessCalendar.ToBusinessDate(new DateTimeOffset(2026, 1, 15, 3, 0, 0, TimeSpan.Zero)));
        Assert.Equal(TimeSpan.FromHours(-3), BusinessCalendar.BrasiliaOffset);

        var time = new FakeTimeProvider(new DateTimeOffset(2026, 3, 1, 1, 0, 0, TimeSpan.Zero));
        Assert.Equal(new DateOnly(2026, 2, 28), BusinessCalendar.Today(time));
    }

    [Theory]
    [InlineData("a", true)]
    [InlineData("A1-b2", true)]
    [InlineData("-abc", false)]
    [InlineData("abc_def", false)]
    [InlineData("abc\n", false)]
    [InlineData("", false)]
    [InlineData(null, false)]
    public void Identificador_de_recurso_segue_o_padrao_do_yaml(string? value, bool expected) =>
        Assert.Equal(expected, SpecFormats.IsResourceId(value));

    [Fact]
    public void Identificador_de_recurso_tem_no_maximo_100_caracteres()
    {
        Assert.True(SpecFormats.IsResourceId(new string('a', 100)));
        Assert.False(SpecFormats.IsResourceId(new string('a', 101)));
    }

    [Theory]
    [InlineData("123", 3, 3, true)]
    [InlineData("12", 3, 3, false)]
    [InlineData("1234", 3, 3, false)]
    [InlineData("12a", 3, 3, false)]
    [InlineData("١٢٣", 3, 3, false)]
    [InlineData("12345678", 8, 20, true)]
    [InlineData("12345678901234567890", 8, 20, true)]
    [InlineData("123456789012345678901", 8, 20, false)]
    [InlineData("1234567", 8, 20, false)]
    [InlineData(null, 1, 3, false)]
    public void Somente_digitos_dentro_dos_limites(string? value, int min, int max, bool expected) =>
        Assert.Equal(expected, SpecFormats.IsDigits(value, min, max));

    [Theory]
    [InlineData("BRL", true)]
    [InlineData("brl", false)]
    [InlineData("BR", false)]
    [InlineData("BRLL", false)]
    [InlineData("BR1", false)]
    [InlineData(null, false)]
    public void Moeda_iso_4217(string? value, bool expected) => Assert.Equal(expected, SpecFormats.IsCurrency(value));

    [Fact]
    public void Json_omite_nulos_e_usa_nomes_da_spec()
    {
        var json = JsonSerializer.Serialize(new { Nome = "x", Vazio = (string?)null }, OpenFinanceJson.Options);
        Assert.Equal("{\"nome\":\"x\"}", json);
        Assert.Equal("application/json; charset=utf-8", OpenFinanceJson.ErrorContentType);
    }
}
