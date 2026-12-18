using System.Diagnostics;
using System.Text;
using Microsoft.Extensions.Options;
using OpenFinance.Gateway.Brands;
using OpenFinance.Gateway.Configuration;
using OpenFinance.Gateway.Envelope;
using OpenFinance.Gateway.Errors;
using OpenFinance.Gateway.Headers;
using OpenFinance.Gateway.Observability;
using OpenFinance.Gateway.Pagination;
using OpenFinance.Gateway.Product;
using OpenFinance.Gateway.Routing;
using OpenFinance.Gateway.Storage;

namespace OpenFinance.Gateway;

/// <summary>
/// O caminho de uma requisição no gateway: rota → marca → cliente → paginação → período → produto → envelope →
/// cabeçalhos do ecossistema → métricas → fila da guarda.
/// </summary>
public sealed class GatewayEndpoint(
    RouteTable routes,
    BrandResolver brands,
    ProductClient productClient,
    GatewayMetrics metrics,
    InteractionQueue queue,
    TimeProvider time,
    IOptions<GatewayOptions> options,
    ILogger<GatewayEndpoint> logger)
{
    private readonly string _customerIdHeaderName = options.Value.CustomerIdHeaderName;

    public const string SuccessContentType = "application/json";
    public const string ErrorContentType = "application/json; charset=utf-8";

    public async Task HandleAsync(HttpContext context)
    {
        var started = Stopwatch.GetTimestamp();
        var now = time.GetUtcNow();
        var request = context.Request;
        var interactionId = GatewayHeaders.ResolveInteractionId(request.Headers);
        var path = request.Path.ToUriComponent();

        var route = routes.Match(request.Method, path);
        Brand? brand = null;
        PageRequest? requested = null;
        ProductResult? product = null;
        GatewayResponse response;

        if (route is null)
        {
            response = GatewayResponse.Error(StatusCodes.Status404NotFound, GatewayErrors.RouteNotFound, Outcomes.RouteNotFound, includeTotals: true, now);
        }
        else if (!brands.TryResolve(request.Headers, out brand))
        {
            response = GatewayResponse.Error(
                StatusCodes.Status500InternalServerError, GatewayErrors.BrandNotIdentified, Outcomes.BrandNotIdentified, route.IncludeTotals, now,
                "Cabeçalho da marca ausente ou com slug sem configuração.");
        }
        else if (request.Headers[_customerIdHeaderName].ToString().Trim() is not { Length: > 0 } customerId)
        {
            // Falha da infraestrutura na frente do gateway, não do produto: o produto nem é chamado.
            response = GatewayResponse.Error(
                StatusCodes.Status500InternalServerError, GatewayErrors.CustomerNotIdentified, Outcomes.CustomerNotIdentified, route.IncludeTotals, now,
                "Cabeçalho do código do cliente ausente.");
        }
        else
        {
            response = Validate(route, request.Query, now, out requested)
                ?? ProductResponseTranslator.Translate(
                    product = await productClient.SendAsync(
                        context, route, new ProductRequest(ProductQuery(request, requested), interactionId, customerId, brand.Slug)),
                    new GatewayRequest(route, brand, path, request.Query, request.QueryString, requested, now));
        }

        if (response.Outcome != Outcomes.ClientAborted)
        {
            await WriteAsync(context.Response, response, interactionId, route?.Version);
        }

        var elapsed = Stopwatch.GetElapsedTime(started);
        Record(request.Method, route, brand, requested, product, response, interactionId, now, elapsed);
    }

    /// <summary>Validações feitas antes de chamar o produto. Devolve o erro, ou null se pode seguir.</summary>
    private static GatewayResponse? Validate(GatewayRoute route, IQueryCollection query, DateTimeOffset now, out PageRequest? requested)
    {
        requested = null;
        if (route.Paginated)
        {
            var pagination = PaginationValidator.Validate(query);
            if (!pagination.IsValid)
            {
                var error = pagination.StatusCode == PaginationValidator.PageSizeTooLargeStatus
                    ? GatewayErrors.InvalidParameter(pagination.Detail!)
                    : GatewayErrors.InvalidPagination(pagination.Detail!);
                return GatewayResponse.Error(pagination.StatusCode, error, Outcomes.InvalidPagination, route.IncludeTotals, now);
            }

            requested = pagination.Page;
        }

        if (route.BookingDateMaxPastDays is { } maxPastDays && BookingPeriodValidator.Validate(query, maxPastDays, now) is { } detail)
        {
            return GatewayResponse.Error(StatusCodes.Status422UnprocessableEntity, GatewayErrors.InvalidParameter(detail), Outcomes.InvalidPeriod, route.IncludeTotals, now);
        }

        return null;
    }

    /// <summary>Query string enviada ao produto: a original e, nas rotas paginadas, page e page-size já validados (ou os padrões).</summary>
    private static string ProductQuery(HttpRequest request, PageRequest? requested) =>
        requested is { } page ? LinksBuilder.QueryFor(request.Query, page) : request.QueryString.ToUriComponent();

    private static async Task WriteAsync(HttpResponse response, GatewayResponse result, string interactionId, string? version)
    {
        var headers = response.Headers;
        if (result.KeepProductHeaders)
        {
            // O que o produto mandou segue como veio, menos o que é interno ou que o gateway reescreve.
            foreach (var name in headers.Keys.Where(name => name.StartsWith(GatewayHeaders.PaginationPrefix, StringComparison.OrdinalIgnoreCase)).ToList())
            {
                headers.Remove(name);
            }
        }
        else
        {
            headers.Clear();
        }

        response.StatusCode = result.StatusCode;
        response.ContentType = result.StatusCode == StatusCodes.Status200OK ? SuccessContentType : ErrorContentType;
        response.ContentLength = result.Body.Length;
        headers[GatewayHeaders.InteractionId] = interactionId;
        if (version is not null)
        {
            headers[GatewayHeaders.Version] = version;
        }

        await response.Body.WriteAsync(result.Body);
    }

    private void Record(
        string method, GatewayRoute? route, Brand? brand, PageRequest? requested, ProductResult? product,
        GatewayResponse response, string interactionId, DateTimeOffset now, TimeSpan elapsed)
    {
        var family = route?.Family ?? string.Empty;
        var pattern = route?.PathPattern ?? string.Empty;
        var brandSlug = brand?.Slug ?? string.Empty;

        if (response.ViolationReason is not null)
        {
            // Violação do contrato interno: registrada contra o produto e a rota, mesmo quando o cliente recebeu 200.
            metrics.RecordContractViolation(route!.Product, pattern, response.ViolationReason);
            logger.LogWarning(
                "Violação de contrato do produto {Product} em {Method} {Route} (interação {InteractionId}, motivo {Reason}, status {StatusCode}): {Problem}",
                route.Product, method, pattern, interactionId, response.ViolationReason, response.StatusCode, response.Problem);
        }
        else if (response.Problem is not null)
        {
            logger.LogError(
                "Erro do gateway em {Method} {Route} (interação {InteractionId}, desfecho {Outcome}, status {StatusCode}): {Problem}",
                method, pattern, interactionId, response.Outcome, response.StatusCode, response.Problem);
        }

        metrics.RecordRequest(elapsed, family, pattern, brandSlug, response.StatusCode, response.Outcome);
        if (product is not null)
        {
            metrics.RecordProductCall(product.Elapsed, family, pattern, route!.Product, response.Outcome);
        }

        // Fora do caminho da resposta: só enfileira. Fila cheia descarta; nada aqui lança para o cliente.
        queue.TryEnqueue(new InteractionRecord
        {
            InteractionId = interactionId,
            Timestamp = now,
            Brand = brandSlug,
            Family = family,
            Route = pattern,
            Method = method,
            StatusCode = response.StatusCode,
            Outcome = response.Outcome,
            ProductLatencyMs = product?.Elapsed.TotalMilliseconds,
            TotalLatencyMs = elapsed.TotalMilliseconds,
            RequestedPage = requested?.Page,
            RequestedPageSize = requested?.PageSize,
            EffectivePage = response.Effective?.Page,
            EffectivePageSize = response.Effective?.PageSize,
            ResponseBody = Encoding.UTF8.GetString(response.Body),
            Problem = response.Problem,
            ContractViolation = response.ViolationReason,
        });
    }
}
