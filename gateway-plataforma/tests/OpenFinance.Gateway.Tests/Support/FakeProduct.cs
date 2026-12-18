using System.Collections.Concurrent;
using System.Globalization;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.TestHost;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;

namespace OpenFinance.Gateway.Tests.Support;

/// <summary>O que o produto falso recebeu do gateway em uma chamada.</summary>
public sealed record ProductCall(string Method, string Path, string Query, IReadOnlyDictionary<string, string> Headers);

/// <summary>
/// Produto falso: um servidor de teste que responde no formato do contrato interno
/// (só o conteúdo de data, cabeçalhos x-pagination-* nas rotas paginadas, erros de negócio sem meta).
/// </summary>
public sealed class FakeProduct : IAsyncDisposable
{
    public const string Base = "/open-banking/accounts/v2";
    public const string AccountId = "92792126019929279212650822221989319252576";

    public const string AccountJson =
        """{"brandName":"Dream Bank","companyCnpj":"21128159000166","type":"CONTA_DEPOSITO_A_VISTA","compeCode":"001","branchCode":"6272","number":"94088392","checkDigit":"4","accountId":"92792126019929279212650822221989319252576"}""";

    public const string IdentificationJson =
        """{"compeCode":"001","branchCode":"6272","number":"94088392","checkDigit":"4","type":"CONTA_DEPOSITO_A_VISTA","subtype":"INDIVIDUAL","currency":"BRL"}""";

    public const string BalancesJson =
        """{"availableAmount":{"amount":"1000.04","currency":"BRL"},"blockedAmount":{"amount":"0.00","currency":"BRL"},"automaticallyInvestedAmount":{"amount":"500.0000","currency":"BRL"},"updateDateTime":"2026-12-18T10:00:00Z"}""";

    public const string OverdraftLimitsJson =
        """{"overdraftContractedLimit":{"amount":"1000.00","currency":"BRL"},"overdraftUsedLimit":{"amount":"100.00","currency":"BRL"},"unarrangedOverdraftAmount":{"amount":"0.00","currency":"BRL"}}""";

    public const string TransactionJson =
        """{"transactionId":"TXpRMU9UQTROMWhZV2xSU1FUazJSMDl","completedAuthorisedPaymentType":"TRANSACAO_EFETIVADA","creditDebitType":"DEBITO","transactionName":"Transferencia Enviada","type":"PIX","transactionAmount":{"amount":"500.54","currency":"BRL"},"transactionDateTime":"2026-12-17T08:30:00.000Z","partieCnpjCpf":"43908445778","partiePersonType":"PESSOA_NATURAL","partieCompeCode":"001","partieBranchCode":"6272","partieNumber":"67890854360","partieCheckDigit":"4"}""";

    public const string NotFoundJson =
        """{"errors":[{"code":"NAO_ENCONTRADO","title":"Recurso não encontrado","detail":"O recurso solicitado não existe."}]}""";

    private readonly WebApplication _app;

    public FakeProduct()
    {
        var builder = WebApplication.CreateBuilder();
        builder.WebHost.UseTestServer();
        builder.Logging.ClearProviders();
        _app = builder.Build();
        _app.Run(HandleAsync);
        _app.Start();
    }

    /// <summary>Chamadas recebidas, na ordem.</summary>
    public ConcurrentQueue<ProductCall> Calls { get; } = new();

    /// <summary>Limite operacional de page-size do produto (o contrato permite menor que 1000).</summary>
    public int OperationalLimit { get; set; } = 1000;

    public int TotalRecords { get; set; } = 1;

    /// <summary>Quando definido, substitui a resposta padrão (para simular falhas).</summary>
    public Func<HttpContext, Task>? Override { get; set; }

    public HttpMessageHandler CreateHandler() => _app.GetTestServer().CreateHandler();

    public ValueTask DisposeAsync() => _app.DisposeAsync();

    public static Task WriteAsync(HttpContext context, int status, string body, string contentType = "application/json")
    {
        context.Response.StatusCode = status;
        context.Response.ContentType = contentType;
        return context.Response.WriteAsync(body);
    }

    private Task HandleAsync(HttpContext context)
    {
        var request = context.Request;
        Calls.Enqueue(new ProductCall(
            request.Method,
            request.Path.Value!,
            request.QueryString.Value ?? string.Empty,
            request.Headers.ToDictionary(header => header.Key, header => header.Value.ToString(), StringComparer.OrdinalIgnoreCase)));

        if (Override is not null)
        {
            return Override(context);
        }

        context.Response.Headers["x-product-trace"] = "produto-contas";
        var path = request.Path.Value!;
        if (path == $"{Base}/accounts")
        {
            return PaginatedAsync(context, AccountJson, withTotals: true);
        }

        if (path == $"{Base}/accounts/{AccountId}")
        {
            return WriteAsync(context, 200, IdentificationJson);
        }

        if (path == $"{Base}/accounts/{AccountId}/balances")
        {
            return WriteAsync(context, 200, BalancesJson);
        }

        if (path == $"{Base}/accounts/{AccountId}/overdraft-limits")
        {
            return WriteAsync(context, 200, OverdraftLimitsJson);
        }

        if (path == $"{Base}/accounts/{AccountId}/transactions" || path == $"{Base}/accounts/{AccountId}/transactions-current")
        {
            return PaginatedAsync(context, TransactionJson, withTotals: false);
        }

        // Recurso que não existe ou que o produto não oferta (ex.: reserved-balances): 404 de negócio, sem meta.
        return WriteAsync(context, 404, NotFoundJson);
    }

    /// <summary>Rotas com totais mandam os três cabeçalhos; transações mandam page-size e has-next.</summary>
    private Task PaginatedAsync(HttpContext context, string item, bool withTotals)
    {
        var requested = int.Parse(context.Request.Query["page-size"].ToString(), CultureInfo.InvariantCulture);
        var page = int.Parse(context.Request.Query["page"].ToString(), CultureInfo.InvariantCulture);
        var pageSize = Math.Min(requested, OperationalLimit);
        var totalPages = (int)Math.Ceiling(TotalRecords / (double)pageSize);
        context.Response.Headers["x-pagination-page-size"] = pageSize.ToString(CultureInfo.InvariantCulture);
        if (withTotals)
        {
            context.Response.Headers["x-pagination-total-records"] = TotalRecords.ToString(CultureInfo.InvariantCulture);
            context.Response.Headers["x-pagination-total-pages"] = totalPages.ToString(CultureInfo.InvariantCulture);
        }
        else
        {
            context.Response.Headers["x-pagination-has-next"] = page < totalPages ? "true" : "false";
        }

        return WriteAsync(context, 200, $"[{item}]");
    }
}
