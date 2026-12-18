using Microsoft.Extensions.Options;
using OpenFinance.Gateway.Configuration;
using OpenFinance.Gateway.ContractValidation;
using OpenFinance.Gateway.Tests.Support;

namespace OpenFinance.Gateway.Tests.Unit;

/// <summary>O validador de contrato precisa reprovar o que está errado, não só aprovar o que está certo.</summary>
public class ContractValidatorTests
{
    private const string Base = "/open-banking/accounts/v2";
    private const string Transactions = $"{Base}/accounts/{{accountId}}/transactions";
    private const string Links = "\"links\":{\"self\":\"https://api.dreambank.example/x\"}";
    private const string Date = "\"requestDateTime\":\"2026-12-18T13:20:05Z\"";
    private const string Meta11 = $"\"meta\":{{\"totalRecords\":1,\"totalPages\":1,{Date}}}";
    private const string ErrorItem = "{\"code\":\"X\",\"title\":\"t\",\"detail\":\"d\"}";
    private static readonly OpenApiSpec Spec = OpenApiSpec.Load(Path.Combine(AppContext.BaseDirectory, "contracts", "accounts.yaml"));

    private static ContractValidator Validator()
    {
        var options = new GatewayOptions();
        options.ContractValidation.Specs["accounts"] = "contracts/accounts.yaml";
        return new ContractValidator(Options.Create(options));
    }

    [Fact]
    public void Prefixo_do_servidor_vem_do_yaml() => Assert.Equal(Base, Spec.BasePath);

    [Fact]
    public void Envelope_conforme_e_valido()
    {
        var check = Spec.Check("GET", $"{Base}/accounts/{{id}}", 200, $"{{\"data\":{FakeProduct.IdentificationJson},{Links},{Meta11}}}");

        Assert.Equal(new ContractCheck("valid", []), check with { Problems = [] });
        Assert.Empty(check.Problems);
    }

    [Theory]
    [InlineData("get")]
    [InlineData("GET")]
    public void Metodo_e_comparado_sem_diferenciar_maiusculas(string method) =>
        Assert.Equal("valid", Spec.Check(method, $"{Base}/accounts", 200, $"{{\"data\":[],{Links},{Meta11}}}").Result);

    [Fact]
    public void Meta_sem_totais_em_rota_que_exige_totais_e_divergencia()
    {
        var check = Spec.Check("GET", $"{Base}/accounts", 200, $"{{\"data\":[],{Links},\"meta\":{{{Date}}}}}");

        Assert.Equal("divergent", check.Result);
        Assert.Equal("/meta (required): Required properties [\"totalRecords\",\"totalPages\"] are not present", Assert.Single(check.Problems));
    }

    [Fact]
    public void Totais_no_meta_ou_last_nos_links_de_transacoes_sao_divergencia_no_modo_estrito()
    {
        var withTotals = Spec.Check("GET", Transactions, 200, $"{{\"data\":[],{Links},{Meta11}}}");
        var withLast = Spec.Check("GET", Transactions, 200, $"{{\"data\":[],\"links\":{{\"self\":\"https://a/b\",\"last\":\"https://a/b\"}},\"meta\":{{{Date}}}}}");
        var ok = Spec.Check("GET", Transactions, 200, $"{{\"data\":[{FakeProduct.TransactionJson}],{Links},\"meta\":{{{Date}}}}}");

        Assert.Equal("divergent", withTotals.Result);
        Assert.Contains(withTotals.Problems, problem => problem.StartsWith("/meta", StringComparison.Ordinal));
        Assert.Equal("divergent", withLast.Result);
        Assert.Contains(withLast.Problems, problem => problem.StartsWith("/links", StringComparison.Ordinal));
        Assert.Equal("valid", ok.Result);
    }

    [Fact]
    public void Dado_do_produto_fora_do_padrao_do_yaml_e_divergencia()
    {
        var account = FakeProduct.AccountJson.Replace("\"compeCode\":\"001\"", "\"compeCode\":\"1\"");
        var check = Spec.Check("GET", $"{Base}/accounts", 200, $"{{\"data\":[{account}],{Links},{Meta11}}}");

        Assert.Equal("divergent", check.Result);
        Assert.StartsWith("/data/0/compeCode (pattern): ", Assert.Single(check.Problems));
    }

    [Fact]
    public void Erros_nao_sao_validados_no_modo_estrito_mas_precisam_do_formato()
    {
        var withExtra = Spec.Check("GET", $"{Base}/accounts", 404, $"{{\"errors\":[{ErrorItem}],{Meta11},\"extra\":1}}");
        var withoutErrors = Spec.Check("GET", $"{Base}/accounts", 404, $"{{{Meta11}}}");
        var metaOnlyDateOnTotalsRoute = Spec.Check("GET", $"{Base}/accounts", 422, $"{{\"errors\":[{ErrorItem}],\"meta\":{{{Date}}}}}");
        var metaOnlyDateOnTransactions = Spec.Check("GET", Transactions, 422, $"{{\"errors\":[{ErrorItem}],\"meta\":{{{Date}}}}}");

        Assert.Equal("valid", withExtra.Result);
        Assert.Equal("divergent", withoutErrors.Result);
        Assert.Equal("divergent", metaOnlyDateOnTotalsRoute.Result);
        Assert.Equal("valid", metaOnlyDateOnTransactions.Result);
    }

    [Fact]
    public void Status_sem_declaracao_propria_usa_a_resposta_default_do_yaml() =>
        Assert.Equal("valid", Spec.Check("GET", $"{Base}/accounts", 418, $"{{\"errors\":[{ErrorItem}],{Meta11}}}").Result);

    [Fact]
    public void Corpo_que_nao_e_json_e_divergencia() =>
        Assert.Equal(new ContractCheck("divergent", ["O corpo não é JSON válido."]).Problems, Spec.Check("GET", $"{Base}/accounts", 200, "<html>").Problems);

    [Theory]
    [InlineData("GET", Base + "/accounts/{id}/reserved-balances", "Operação GET /open-banking/accounts/v2/accounts/{id}/reserved-balances não existe no YAML.")]
    [InlineData("GET", Base + "/{**resto}", "Operação GET /open-banking/accounts/v2/{**resto} não existe no YAML.")]
    [InlineData("POST", Base + "/accounts", "Operação POST /open-banking/accounts/v2/accounts não existe no YAML.")]
    [InlineData("GET", "/open-banking/loans/v2/accounts", "Operação GET /open-banking/loans/v2/accounts não existe no YAML.")]
    [InlineData("GET", Base + "x/accounts", "Operação GET /open-banking/accounts/v2x/accounts não existe no YAML.")]
    [InlineData("GET", "/accounts", "Operação GET /accounts não existe no YAML.")]
    public void Operacao_que_nao_esta_no_yaml_e_pulada(string method, string pattern, string reason)
    {
        var check = Spec.Check(method, pattern, 200, "{}");

        Assert.Equal(("skipped", reason), (check.Result, Assert.Single(check.Problems)));
    }

    [Fact]
    public void Familia_sem_yaml_configurado_e_pulada_e_familia_configurada_e_validada()
    {
        var validator = Validator();

        var skipped = validator.Validate("loans", "GET", "/open-banking/loans/v2/contracts", 200, "{}");
        var divergent = validator.Validate("ACCOUNTS", "GET", $"{Base}/accounts", 200, "{}");
        var again = validator.Validate("accounts", "GET", $"{Base}/accounts", 200, $"{{\"data\":[],{Links},{Meta11}}}");

        Assert.Equal(("skipped", "Família 'loans' sem YAML configurado."), (skipped.Result, Assert.Single(skipped.Problems)));
        Assert.Equal("divergent", divergent.Result);
        Assert.Equal("/ (required): Required properties [\"data\",\"links\",\"meta\"] are not present".Replace("/ (", " ("), Assert.Single(divergent.Problems));
        Assert.Equal("valid", again.Result);
    }

    [Fact]
    public void Resultado_e_montado_a_partir_dos_problemas()
    {
        Assert.Equal("valid", ContractCheck.From([]).Result);
        Assert.Equal("divergent", ContractCheck.From(["x"]).Result);
        Assert.Equal(("skipped", "motivo"), (ContractCheck.Skip("motivo").Result, ContractCheck.Skip("motivo").Problems[0]));
        Assert.Equal(("valid", "divergent", "skipped"), (ContractCheck.Valid, ContractCheck.Divergent, ContractCheck.Skipped));
    }

    [Fact]
    public void Dois_yamls_carregados_no_mesmo_processo_nao_colidem()
    {
        var other = OpenApiSpec.Load(Path.Combine(AppContext.BaseDirectory, "contracts", "accounts.yaml"));
        var body = $"{{\"data\":[],{Links},{Meta11}}}";

        Assert.Equal("valid", Spec.Check("GET", $"{Base}/accounts", 200, body).Result);
        Assert.Equal("valid", other.Check("GET", $"{Base}/accounts", 200, body).Result);
    }
}
