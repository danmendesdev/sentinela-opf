using Microsoft.Extensions.Options;
using OpenFinance.Gateway.Configuration;

namespace OpenFinance.Gateway.Storage;

/// <summary>Escolhe a guarda pela configuração (Gateway:Storage:Provider).</summary>
public static class InteractionStoreFactory
{
    public static IInteractionStore Create(IServiceProvider services)
    {
        var storage = services.GetRequiredService<IOptions<GatewayOptions>>().Value.Storage;
        return storage.Provider switch
        {
            StorageProvider.Memory => new InMemoryInteractionStore(storage.MemoryCapacity),
            StorageProvider.ClickHouse => new ClickHouseInteractionStore(storage.ClickHouse),
            _ => new NullInteractionStore(),
        };
    }
}
