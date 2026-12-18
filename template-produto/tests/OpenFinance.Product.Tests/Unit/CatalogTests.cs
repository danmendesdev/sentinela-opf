using OpenFinance.Product.Api.Massa;

namespace OpenFinance.Product.Tests.Unit;

/// <summary>O mecanismo genérico de cenários: leitura do arquivo da família e registro.</summary>
public sealed class CatalogTests
{
    private const string OtherFamily = """
        {
          // comentário é aceito
          "family": "credit-cards",
          "scenarios": [
            { "module": "cards_core", "description": "d", "expected": "200", "category": "produto", "needsData": true },
            { "module": "cards_headers", "description": "d", "expected": ["x-v", "200"], "category": "gateway", "needsData": null },
            { "module": "cards_vazio", "category": "produto", "needsData": "  " },
            { "module": "cards_falso", "category": "produto", "needsData": false },
          ]
        }
        """;

    [Fact]
    public void Arquivo_da_familia_embutido_carrega()
    {
        var catalog = ScenarioCatalog.LoadEmbedded();

        Assert.Equal(["accounts"], catalog.Families);
        Assert.NotEmpty(catalog.Scenarios);
        Assert.All(catalog.Scenarios, scenario =>
        {
            Assert.Equal("accounts", scenario.Family);
            Assert.False(string.IsNullOrWhiteSpace(scenario.Module));
            Assert.Contains(scenario.Category, new[] { "produto", "gateway", "seguranca" });
            Assert.NotEmpty(scenario.ExpectedItems);
        });
        Assert.NotNull(catalog.Find("accounts_api_core_test-module_v2-5-1"));
        Assert.Null(catalog.Find("ACCOUNTS_API_CORE_TEST-MODULE_V2-5-1"));
    }

    [Fact]
    public void Formato_do_arquivo_aceita_texto_lista_e_booleano()
    {
        var catalog = ScenarioCatalog.Parse(OtherFamily);

        var core = catalog.Find("cards_core")!;
        Assert.Equal("credit-cards", core.Family);
        Assert.True(core.RequiresData);
        Assert.Null(core.NeedsDataText);
        Assert.Equal(["200"], core.ExpectedItems);
        Assert.Equal("d", core.Description);
        Assert.False(core.Mixed);

        var headers = catalog.Find("cards_headers")!;
        Assert.False(headers.RequiresData);
        Assert.Equal(["x-v", "200"], headers.ExpectedItems);
        Assert.Equal("gateway", headers.Category);

        Assert.False(catalog.Find("cards_vazio")!.RequiresData);
        Assert.Empty(catalog.Find("cards_vazio")!.ExpectedItems);
        Assert.False(catalog.Find("cards_falso")!.RequiresData);
    }

    [Fact]
    public void Varias_familias_convivem_no_mesmo_catalogo()
    {
        var accounts = """{ "family": "accounts", "scenarios": [ { "module": "a1", "category": "produto", "needsData": "uma conta" } ] }""";
        var catalog = ScenarioCatalog.Parse(accounts, OtherFamily);

        Assert.Equal(["accounts", "credit-cards"], catalog.Families);
        Assert.Equal(5, catalog.Scenarios.Count);
        Assert.Equal("uma conta", catalog.Find("a1")!.NeedsDataText);
        Assert.True(catalog.Find("a1")!.RequiresData);
    }

    [Theory]
    [InlineData("null", "Arquivo de cenários vazio.")]
    [InlineData("""{ "scenarios": [] }""", "Arquivo de cenários sem 'family'.")]
    [InlineData("""{ "family": " ", "scenarios": [] }""", "Arquivo de cenários sem 'family'.")]
    [InlineData("""{ "family": "x" }""", "Arquivo da família 'x' sem a lista 'scenarios'.")]
    [InlineData("""{ "family": "x", "scenarios": [ { "category": "produto" } ] }""", "Família 'x': todo cenário precisa de 'module' e 'category'.")]
    [InlineData("""{ "family": "x", "scenarios": [ { "module": "m" } ] }""", "Família 'x': todo cenário precisa de 'module' e 'category'.")]
    [InlineData("""{ "family": "x", "scenarios": [ { "module": "m", "category": "produto" }, { "module": "m", "category": "gateway" } ] }""", "Cenário 'm' aparece mais de uma vez.")]
    public void Arquivo_com_problema_derruba_a_carga_com_a_mensagem(string json, string message)
    {
        var error = Assert.Throws<InvalidOperationException>(() => ScenarioCatalog.Parse(json));
        Assert.Equal(message, error.Message);
    }

    [Fact]
    public void Assembly_sem_arquivo_de_cenarios_e_erro()
    {
        var error = Assert.Throws<InvalidOperationException>(() => ScenarioCatalog.LoadEmbedded(typeof(CatalogTests).Assembly));
        Assert.Equal("Nenhum arquivo de cenários em Massa/Catalogs/.", error.Message);
    }

    [Fact]
    public async Task Registro_guarda_como_montar_cada_cenario()
    {
        var registry = new ScenarioRegistry()
            .Implement("a", (context, _) => Task.FromResult(new ScenarioResult([context.CustomerId])))
            .Pending("b", "depende de outro time");

        Assert.Equal(["a"], registry.Implemented);
        Assert.Equal("depende de outro time", registry.PendingReasons["b"]);
        Assert.Null(registry.Find("b"));
        Assert.Null(registry.Find("A"));

        var result = await registry.Find("a")!(new ScenarioContext("cliente-1", DateTimeOffset.UnixEpoch, null!), CancellationToken.None);
        Assert.Equal(["cliente-1"], result.ResourceIds);
    }

    [Fact]
    public void Registro_recusa_nome_repetido_ou_vazio()
    {
        ScenarioSetup setup = (_, _) => Task.FromResult(new ScenarioResult([]));
        var registry = new ScenarioRegistry().Implement("a", setup).Pending("b", "motivo");

        Assert.Equal("Cenário 'a' registrado mais de uma vez.", Assert.Throws<InvalidOperationException>(() => registry.Implement("a", setup)).Message);
        Assert.Throws<InvalidOperationException>(() => registry.Pending("a", "motivo"));
        Assert.Throws<InvalidOperationException>(() => registry.Implement("b", setup));
        Assert.Throws<InvalidOperationException>(() => registry.Pending("b", "outro"));
        Assert.Throws<ArgumentException>(() => registry.Implement(" ", setup));
        Assert.Throws<ArgumentNullException>(() => registry.Implement("c", null!));
        Assert.Throws<ArgumentException>(() => registry.Pending(" ", "motivo"));
        Assert.Throws<ArgumentException>(() => registry.Pending("c", " "));
    }

    [Fact]
    public void Comparacao_separa_pronto_pendente_faltando_e_orfao()
    {
        var catalog = ScenarioCatalog.Parse(OtherFamily, """
            { "family": "accounts", "scenarios": [
              { "module": "a_pronto", "category": "produto", "needsData": "x" },
              { "module": "a_pendente", "category": "produto", "needsData": "x" },
              { "module": "a_faltando", "category": "seguranca", "mixed": true, "needsData": "x" } ] }
            """);
        var registry = new ScenarioRegistry()
            .Implement("a_pronto", (_, _) => Task.FromResult(new ScenarioResult([])))
            .Implement("nome_errado", (_, _) => Task.FromResult(new ScenarioResult([])))
            .Pending("a_pendente", "aguardando ambiente")
            .Pending("pendente_orfao", "sobrou");

        var report = ScenarioPendencies.Compute(catalog, registry);

        Assert.Equal(["a_pronto"], report.Implemented);
        Assert.Equal("aguardando ambiente", Assert.Single(report.DeclaredPending).Value);
        Assert.Equal(["cards_core", "a_faltando"], report.Missing);
        Assert.Equal(["nome_errado", "pendente_orfao"], report.Orphans);

        var text = report.Describe();
        Assert.Contains("Cenários com massa pronta: 1", text);
        Assert.Contains("Pendentes declarados: 1", text);
        Assert.Contains("  - a_pendente: aguardando ambiente", text);
        Assert.Contains("Sem registro (FALTA implementar ou declarar): 2", text);
        Assert.Contains("  - a_faltando", text);
        Assert.Contains("Registrados que não existem no arquivo: 2", text);
        Assert.Contains("  - nome_errado", text);
    }

    [Fact]
    public void Estado_da_massa_de_cada_cenario()
    {
        var catalog = ScenarioCatalog.Parse(OtherFamily);
        var registry = new ScenarioRegistry()
            .Implement("cards_headers", (_, _) => Task.FromResult(new ScenarioResult([])))
            .Pending("cards_falso", "motivo");

        Assert.Equal("pronta", MassaExtensions.StatusOf(catalog.Find("cards_headers")!, registry));
        Assert.Equal("pendente", MassaExtensions.StatusOf(catalog.Find("cards_falso")!, registry));
        Assert.Equal("sem-registro", MassaExtensions.StatusOf(catalog.Find("cards_core")!, registry));
        Assert.Equal("nao-precisa", MassaExtensions.StatusOf(catalog.Find("cards_vazio")!, registry));
    }
}
