using OpenFinance.Gateway.Brands;
using OpenFinance.Gateway.Envelope;
using OpenFinance.Gateway.Errors;
using OpenFinance.Gateway.Pagination;
using OpenFinance.Gateway.Routing;

namespace OpenFinance.Gateway.Product;

/// <summary>Desfechos de uma requisição, usados nas métricas, no log e na guarda.</summary>
public static class Outcomes
{
    public const string Success = "success";
    public const string BusinessError = "business_error";
    public const string ProductUnavailable = "product_unavailable";
    public const string ProductTimeout = "product_timeout";
    public const string ContractViolation = "product_contract_violation";
    public const string InvalidPagination = "invalid_pagination";
    public const string InvalidPeriod = "invalid_period";
    public const string RouteNotFound = "route_not_found";
    public const string BrandNotIdentified = "brand_not_identified";
    public const string CustomerNotIdentified = "customer_not_identified";
    public const string ClientAborted = "client_aborted";
}

/// <summary>O que o gateway vai responder ao ecossistema.</summary>
public sealed record GatewayResponse(
    int StatusCode,
    byte[] Body,
    string Outcome,
    bool KeepProductHeaders = false,
    PageRequest? Effective = null,
    string? Problem = null,
    string? ViolationReason = null)
{
    /// <summary>Status registrado quando o cliente desiste: nada é escrito na resposta.</summary>
    public const int ClientClosedRequest = 499;

    public static GatewayResponse Error(
        int statusCode, ErrorItem error, string outcome, bool includeTotals, DateTimeOffset now, string? problem = null, string? violationReason = null) =>
        new(statusCode, EnvelopeWriter.Error(error, Meta.ForError(now, includeTotals)), outcome, Problem: problem, ViolationReason: violationReason);
}

/// <summary>O que o gateway já sabe da requisição quando chama o produto.</summary>
public sealed record GatewayRequest(
    GatewayRoute Route,
    Brand Brand,
    string Path,
    IQueryCollection Query,
    QueryString QueryString,
    PageRequest? Requested,
    DateTimeOffset Now);

/// <summary>Traduz a resposta do produto na resposta do ecossistema: envelope, erro de negócio com meta ou erro do gateway.</summary>
public static class ProductResponseTranslator
{
    public const string BodyNotJsonReason = "body_not_json";
    public const string UnexpectedStatusReason = "unexpected_status";
    public const string ErrorWithoutErrorsReason = "error_without_errors";
    public const string RouteMissingReason = "route_missing";

    public static GatewayResponse Translate(ProductResult product, GatewayRequest request)
    {
        var route = request.Route;
        switch (product.Status)
        {
            case ProductCallStatus.Timeout:
                return GatewayResponse.Error(StatusCodes.Status504GatewayTimeout, GatewayErrors.ProductTimeout, Outcomes.ProductTimeout, route.IncludeTotals, request.Now, product.Problem);
            case ProductCallStatus.Unavailable:
                return Unavailable(request, product.Problem);
            case ProductCallStatus.ClientAborted:
                return new GatewayResponse(GatewayResponse.ClientClosedRequest, [], Outcomes.ClientAborted);
        }

        return product.StatusCode switch
        {
            StatusCodes.Status200OK => Success(product, request),
            >= 400 and <= 499 => BusinessError(product, request),
            >= 500 => Unavailable(request, $"O produto respondeu {product.StatusCode}."),
            _ => Violation(request, UnexpectedStatusReason, $"Status {product.StatusCode} não previsto no contrato."),
        };
    }

    private static GatewayResponse Success(ProductResult product, GatewayRequest request)
    {
        var route = request.Route;
        if (route.IsFallback)
        {
            // Sem rota própria o gateway não sabe se o recurso é paginado nem qual meta o YAML pede.
            return Violation(request, RouteMissingReason, "Recurso respondeu 200 pela rota de repasse: falta a rota dele na tabela do gateway.");
        }

        Links links;
        Meta meta;
        PageRequest? effective = null;
        string? violationReason = null;
        string? violationProblem = null;

        if (route.Paginated && request.Requested is { } requested)
        {
            // Cabeçalhos de paginação ausentes ou inválidos não derrubam a resposta: um 500 aqui pareceria
            // falha do gateway. A resposta segue, tolerante, e a violação fica registrada contra o produto.
            if (EnvelopeWriter.CountItems(product.Body) is not { } items)
            {
                return Violation(request, BodyNotJsonReason, "O corpo do produto não é um objeto nem uma lista JSON.");
            }

            // Sem page-size confiável, vale o número de itens devolvidos. Lista vazia não tem page-size
            // efetivo (um self com page-size=0 seria inválido): fica o pedido.
            var fallbackPageSize = items > 0 ? items : requested.PageSize;

            if (route.IncludeTotals)
            {
                // Rota com totais: três cabeçalhos. Sem eles, página única.
                if (!ProductPagination.TryRead(product.Headers, requested.PageSize, out var pagination, out violationReason, out violationProblem))
                {
                    pagination = new ProductPagination(fallbackPageSize, items, 1);
                }

                effective = new PageRequest(requested.Page, pagination.PageSize);
                links = LinksBuilder.Paginated(request.Brand.PublicBaseUrl, request.Path, request.Query, effective.Value, pagination.TotalPages);
                meta = new Meta(request.Now, pagination.TotalRecords, pagination.TotalPages);
            }
            else
            {
                // Rota sem totais (transações): page-size e has-next. Sem has-next válido, não há next.
                if (!ProductPagination.TryReadPageSize(product.Headers, requested.PageSize, out var pageSize, out violationReason, out violationProblem))
                {
                    pageSize = fallbackPageSize;
                }

                if (!ProductPagination.TryReadHasNext(product.Headers, out var hasNext, out var hasNextReason, out var hasNextProblem))
                {
                    violationReason ??= hasNextReason;
                    violationProblem ??= hasNextProblem;
                }

                effective = new PageRequest(requested.Page, pageSize);
                links = LinksBuilder.WithoutTotals(request.Brand.PublicBaseUrl, request.Path, request.Query, effective.Value, hasNext);
                meta = new Meta(request.Now);
            }
        }
        else
        {
            links = LinksBuilder.Single(request.Brand.PublicBaseUrl, request.Path, request.QueryString);
            meta = Meta.Single(request.Now, route.IncludeTotals);
        }

        var body = EnvelopeWriter.Success(product.Body, links, meta);
        return body is null
            ? Violation(request, BodyNotJsonReason, "O corpo do produto não é um objeto nem uma lista JSON.")
            : new GatewayResponse(
                StatusCodes.Status200OK, body, Outcomes.Success, KeepProductHeaders: true, Effective: effective,
                Problem: violationProblem, ViolationReason: violationReason);
    }

    private static GatewayResponse BusinessError(ProductResult product, GatewayRequest request)
    {
        var body = EnvelopeWriter.BusinessError(product.Body, Meta.ForError(request.Now, request.Route.IncludeTotals));
        return body is null
            ? Violation(request, ErrorWithoutErrorsReason, $"Erro {product.StatusCode} do produto sem errors[] em JSON.")
            : new GatewayResponse(product.StatusCode, body, Outcomes.BusinessError, KeepProductHeaders: true);
    }

    private static GatewayResponse Unavailable(GatewayRequest request, string? problem) =>
        GatewayResponse.Error(StatusCodes.Status500InternalServerError, GatewayErrors.ProductUnavailable, Outcomes.ProductUnavailable, request.Route.IncludeTotals, request.Now, problem);

    private static GatewayResponse Violation(GatewayRequest request, string reason, string problem) =>
        GatewayResponse.Error(
            StatusCodes.Status500InternalServerError, GatewayErrors.ProductContractViolation, Outcomes.ContractViolation,
            request.Route.IncludeTotals, request.Now, problem, reason);
}
