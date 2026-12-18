using System.Collections.Concurrent;

namespace OpenFinance.Gateway.Storage;

/// <summary>
/// Guarda das interações. É chamada só pelo processador em segundo plano, nunca no caminho da resposta:
/// uma falha aqui é registrada e não chega ao cliente.
/// </summary>
public interface IInteractionStore
{
    Task SaveInteractionAsync(InteractionRecord record, CancellationToken cancellationToken);

    Task SaveContractValidationAsync(ContractValidationRecord record, CancellationToken cancellationToken);
}

/// <summary>Guarda desligada: não grava nada.</summary>
public sealed class NullInteractionStore : IInteractionStore
{
    public Task SaveInteractionAsync(InteractionRecord record, CancellationToken cancellationToken) => Task.CompletedTask;

    public Task SaveContractValidationAsync(ContractValidationRecord record, CancellationToken cancellationToken) => Task.CompletedTask;
}

/// <summary>Guarda em memória, com limite de itens (os mais antigos saem). Para testes e desenvolvimento.</summary>
public sealed class InMemoryInteractionStore(int capacity) : IInteractionStore
{
    private readonly ConcurrentQueue<InteractionRecord> _interactions = new();
    private readonly ConcurrentQueue<ContractValidationRecord> _validations = new();

    public IReadOnlyList<InteractionRecord> Interactions => _interactions.ToArray();

    public IReadOnlyList<ContractValidationRecord> ContractValidations => _validations.ToArray();

    public Task SaveInteractionAsync(InteractionRecord record, CancellationToken cancellationToken)
    {
        Add(_interactions, record);
        return Task.CompletedTask;
    }

    public Task SaveContractValidationAsync(ContractValidationRecord record, CancellationToken cancellationToken)
    {
        Add(_validations, record);
        return Task.CompletedTask;
    }

    private void Add<T>(ConcurrentQueue<T> queue, T item)
    {
        queue.Enqueue(item);
        while (queue.Count > capacity)
        {
            queue.TryDequeue(out _);
        }
    }
}
