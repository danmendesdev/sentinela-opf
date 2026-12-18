using OpenFinance.Product.Api.Contrato.Accounts;
using OpenFinance.Product.Api.Produto.Domain;

namespace OpenFinance.Product.Api.Produto.Mapping;

/// <summary>
/// De-para entre os enums do domínio e os valores da especificação.
/// Se o time renomear ou acrescentar valores no domínio, ajuste só aqui.
/// Valor do domínio sem correspondência vira erro (nunca um valor "parecido").
/// </summary>
public static class SpecEnumNames
{
    public static IReadOnlyDictionary<AccountType, string> AccountTypes { get; } = new Dictionary<AccountType, string>
    {
        [AccountType.Checking] = AccountsSpecEnums.AccountTypeChecking,
        [AccountType.Savings] = AccountsSpecEnums.AccountTypeSavings,
        [AccountType.PrepaidPayment] = AccountsSpecEnums.AccountTypePrepaid,
    };

    public static IReadOnlyDictionary<AccountSubtype, string> AccountSubtypes { get; } = new Dictionary<AccountSubtype, string>
    {
        [AccountSubtype.Individual] = "INDIVIDUAL",
        [AccountSubtype.JointSimple] = "CONJUNTA_SIMPLES",
        [AccountSubtype.JointSolidary] = "CONJUNTA_SOLIDARIA",
    };

    public static IReadOnlyDictionary<CreditDebit, string> CreditDebitTypes { get; } = new Dictionary<CreditDebit, string>
    {
        [CreditDebit.Credit] = AccountsSpecEnums.Credit,
        [CreditDebit.Debit] = AccountsSpecEnums.Debit,
    };

    public static IReadOnlyDictionary<TransactionStatus, string> TransactionStatuses { get; } = new Dictionary<TransactionStatus, string>
    {
        [TransactionStatus.Completed] = "TRANSACAO_EFETIVADA",
        [TransactionStatus.Scheduled] = "LANCAMENTO_FUTURO",
        [TransactionStatus.Processing] = "TRANSACAO_PROCESSANDO",
    };

    public static IReadOnlyDictionary<TransactionType, string> TransactionTypes { get; } = new Dictionary<TransactionType, string>
    {
        [TransactionType.Ted] = "TED",
        [TransactionType.Doc] = "DOC",
        [TransactionType.Pix] = "PIX",
        [TransactionType.SameInstitutionTransfer] = "TRANSFERENCIA_MESMA_INSTITUICAO",
        [TransactionType.Boleto] = "BOLETO",
        [TransactionType.UtilityCollection] = "CONVENIO_ARRECADACAO",
        [TransactionType.ServiceFeePackage] = "PACOTE_TARIFA_SERVICOS",
        [TransactionType.SingleServiceFee] = "TARIFA_SERVICOS_AVULSOS",
        [TransactionType.Payroll] = "FOLHA_PAGAMENTO",
        [TransactionType.Deposit] = "DEPOSITO",
        [TransactionType.Withdrawal] = "SAQUE",
        [TransactionType.Card] = "CARTAO",
        [TransactionType.OverdraftInterest] = "ENCARGOS_JUROS_CHEQUE_ESPECIAL",
        [TransactionType.InvestmentIncome] = "RENDIMENTO_APLIC_FINANCEIRA",
        [TransactionType.SalaryPortability] = "PORTABILIDADE_SALARIO",
        [TransactionType.InvestmentRedemption] = "RESGATE_APLIC_FINANCEIRA",
        [TransactionType.CreditOperation] = "OPERACAO_CREDITO",
        [TransactionType.Other] = "OUTROS",
    };

    public static IReadOnlyDictionary<PersonType, string> PersonTypes { get; } = new Dictionary<PersonType, string>
    {
        [PersonType.Natural] = "PESSOA_NATURAL",
        [PersonType.Legal] = "PESSOA_JURIDICA",
    };

    /// <summary>Caminho inverso (valor da especificação → domínio), usado pela Massa e pelos filtros.</summary>
    public static bool TryParse<TEnum>(IReadOnlyDictionary<TEnum, string> names, string? specValue, out TEnum value)
        where TEnum : struct, Enum
    {
        foreach (var (key, name) in names)
        {
            if (string.Equals(name, specValue, StringComparison.Ordinal))
            {
                value = key;
                return true;
            }
        }

        value = default;
        return false;
    }
}
