using Microsoft.Extensions.DependencyInjection.Extensions;

namespace OpenFinance.Product.Api.Produto;

/// <summary>
/// Registro das dependências do Produto. Acrescente aqui o que a fonte de dados precisar.
/// Para outra família, registre aqui também a fonte de dados dela.
/// </summary>
public static class ProdutoExtensions
{
    public static IServiceCollection AddProduto(this IServiceCollection services)
    {
        // TryAdd: se a Massa já registrou a fonte fake (fora de Production), ela prevalece.
        services.TryAddScoped<IAccountsDataSource, AccountsDataSource>();
        return services;
    }
}
