using System.Diagnostics;
using OpenFinance.Gateway.Headers;
using OpenFinance.Gateway.Routing;
using Yarp.ReverseProxy.Forwarder;

namespace OpenFinance.Gateway.Product;

/// <summary>Como terminou a chamada ao produto.</summary>
public enum ProductCallStatus
{
    /// <summary>O produto respondeu (com qualquer status HTTP).</summary>
    Responded,

    /// <summary>O produto não respondeu dentro do tempo da rota.</summary>
    Timeout,

    /// <summary>Conexão recusada, erro de rede ou resposta interrompida.</summary>
    Unavailable,

    /// <summary>O cliente desistiu da requisição antes da resposta.</summary>
    ClientAborted,
}

/// <summary>Resposta bruta do produto. Os cabeçalhos são os que o produto devolveu.</summary>
public sealed record ProductResult(
    ProductCallStatus Status,
    int StatusCode,
    ReadOnlyMemory<byte> Body,
    IHeaderDictionary Headers,
    TimeSpan Elapsed,
    string? Problem = null);

/// <summary>O que muda na requisição enviada ao produto: a query string validada e os cabeçalhos internos.</summary>
public sealed record ProductRequest(string Query, string InteractionId, string CustomerId, string BrandSlug);

/// <summary>
/// Cliente HTTP usado pelo YARP para chamar os produtos. É um tipo próprio para os testes
/// trocarem o destino por um produto falso em memória.
/// </summary>
public sealed class ProductInvoker(HttpMessageHandler handler) : HttpMessageInvoker(handler)
{
    /// <summary>Configuração recomendada pelo YARP: sem proxy, sem cookies, sem redirecionamento, sem descompressão.</summary>
    public static ProductInvoker CreateDefault() => new(new SocketsHttpHandler
    {
        UseProxy = false,
        AllowAutoRedirect = false,
        AutomaticDecompression = System.Net.DecompressionMethods.None,
        UseCookies = false,
        EnableMultipleHttp2Connections = true,
        ActivityHeadersPropagator = new ReverseProxyPropagator(DistributedContextPropagator.Current),
        ConnectTimeout = TimeSpan.FromSeconds(5),
    });
}

/// <summary>
/// Chama a API do produto com o IHttpForwarder do YARP: mesmo método, mesmo caminho, query string
/// já validada e só os três cabeçalhos internos do contrato. O corpo da resposta é lido inteiro, porque o gateway precisa
/// envolvê-lo no envelope.
/// </summary>
public sealed class ProductClient(IHttpForwarder forwarder, ProductInvoker invoker)
{
    public async Task<ProductResult> SendAsync(HttpContext context, GatewayRoute route, ProductRequest request)
    {
        var transformer = new CapturingTransformer(request);
        var config = new ForwarderRequestConfig { ActivityTimeout = route.Timeout };
        var started = Stopwatch.GetTimestamp();

        var error = await forwarder.SendAsync(context, route.ProductBaseAddress, invoker, config, transformer);

        var elapsed = Stopwatch.GetElapsedTime(started);
        var status = error switch
        {
            ForwarderError.None => transformer.Failure ?? ProductCallStatus.Responded,
            ForwarderError.RequestTimedOut => ProductCallStatus.Timeout,
            ForwarderError.RequestCanceled => ProductCallStatus.ClientAborted,
            _ => ProductCallStatus.Unavailable,
        };
        var problem = transformer.Problem ?? context.GetForwarderErrorFeature()?.Exception?.Message;
        return new ProductResult(status, transformer.StatusCode, transformer.Body, context.Response.Headers, elapsed, problem);
    }

    /// <summary>Ajusta a requisição ao contrato interno e guarda a resposta do produto em vez de copiá-la ao cliente.</summary>
    private sealed class CapturingTransformer(ProductRequest request) : HttpTransformer
    {
        public int StatusCode { get; private set; }

        public byte[] Body { get; private set; } = [];

        public ProductCallStatus? Failure { get; private set; }

        public string? Problem { get; private set; }

        public override ValueTask TransformRequestAsync(
            HttpContext httpContext, HttpRequestMessage proxyRequest, string destinationPrefix, CancellationToken cancellationToken)
        {
            // A base (que copiaria todos os cabeçalhos recebidos) não é chamada: o produto recebe só os
            // três cabeçalhos internos do contrato. Sem Accept-Encoding, o produto também não comprime o JSON.
            proxyRequest.RequestUri = RequestUtilities.MakeDestinationAddress(
                destinationPrefix, httpContext.Request.Path, new QueryString(request.Query));
            proxyRequest.Headers.TryAddWithoutValidation(GatewayHeaders.InteractionId, request.InteractionId);
            proxyRequest.Headers.TryAddWithoutValidation(GatewayHeaders.CustomerId, request.CustomerId);
            proxyRequest.Headers.TryAddWithoutValidation(GatewayHeaders.Brand, request.BrandSlug);
            return ValueTask.CompletedTask;
        }

        public override async ValueTask<bool> TransformResponseAsync(
            HttpContext httpContext, HttpResponseMessage? proxyResponse, CancellationToken cancellationToken)
        {
            // A base copia os cabeçalhos do produto para a resposta (sem os de conexão).
            await base.TransformResponseAsync(httpContext, proxyResponse, cancellationToken);
            if (proxyResponse is null)
            {
                return false;
            }

            StatusCode = (int)proxyResponse.StatusCode;
            try
            {
                Body = await proxyResponse.Content.ReadAsByteArrayAsync(cancellationToken);
            }
            catch (OperationCanceledException)
            {
                Failure = httpContext.RequestAborted.IsCancellationRequested ? ProductCallStatus.ClientAborted : ProductCallStatus.Timeout;
            }
            catch (Exception exception) when (exception is HttpRequestException or IOException)
            {
                Failure = ProductCallStatus.Unavailable;
                Problem = exception.Message;
            }

            // false: o YARP não copia o corpo; quem escreve a resposta é o gateway.
            return false;
        }
    }
}
