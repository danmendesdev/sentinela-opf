// =====================================================================================
// EXEMPLO DE ENCAIXE. Este Program.cs existe só para o template compilar e rodar sozinho.
// No template base da instituição, NÃO copie este arquivo: copie as linhas marcadas com
// [Open Finance] para o Program.cs que o template base já traz.
// =====================================================================================
using OpenFinance.Product.Api.Contrato.Accounts;
using OpenFinance.Product.Api.Massa;
using OpenFinance.Product.Api.Produto;

var builder = WebApplication.CreateBuilder(args);

builder.Services.AddOpenFinanceAccounts(builder.Configuration);                        // [Open Finance] Contrato da família
builder.Services.AddProduto();                                                         // [Open Finance] fonte de dados do time
builder.Services.AddMassaDeDados(builder.Environment, builder.Configuration);          // [Open Finance] nada em Production

var app = builder.Build();

app.MapOpenFinanceAccounts();                                                          // [Open Finance] rotas da família
app.MapMassaDeDados();                                                                 // [Open Finance] nada em Production

app.Run();

/// <summary>Ponto de entrada visível para os testes de integração (WebApplicationFactory).</summary>
public partial class Program;
