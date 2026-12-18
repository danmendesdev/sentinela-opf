using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.FileProviders;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Options;
using OpenFinance.Product.Api.Contrato.Accounts;
using OpenFinance.Product.Api.Contrato.Gateway;
using OpenFinance.Product.Api.Contrato.Pagination;
using OpenFinance.Product.Api.Massa;
using OpenFinance.Product.Api.Produto;

namespace OpenFinance.Product.Tests.Unit;

/// <summary>Configuração errada é acusada na subida (ValidateOnStart), com a mensagem do problema.</summary>
public sealed class StartupConfigurationTests
{
    private static IConfiguration Config(params (string Key, string? Value)[] settings) =>
        new ConfigurationBuilder().AddInMemoryCollection(settings.Select(item => KeyValuePair.Create(item.Key, item.Value))).Build();

    private static ServiceProvider Contrato(params (string Key, string? Value)[] settings) =>
        new ServiceCollection().AddOpenFinanceAccounts(Config(settings)).BuildServiceProvider();

    [Theory]
    [InlineData("24")]
    [InlineData("1001")]
    public void Limite_operacional_fora_de_25_a_1000_e_configuracao_invalida(string limit)
    {
        using var services = Contrato(("OpenFinance:Pagination:OperationalLimits:transactions", limit));

        var error = Assert.Throws<OptionsValidationException>(() => services.GetRequiredService<IOptions<PaginationOptions>>().Value);
        Assert.Equal("OpenFinance:Pagination:OperationalLimits: cada limite deve estar entre 25 e 1000.", Assert.Single(error.Failures));
    }

    [Fact]
    public void Limite_operacional_e_lido_da_configuracao_por_rota()
    {
        using var services = Contrato(("OpenFinance:Pagination:OperationalLimits:transactions", "800"));

        var options = services.GetRequiredService<IOptions<PaginationOptions>>().Value;
        Assert.Equal(800, options.LimitFor("transactions"));
        Assert.Equal(1000, options.LimitFor("accounts"));
    }

    [Fact]
    public void Marca_incompleta_e_configuracao_invalida()
    {
        using var services = Contrato(("OpenFinance:Brands:outra:Name", "Sem CNPJ"));

        var error = Assert.Throws<OptionsValidationException>(() => services.GetRequiredService<IOptions<BrandsOptions>>().Value);
        Assert.Equal("OpenFinance:Brands: cada marca precisa de Name (até 80 caracteres) e CompanyCnpj (14 dígitos).", Assert.Single(error.Failures));
    }

    [Fact]
    public void Marcas_e_recursos_sao_lidos_da_configuracao()
    {
        using var services = Contrato(
            ("OpenFinance:Brands:dream-bank:Name", "Dream Bank"),
            ("OpenFinance:Brands:dream-bank:CompanyCnpj", "11222333000181"),
            ("OpenFinance:Resources:overdraft-limits:Offered", "false"));

        Assert.Equal("11222333000181", services.GetRequiredService<IOptions<BrandsOptions>>().Value.Resolve("Dream-Bank").CompanyCnpj);
        Assert.False(services.GetRequiredService<IOptions<ResourcesOptions>>().Value.IsOffered("overdraft-limits"));
        Assert.Same(TimeProvider.System, services.GetRequiredService<TimeProvider>());
    }

    [Fact]
    public void Registrar_o_contrato_duas_vezes_e_seguro()
    {
        var services = new ServiceCollection();
        services.AddOpenFinanceAccounts(Config());
        var count = services.Count;
        services.AddOpenFinanceAccounts(Config());

        Assert.Equal(count, services.Count);
    }

    [Theory]
    [InlineData(null)]
    [InlineData("  ")]
    public void Massa_ligada_sem_chave_impede_a_api_de_subir(string? key)
    {
        var error = Assert.Throws<InvalidOperationException>(() => new ServiceCollection()
            .AddMassaDeDados(new FakeEnvironment("Development"), Config(("Massa:Enabled", "true"), ("Massa:AccessKey", key))));
        Assert.Equal("Massa:Enabled=true exige Massa:AccessKey (a chave das rotas /_massa).", error.Message);
    }

    [Fact]
    public void Em_production_a_massa_nao_registra_nada_nem_reclama_da_chave()
    {
        var services = new ServiceCollection()
            .AddMassaDeDados(new FakeEnvironment("Production"), Config(("Massa:Enabled", "true")));
        Assert.Empty(services);

        var off = new ServiceCollection().AddMassaDeDados(new FakeEnvironment("Staging"), Config());
        Assert.Empty(off);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void Fonte_fake_substitui_a_do_produto_em_qualquer_ordem_de_registro(bool produtoFirst)
    {
        var config = Config(("Massa:Enabled", "true"), ("Massa:AccessKey", "k"));
        var services = new ServiceCollection();
        if (produtoFirst)
        {
            services.AddProduto().AddMassaDeDados(new FakeEnvironment("Development"), config);
        }
        else
        {
            services.AddMassaDeDados(new FakeEnvironment("Development"), config).AddProduto();
        }

        using var provider = services.BuildServiceProvider();
        Assert.IsType<FakeAccountsDataSource>(Assert.Single(provider.GetServices<IAccountsDataSource>()));
        Assert.Equal("accounts", Assert.Single(provider.GetServices<IScenarioFamily>()).Family);
        Assert.NotEmpty(provider.GetRequiredService<ScenarioRegistry>().Implemented);
        Assert.NotEmpty(provider.GetRequiredService<ScenarioCatalog>().Scenarios);
    }

    private sealed class FakeEnvironment(string name) : IHostEnvironment
    {
        public string EnvironmentName { get; set; } = name;

        public string ApplicationName { get; set; } = "tests";

        public string ContentRootPath { get; set; } = AppContext.BaseDirectory;

        public IFileProvider ContentRootFileProvider { get; set; } = new NullFileProvider();
    }
}
