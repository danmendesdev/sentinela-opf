using OpenFinance.Gateway.ContractValidation;
using OpenFinance.Gateway.Tests.Support;

namespace OpenFinance.Gateway.Tests.Contract;

/// <summary>
/// Contrato: as respostas do gateway para accounts, validadas contra o YAML oficial (envelope completo).
/// Nas respostas 200 a validação é estrita: campo a mais ou com nome errado reprova.
/// </summary>
public class AccountsContractTests
{
    private const string Id = FakeProduct.AccountId;
    private const string Base = FakeProduct.Base;
    private static readonly OpenApiSpec Spec = OpenApiSpec.Load(Path.Combine(AppContext.BaseDirectory, "contracts", "accounts.yaml"));

    public static TheoryData<string, string, int> Responses => new()
    {
        // Sucesso em todos os recursos da família.
        { $"{Base}/accounts", $"{Base}/accounts", 200 },
        { $"{Base}/accounts?page=2&page-size=1000", $"{Base}/accounts", 200 },
        { $"{Base}/accounts/{Id}", $"{Base}/accounts/{{accountId}}", 200 },
        { $"{Base}/accounts/{Id}/balances", $"{Base}/accounts/{{accountId}}/balances", 200 },
        { $"{Base}/accounts/{Id}/overdraft-limits", $"{Base}/accounts/{{accountId}}/overdraft-limits", 200 },
        { $"{Base}/accounts/{Id}/transactions?page-size=1000", $"{Base}/accounts/{{accountId}}/transactions", 200 },
        { $"{Base}/accounts/{Id}/transactions?page=2", $"{Base}/accounts/{{accountId}}/transactions", 200 },
        { $"{Base}/accounts/{Id}/transactions-current", $"{Base}/accounts/{{accountId}}/transactions-current", 200 },
        // Erros de negócio do produto, com o meta acrescentado pelo gateway.
        { $"{Base}/accounts/conta-inexistente", $"{Base}/accounts/{{accountId}}", 404 },
        { $"{Base}/accounts/conta-inexistente/balances", $"{Base}/accounts/{{accountId}}/balances", 404 },
        { $"{Base}/accounts/conta-inexistente/transactions", $"{Base}/accounts/{{accountId}}/transactions", 404 },
        // Erros do próprio gateway.
        { $"{Base}/accounts?page=0", $"{Base}/accounts", 400 },
        { $"{Base}/accounts?page-size=1001", $"{Base}/accounts", 422 },
        { $"{Base}/accounts/{Id}/transactions?page-size=1001", $"{Base}/accounts/{{accountId}}/transactions", 422 },
        { $"{Base}/accounts/{Id}/transactions-current?fromBookingDate=2026-01-01", $"{Base}/accounts/{{accountId}}/transactions-current", 422 },
    };

    [Theory]
    [MemberData(nameof(Responses))]
    public async Task Resposta_do_gateway_segue_o_yaml_oficial(string url, string routePattern, int expectedStatus)
    {
        await using var factory = new GatewayFactory();
        factory.Product.OperationalLimit = 800;
        factory.Product.TotalRecords = 2000;
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), url);

        Assert.Equal(expectedStatus, (int)response.StatusCode);
        var check = Spec.Check("GET", routePattern, expectedStatus, body);
        Assert.True(check.Result == ContractCheck.Valid, $"{check.Result}: {string.Join(" | ", check.Problems)}\n{body}");
    }

    [Theory]
    [InlineData("accounts", 500, 500)]
    [InlineData("accounts/" + Id, 200, 500)]
    [InlineData("accounts/" + Id + "/transactions", 500, 500)]
    [InlineData("accounts/" + Id + "/transactions", -1, 504)]
    [InlineData("accounts", -1, 504)]
    public async Task Erros_500_e_504_do_gateway_seguem_o_yaml_oficial(string resource, int productStatus, int expectedStatus)
    {
        await using var factory = new GatewayFactory();
        factory.Product.Override = context => productStatus < 0
            ? Task.Delay(TimeSpan.FromSeconds(30), context.RequestAborted)
            : FakeProduct.WriteAsync(context, productStatus, "fora do contrato");
        var (response, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), $"{Base}/{resource}");

        Assert.Equal(expectedStatus, (int)response.StatusCode);
        var pattern = $"{Base}/{resource.Replace(Id, "{accountId}")}";
        var check = Spec.Check("GET", pattern, expectedStatus, body);
        Assert.True(check.Result == ContractCheck.Valid, $"{check.Result}: {string.Join(" | ", check.Problems)}\n{body}");
    }

    [Fact]
    public async Task O_404_generico_do_gateway_serve_nos_dois_schemas_de_erro_do_yaml()
    {
        await using var factory = new GatewayFactory();
        var (_, body) = await GatewayFactory.GetAsync(factory.CreateGatewayClient(), "/rota/que/nao/existe");

        Assert.Empty(Spec.ValidateBody("ResponseError", body, strict: false));
        Assert.Empty(Spec.ValidateBody("ResponseErrorMetaSingle", body, strict: false));
    }
}
