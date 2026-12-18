using System.Threading.Channels;
using Microsoft.Extensions.Options;
using OpenFinance.Gateway.Configuration;
using OpenFinance.Gateway.Observability;

namespace OpenFinance.Gateway.Storage;

/// <summary>
/// Fila em memória entre o caminho da resposta e a guarda. Enfileirar nunca bloqueia nem lança:
/// com a fila cheia, a interação nova é descartada, contada na métrica e registrada no log.
/// </summary>
public sealed class InteractionQueue
{
    private readonly Channel<InteractionRecord> _channel;

    public InteractionQueue(IOptions<GatewayOptions> options, GatewayMetrics metrics, ILogger<InteractionQueue> logger)
    {
        var channelOptions = new BoundedChannelOptions(options.Value.Storage.QueueCapacity)
        {
            FullMode = BoundedChannelFullMode.DropWrite,
            SingleReader = true,
        };
        _channel = Channel.CreateBounded<InteractionRecord>(channelOptions, dropped =>
        {
            metrics.RecordInteractionDropped();
            logger.LogWarning("Fila da guarda cheia: interação {InteractionId} descartada.", dropped.InteractionId);
        });
    }

    public ChannelReader<InteractionRecord> Reader => _channel.Reader;

    public bool TryEnqueue(InteractionRecord record) => _channel.Writer.TryWrite(record);

    /// <summary>Fecha a fila: o processador termina depois de esvaziá-la.</summary>
    public void Complete() => _channel.Writer.TryComplete();
}
