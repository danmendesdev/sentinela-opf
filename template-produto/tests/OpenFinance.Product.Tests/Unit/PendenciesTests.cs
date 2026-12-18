using System.Text.Json;
using OpenFinance.Product.Api.Massa;
using Xunit.Abstractions;

namespace OpenFinance.Product.Tests.Unit;

/// <summary>
/// A LISTA DE PENDÊNCIAS DO TIME. Compara os cenários do arquivo da família (gerado do motor de
/// conformidade) com os que o time registrou em Massa/. A saída do primeiro teste é a lista.
///
/// Quando a plataforma mandar um arquivo novo, ou quando você trocar de família, rode:
///   dotnet test --filter "FullyQualifiedName~PendenciesTests" --logger "console;verbosity=detailed"
/// </summary>
public sealed class PendenciesTests(ITestOutputHelper output)
{
    private static ScenarioPendencies Compute() =>
        ScenarioPendencies.Compute(ScenarioCatalog.LoadEmbedded(), new ScenarioRegistry([new AccountsScenarios()]));

    [Fact]
    public void Todo_cenario_que_pede_massa_esta_implementado_ou_declarado_pendente()
    {
        var report = Compute();
        output.WriteLine(report.Describe());

        Assert.True(report.Missing.Count == 0,
            "Cenários do arquivo sem massa e sem pendência declarada. Implemente (registry.Implement) ou declare o motivo (registry.Pending):"
            + Environment.NewLine + string.Join(Environment.NewLine, report.Missing.Select(module => $"  - {module}")));
    }

    [Fact]
    public void Nenhum_registro_aponta_para_cenario_que_nao_existe_no_arquivo()
    {
        var report = Compute();

        Assert.True(report.Orphans.Count == 0,
            "Nomes registrados que não existem no arquivo da família (nome errado, ou o motor removeu o cenário):"
            + Environment.NewLine + string.Join(Environment.NewLine, report.Orphans.Select(module => $"  - {module}")));
    }

    [Fact]
    public void Todos_os_cenarios_de_produto_do_plano_vigente_estao_no_arquivo()
    {
        var catalog = ScenarioCatalog.LoadEmbedded();
        var current = catalog.Scenarios.Where(scenario => scenario.TestPlans?.Contains("accounts_test-plan_v2-5-1") == true).ToList();

        Assert.Equal(10, current.Count);
        Assert.Equal(9, current.Count(scenario => scenario.Category == "produto"));
    }

    [Fact]
    public void Guia_html_mostra_os_mesmos_cenarios_e_pendencias_do_codigo()
    {
        var html = File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "docs", "guia.html"));
        var catalogFile = File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "catalogs", "accounts.json"));

        Assert.True(Normalize(Block(html, "dados-cenarios")) == Normalize(catalogFile),
            "docs/guia.html está desatualizado: copie o conteúdo de Massa/Catalogs/accounts.json para o bloco <script id=\"dados-cenarios\">.");

        var pending = JsonSerializer.Deserialize<Dictionary<string, string>>(Block(html, "dados-pendencias"))!;
        Assert.Equal(
            Compute().DeclaredPending.OrderBy(pair => pair.Key, StringComparer.Ordinal),
            pending.OrderBy(pair => pair.Key, StringComparer.Ordinal));
    }

    private static string Block(string html, string id)
    {
        var open = $"<script type=\"application/json\" id=\"{id}\">";
        var start = html.IndexOf(open, StringComparison.Ordinal);
        Assert.True(start >= 0, $"Bloco {id} não encontrado em docs/guia.html.");
        start += open.Length;
        return html[start..html.IndexOf("</script>", start, StringComparison.Ordinal)];
    }

    private static string Normalize(string json)
    {
        using var document = JsonDocument.Parse(json);
        return JsonSerializer.Serialize(document.RootElement);
    }
}
