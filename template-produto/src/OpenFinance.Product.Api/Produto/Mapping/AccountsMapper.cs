using OpenFinance.Product.Api.Contrato.Accounts;
using OpenFinance.Product.Api.Contrato.Gateway;
using OpenFinance.Product.Api.Contrato.Errors;
using OpenFinance.Product.Api.Contrato.Formatting;
using OpenFinance.Product.Api.Produto.Domain;

namespace OpenFinance.Product.Api.Produto.Mapping;

/// <summary>
/// Domínio → DTO da especificação. Cada campo obrigatório é conferido: se faltar ou vier fora do
/// formato, lança <see cref="ProductDataException"/> e a API responde erro (500) sem inventar valor.
/// O nome do campo na mensagem é o da especificação, para facilitar a investigação nos logs.
/// </summary>
public static class AccountsMapper
{
    /// <summary>Item da lista de contas. brandName e companyCnpj vêm da marca configurada.</summary>
    public static AccountDataDto ToAccountData(Account account, Brand brand)
    {
        ArgumentNullException.ThrowIfNull(account);
        ArgumentNullException.ThrowIfNull(brand);

        var type = Field.Enum(account.Type, SpecEnumNames.AccountTypes, "type");
        return new AccountDataDto
        {
            BrandName = Field.Text(brand.Name, "brandName", BrandsOptions.NameMaxLength),
            CompanyCnpj = Field.Digits(brand.CompanyCnpj, "companyCnpj", 14, 14),
            Type = type,
            CompeCode = Field.Digits(account.CompeCode, "compeCode", 3, 3),
            BranchCode = BranchCode(account.BranchCode, type),
            Number = Field.Digits(account.Number, "number", 8, 20),
            CheckDigit = Field.CheckDigit(account.CheckDigit, "checkDigit"),
            AccountId = Field.ResourceId(account.AccountId, "accountId"),
        };
    }

    /// <summary>Identificação da conta (GET /accounts/{accountId}).</summary>
    public static AccountIdentificationDataDto ToIdentification(Account account)
    {
        ArgumentNullException.ThrowIfNull(account);

        var type = Field.Enum(account.Type, SpecEnumNames.AccountTypes, "type");
        return new AccountIdentificationDataDto
        {
            CompeCode = Field.Digits(account.CompeCode, "compeCode", 3, 3),
            BranchCode = BranchCode(account.BranchCode, type),
            Number = Field.Digits(account.Number, "number", 8, 20),
            CheckDigit = Field.CheckDigit(account.CheckDigit, "checkDigit"),
            Type = type,
            Subtype = Field.Enum(account.Subtype, SpecEnumNames.AccountSubtypes, "subtype"),
            Currency = Field.Currency(account.Currency, "currency"),
        };
    }

    public static AccountBalancesDataDto ToBalances(AccountBalances balances)
    {
        ArgumentNullException.ThrowIfNull(balances);

        return new AccountBalancesDataDto
        {
            AvailableAmount = Field.Amount(balances.Available, "availableAmount", allowNegative: true),
            BlockedAmount = Field.Amount(balances.Blocked, "blockedAmount", allowNegative: false),
            AutomaticallyInvestedAmount = Field.Amount(balances.AutomaticallyInvested, "automaticallyInvestedAmount", allowNegative: true),
            UpdateDateTime = OpenFinanceDateTime.Format(
                balances.UpdatedAt ?? throw ProductDataException.Missing("updateDateTime")),
        };
    }

    /// <summary>Limites: todos opcionais. Limite informado precisa estar completo e não negativo.</summary>
    public static AccountOverdraftLimitsDataDto ToOverdraftLimits(OverdraftLimits limits)
    {
        ArgumentNullException.ThrowIfNull(limits);

        return new AccountOverdraftLimitsDataDto
        {
            OverdraftContractedLimit = Field.OptionalAmount(limits.Contracted, "overdraftContractedLimit"),
            OverdraftUsedLimit = Field.OptionalAmount(limits.Used, "overdraftUsedLimit"),
            UnarrangedOverdraftAmount = Field.OptionalAmount(limits.Unarranged, "unarrangedOverdraftAmount"),
        };
    }

    public static AccountTransactionsDataDto ToTransaction(Transaction transaction)
    {
        ArgumentNullException.ThrowIfNull(transaction);

        var document = Field.OptionalDocument(transaction.CounterpartyDocument, "partieCnpjCpf");
        var personType = Field.OptionalEnum(transaction.CounterpartyPersonType, SpecEnumNames.PersonTypes, "partiePersonType");
        EnsureDocumentMatchesPersonType(document, transaction.CounterpartyPersonType);

        return new AccountTransactionsDataDto
        {
            TransactionId = Field.ResourceId(transaction.TransactionId, "transactionId"),
            CompletedAuthorisedPaymentType = Field.Enum(transaction.Status, SpecEnumNames.TransactionStatuses, "completedAuthorisedPaymentType"),
            CreditDebitType = Field.Enum(transaction.CreditDebit, SpecEnumNames.CreditDebitTypes, "creditDebitType"),
            TransactionName = Field.Text(transaction.Name, "transactionName", 200),
            Type = Field.Enum(transaction.Type, SpecEnumNames.TransactionTypes, "type"),
            TransactionAmount = Field.Amount(transaction.Amount, "transactionAmount", allowNegative: false),
            TransactionDateTime = OpenFinanceDateTime.FormatWithMilliseconds(
                transaction.DateTime ?? throw ProductDataException.Missing("transactionDateTime")),
            PartieCnpjCpf = document,
            PartiePersonType = personType,
            PartieCompeCode = Field.OptionalDigits(transaction.CounterpartyCompeCode, "partieCompeCode", 3, 3),
            PartieBranchCode = Field.OptionalDigits(transaction.CounterpartyBranchCode, "partieBranchCode", 4, 4),
            PartieNumber = Field.OptionalDigits(transaction.CounterpartyNumber, "partieNumber", 8, 20),
            PartieCheckDigit = transaction.CounterpartyCheckDigit is null
                ? null
                : Field.CheckDigit(transaction.CounterpartyCheckDigit, "partieCheckDigit"),
        };
    }

    /// <summary>Agência: obrigatória, exceto em conta pré-paga (restrição da especificação).</summary>
    private static string? BranchCode(string? branchCode, string specType) =>
        specType == AccountsSpecEnums.AccountTypePrepaid
            ? Field.OptionalDigits(branchCode, "branchCode", 4, 4)
            : Field.Digits(branchCode, "branchCode", 4, 4);

    /// <summary>Pessoa natural usa CPF (11 dígitos); pessoa jurídica, CNPJ (14 dígitos).</summary>
    private static void EnsureDocumentMatchesPersonType(string? document, PersonType? personType)
    {
        if (document is null || personType is null)
        {
            return;
        }

        var expectedLength = personType == PersonType.Natural ? 11 : 14;
        if (document.Length != expectedLength)
        {
            throw ProductDataException.Invalid("partieCnpjCpf", "não corresponde ao partiePersonType informado");
        }
    }
}
