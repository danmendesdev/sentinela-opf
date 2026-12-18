using OpenFinance.Product.Api.Contrato.Errors;
using OpenFinance.Product.Api.Contrato.Gateway;
using OpenFinance.Product.Api.Produto.Domain;
using OpenFinance.Product.Api.Produto.Mapping;
using OpenFinance.Product.Tests.Support;

namespace OpenFinance.Product.Tests.Unit;

/// <summary>Domínio → DTO. A regra que estes testes guardam: ausência nunca vira valor bom.</summary>
public sealed class MappingTests
{
    private static void AssertMissing(string field, Action action)
    {
        var error = Assert.Throws<ProductDataException>(action);
        Assert.Equal(field, error.Field);
        Assert.Contains("campo obrigatório ausente", error.Detail);
        Assert.Equal(500, error.StatusCode);
    }

    private static void AssertInvalid(string field, string reason, Action action)
    {
        var error = Assert.Throws<ProductDataException>(action);
        Assert.Equal(field, error.Field);
        Assert.EndsWith($": {reason}.", error.Detail);
    }

    [Fact]
    public void Conta_da_lista_sai_com_os_campos_da_spec()
    {
        var dto = AccountsMapper.ToAccountData(Samples.Account(), Samples.Brand);

        Assert.Equal("Dream Bank", dto.BrandName);
        Assert.Equal("11222333000181", dto.CompanyCnpj);
        Assert.Equal("CONTA_DEPOSITO_A_VISTA", dto.Type);
        Assert.Equal("999", dto.CompeCode);
        Assert.Equal("0001", dto.BranchCode);
        Assert.Equal("0001234567", dto.Number);
        Assert.Equal("8", dto.CheckDigit);
        Assert.Equal("conta-1", dto.AccountId);
    }

    [Fact]
    public void Identificacao_da_conta_sai_com_os_campos_da_spec()
    {
        var dto = AccountsMapper.ToIdentification(Samples.Account() with { Type = AccountType.Savings, Subtype = AccountSubtype.JointSolidary });

        Assert.Equal("CONTA_POUPANCA", dto.Type);
        Assert.Equal("CONJUNTA_SOLIDARIA", dto.Subtype);
        Assert.Equal("BRL", dto.Currency);
        Assert.Equal("999", dto.CompeCode);
        Assert.Equal("0001", dto.BranchCode);
        Assert.Equal("0001234567", dto.Number);
        Assert.Equal("8", dto.CheckDigit);
    }

    [Fact]
    public void Campo_obrigatorio_ausente_na_conta_vira_erro()
    {
        var account = Samples.Account();
        AssertMissing("type", () => AccountsMapper.ToAccountData(account with { Type = null }, Samples.Brand));
        AssertMissing("compeCode", () => AccountsMapper.ToAccountData(account with { CompeCode = null }, Samples.Brand));
        AssertMissing("compeCode", () => AccountsMapper.ToAccountData(account with { CompeCode = "" }, Samples.Brand));
        AssertMissing("branchCode", () => AccountsMapper.ToAccountData(account with { BranchCode = null }, Samples.Brand));
        AssertMissing("number", () => AccountsMapper.ToAccountData(account with { Number = null }, Samples.Brand));
        AssertMissing("checkDigit", () => AccountsMapper.ToAccountData(account with { CheckDigit = null }, Samples.Brand));
        AssertMissing("checkDigit", () => AccountsMapper.ToAccountData(account with { CheckDigit = "" }, Samples.Brand));
        AssertMissing("accountId", () => AccountsMapper.ToAccountData(account with { AccountId = null }, Samples.Brand));
        AssertMissing("accountId", () => AccountsMapper.ToAccountData(account with { AccountId = "" }, Samples.Brand));
        AssertMissing("brandName", () => AccountsMapper.ToAccountData(account, new Brand { CompanyCnpj = "11222333000181" }));
        AssertMissing("companyCnpj", () => AccountsMapper.ToAccountData(account, new Brand { Name = "Dream Bank" }));

        AssertMissing("type", () => AccountsMapper.ToIdentification(account with { Type = null }));
        AssertMissing("subtype", () => AccountsMapper.ToIdentification(account with { Subtype = null }));
        AssertMissing("currency", () => AccountsMapper.ToIdentification(account with { Currency = null }));
        AssertMissing("currency", () => AccountsMapper.ToIdentification(account with { Currency = "" }));
        AssertMissing("branchCode", () => AccountsMapper.ToIdentification(account with { BranchCode = null }));
        AssertMissing("number", () => AccountsMapper.ToIdentification(account with { Number = null }));
        AssertMissing("checkDigit", () => AccountsMapper.ToIdentification(account with { CheckDigit = null }));
        AssertMissing("compeCode", () => AccountsMapper.ToIdentification(account with { CompeCode = null }));
    }

    [Fact]
    public void Campo_fora_do_formato_na_conta_vira_erro_sem_corrigir()
    {
        var account = Samples.Account();
        AssertInvalid("compeCode", "deve ter 3 dígitos", () => AccountsMapper.ToAccountData(account with { CompeCode = "99" }, Samples.Brand));
        AssertInvalid("branchCode", "deve ter 4 dígitos", () => AccountsMapper.ToAccountData(account with { BranchCode = "00012" }, Samples.Brand));
        AssertInvalid("number", "deve ter de 8 a 20 dígitos", () => AccountsMapper.ToAccountData(account with { Number = "1234567" }, Samples.Brand));
        AssertInvalid("checkDigit", "deve ter 1 caractere", () => AccountsMapper.ToAccountData(account with { CheckDigit = "12" }, Samples.Brand));
        AssertInvalid("accountId", "fora do padrão ^[a-zA-Z0-9][a-zA-Z0-9-]{0,99}$", () => AccountsMapper.ToAccountData(account with { AccountId = "conta 1" }, Samples.Brand));
        AssertInvalid("type", "valor sem correspondência na especificação", () => AccountsMapper.ToAccountData(account with { Type = (AccountType)99 }, Samples.Brand));
        AssertInvalid("currency", "moeda fora do padrão ISO-4217 (3 letras maiúsculas)", () => AccountsMapper.ToIdentification(account with { Currency = "real" }));
        AssertInvalid("brandName", "mais de 80 caracteres", () => AccountsMapper.ToAccountData(account, Samples.Brand with { Name = new string('n', 81) }));
        AssertInvalid("companyCnpj", "deve ter 14 dígitos", () => AccountsMapper.ToAccountData(account, Samples.Brand with { CompanyCnpj = "123" }));
    }

    [Fact]
    public void Agencia_so_pode_faltar_em_conta_pre_paga()
    {
        var prepaid = Samples.Account() with { Type = AccountType.PrepaidPayment, BranchCode = null };

        Assert.Null(AccountsMapper.ToAccountData(prepaid, Samples.Brand).BranchCode);
        Assert.Null(AccountsMapper.ToIdentification(prepaid).BranchCode);
        Assert.Equal("CONTA_PAGAMENTO_PRE_PAGA", AccountsMapper.ToIdentification(prepaid).Type);
        Assert.Equal("0001", AccountsMapper.ToAccountData(prepaid with { BranchCode = "0001" }, Samples.Brand).BranchCode);
        AssertInvalid("branchCode", "deve ter 4 dígitos", () => AccountsMapper.ToAccountData(prepaid with { BranchCode = "1" }, Samples.Brand));
        AssertMissing("branchCode", () => AccountsMapper.ToAccountData(Samples.Account() with { Type = AccountType.Savings, BranchCode = null }, Samples.Brand));
    }

    [Fact]
    public void Saldos_saem_como_texto_e_data_em_utc()
    {
        var dto = AccountsMapper.ToBalances(Samples.Balances());

        Assert.Equal("100.50", dto.AvailableAmount.Amount);
        Assert.Equal("BRL", dto.AvailableAmount.Currency);
        Assert.Equal("0.00", dto.BlockedAmount.Amount);
        Assert.Equal("-20.00", dto.AutomaticallyInvestedAmount.Amount);
        Assert.Equal("2026-01-15T12:30:00Z", dto.UpdateDateTime);
    }

    [Fact]
    public void Saldo_ausente_nunca_vira_zero()
    {
        var balances = Samples.Balances();
        AssertMissing("availableAmount", () => AccountsMapper.ToBalances(balances with { Available = null }));
        AssertMissing("blockedAmount", () => AccountsMapper.ToBalances(balances with { Blocked = null }));
        AssertMissing("automaticallyInvestedAmount", () => AccountsMapper.ToBalances(balances with { AutomaticallyInvested = null }));
        AssertMissing("updateDateTime", () => AccountsMapper.ToBalances(balances with { UpdatedAt = null }));
        AssertMissing("availableAmount.amount", () => AccountsMapper.ToBalances(balances with { Available = new Money(null, "BRL") }));
        AssertMissing("availableAmount.currency", () => AccountsMapper.ToBalances(balances with { Available = new Money(1m, null) }));
        AssertMissing("availableAmount", () => AccountsMapper.ToBalances(new AccountBalances()));
    }

    [Fact]
    public void Saldo_fora_do_formato_vira_erro()
    {
        var balances = Samples.Balances();
        AssertInvalid("blockedAmount.amount", "negativo ou com mais de 15 dígitos inteiros",
            () => AccountsMapper.ToBalances(balances with { Blocked = new Money(-1m, "BRL") }));
        AssertInvalid("availableAmount.amount", "mais de 15 dígitos inteiros",
            () => AccountsMapper.ToBalances(balances with { Available = new Money(1_000_000_000_000_000m, "BRL") }));
        AssertInvalid("availableAmount.currency", "moeda fora do padrão ISO-4217 (3 letras maiúsculas)",
            () => AccountsMapper.ToBalances(balances with { Available = new Money(1m, "R$") }));
    }

    [Fact]
    public void Limites_sao_opcionais_mas_limite_informado_precisa_estar_completo()
    {
        var empty = AccountsMapper.ToOverdraftLimits(OverdraftLimits.None);
        Assert.Null(empty.OverdraftContractedLimit);
        Assert.Null(empty.OverdraftUsedLimit);
        Assert.Null(empty.UnarrangedOverdraftAmount);

        var full = AccountsMapper.ToOverdraftLimits(new OverdraftLimits
        {
            Contracted = new Money(1000m, "BRL"),
            Used = new Money(10.5m, "BRL"),
            Unarranged = new Money(0m, "BRL"),
        });
        Assert.Equal("1000.00", full.OverdraftContractedLimit!.Amount);
        Assert.Equal("10.50", full.OverdraftUsedLimit!.Amount);
        Assert.Equal("0.00", full.UnarrangedOverdraftAmount!.Amount);

        AssertMissing("overdraftContractedLimit.amount", () => AccountsMapper.ToOverdraftLimits(new OverdraftLimits { Contracted = new Money(null, "BRL") }));
        AssertMissing("overdraftUsedLimit.currency", () => AccountsMapper.ToOverdraftLimits(new OverdraftLimits { Used = new Money(1m, null) }));
        AssertInvalid("unarrangedOverdraftAmount.amount", "negativo ou com mais de 15 dígitos inteiros",
            () => AccountsMapper.ToOverdraftLimits(new OverdraftLimits { Unarranged = new Money(-1m, "BRL") }));
    }

    [Fact]
    public void Transacao_sai_com_os_campos_da_spec()
    {
        var dto = AccountsMapper.ToTransaction(Samples.Transaction() with
        {
            CounterpartyDocument = "12345678901",
            CounterpartyPersonType = PersonType.Natural,
            CounterpartyCompeCode = "001",
            CounterpartyBranchCode = "1234",
            CounterpartyNumber = "12345678",
            CounterpartyCheckDigit = "X",
        });

        Assert.Equal("tx-1", dto.TransactionId);
        Assert.Equal("TRANSACAO_EFETIVADA", dto.CompletedAuthorisedPaymentType);
        Assert.Equal("DEBITO", dto.CreditDebitType);
        Assert.Equal("Pagamento", dto.TransactionName);
        Assert.Equal("PIX", dto.Type);
        Assert.Equal("150.00", dto.TransactionAmount.Amount);
        Assert.Equal("BRL", dto.TransactionAmount.Currency);
        Assert.Equal("2026-01-15T14:03:27.120Z", dto.TransactionDateTime);
        Assert.Equal("12345678901", dto.PartieCnpjCpf);
        Assert.Equal("PESSOA_NATURAL", dto.PartiePersonType);
        Assert.Equal("001", dto.PartieCompeCode);
        Assert.Equal("1234", dto.PartieBranchCode);
        Assert.Equal("12345678", dto.PartieNumber);
        Assert.Equal("X", dto.PartieCheckDigit);
    }

    [Fact]
    public void Contraparte_e_opcional()
    {
        var dto = AccountsMapper.ToTransaction(Samples.Transaction());

        Assert.Null(dto.PartieCnpjCpf);
        Assert.Null(dto.PartiePersonType);
        Assert.Null(dto.PartieCompeCode);
        Assert.Null(dto.PartieBranchCode);
        Assert.Null(dto.PartieNumber);
        Assert.Null(dto.PartieCheckDigit);
    }

    [Fact]
    public void Campo_obrigatorio_ausente_na_transacao_vira_erro()
    {
        var transaction = Samples.Transaction();
        AssertMissing("transactionId", () => AccountsMapper.ToTransaction(transaction with { TransactionId = null }));
        AssertMissing("completedAuthorisedPaymentType", () => AccountsMapper.ToTransaction(transaction with { Status = null }));
        AssertMissing("creditDebitType", () => AccountsMapper.ToTransaction(transaction with { CreditDebit = null }));
        AssertMissing("transactionName", () => AccountsMapper.ToTransaction(transaction with { Name = null }));
        AssertMissing("transactionName", () => AccountsMapper.ToTransaction(transaction with { Name = "  " }));
        AssertMissing("type", () => AccountsMapper.ToTransaction(transaction with { Type = null }));
        AssertMissing("transactionAmount", () => AccountsMapper.ToTransaction(transaction with { Amount = null }));
        AssertMissing("transactionDateTime", () => AccountsMapper.ToTransaction(transaction with { DateTime = null }));
    }

    [Fact]
    public void Campo_fora_do_formato_na_transacao_vira_erro()
    {
        var transaction = Samples.Transaction();
        AssertInvalid("transactionName", "mais de 200 caracteres", () => AccountsMapper.ToTransaction(transaction with { Name = new string('n', 201) }));
        Assert.Equal(200, AccountsMapper.ToTransaction(transaction with { Name = new string('n', 200) }).TransactionName.Length);
        AssertInvalid("transactionAmount.amount", "negativo ou com mais de 15 dígitos inteiros",
            () => AccountsMapper.ToTransaction(transaction with { Amount = new Money(-150m, "BRL") }));
        AssertInvalid("partieCnpjCpf", "deve ter 11 (CPF) ou 14 (CNPJ) dígitos",
            () => AccountsMapper.ToTransaction(transaction with { CounterpartyDocument = "123" }));
        AssertInvalid("partieCompeCode", "deve ter 3 dígitos", () => AccountsMapper.ToTransaction(transaction with { CounterpartyCompeCode = "1" }));
        AssertInvalid("partieBranchCode", "deve ter 4 dígitos", () => AccountsMapper.ToTransaction(transaction with { CounterpartyBranchCode = "1" }));
        AssertInvalid("partieNumber", "deve ter de 8 a 20 dígitos", () => AccountsMapper.ToTransaction(transaction with { CounterpartyNumber = "1" }));
        AssertInvalid("partieCheckDigit", "deve ter 1 caractere", () => AccountsMapper.ToTransaction(transaction with { CounterpartyCheckDigit = "12" }));
        AssertInvalid("partiePersonType", "valor sem correspondência na especificação",
            () => AccountsMapper.ToTransaction(transaction with { CounterpartyPersonType = (PersonType)9 }));
    }

    [Theory]
    [InlineData("12345678901", PersonType.Natural, true)]
    [InlineData("12345678901234", PersonType.Legal, true)]
    [InlineData("12345678901234", PersonType.Natural, false)]
    [InlineData("12345678901", PersonType.Legal, false)]
    public void Documento_da_contraparte_combina_com_o_tipo_de_pessoa(string document, PersonType personType, bool valid)
    {
        var transaction = Samples.Transaction() with { CounterpartyDocument = document, CounterpartyPersonType = personType };
        if (valid)
        {
            Assert.Equal(document, AccountsMapper.ToTransaction(transaction).PartieCnpjCpf);
        }
        else
        {
            AssertInvalid("partieCnpjCpf", "não corresponde ao partiePersonType informado", () => AccountsMapper.ToTransaction(transaction));
        }
    }

    [Fact]
    public void Documento_ou_tipo_de_pessoa_sozinho_e_aceito()
    {
        Assert.Equal("12345678901234", AccountsMapper.ToTransaction(Samples.Transaction() with { CounterpartyDocument = "12345678901234" }).PartieCnpjCpf);
        Assert.Equal("PESSOA_JURIDICA", AccountsMapper.ToTransaction(Samples.Transaction() with { CounterpartyPersonType = PersonType.Legal }).PartiePersonType);
    }

    [Fact]
    public void Todo_valor_dos_enums_de_dominio_tem_correspondencia_na_spec()
    {
        Assert.Equal(Enum.GetValues<AccountType>().Order(), SpecEnumNames.AccountTypes.Keys.Order());
        Assert.Equal(Enum.GetValues<AccountSubtype>().Order(), SpecEnumNames.AccountSubtypes.Keys.Order());
        Assert.Equal(Enum.GetValues<CreditDebit>().Order(), SpecEnumNames.CreditDebitTypes.Keys.Order());
        Assert.Equal(Enum.GetValues<TransactionStatus>().Order(), SpecEnumNames.TransactionStatuses.Keys.Order());
        Assert.Equal(Enum.GetValues<TransactionType>().Order(), SpecEnumNames.TransactionTypes.Keys.Order());
        Assert.Equal(Enum.GetValues<PersonType>().Order(), SpecEnumNames.PersonTypes.Keys.Order());
    }

    [Fact]
    public void Caminho_inverso_do_enum_e_exato()
    {
        Assert.True(SpecEnumNames.TryParse(SpecEnumNames.AccountTypes, "CONTA_POUPANCA", out var type));
        Assert.Equal(AccountType.Savings, type);
        Assert.False(SpecEnumNames.TryParse(SpecEnumNames.AccountTypes, "conta_poupanca", out var none));
        Assert.Equal(default, none);
        Assert.False(SpecEnumNames.TryParse(SpecEnumNames.AccountTypes, null, out _));
    }

    [Fact]
    public void Argumento_nulo_e_erro_de_programacao()
    {
        Assert.Throws<ArgumentNullException>(() => AccountsMapper.ToAccountData(null!, Samples.Brand));
        Assert.Throws<ArgumentNullException>(() => AccountsMapper.ToAccountData(Samples.Account(), null!));
        Assert.Throws<ArgumentNullException>(() => AccountsMapper.ToIdentification(null!));
        Assert.Throws<ArgumentNullException>(() => AccountsMapper.ToBalances(null!));
        Assert.Throws<ArgumentNullException>(() => AccountsMapper.ToOverdraftLimits(null!));
        Assert.Throws<ArgumentNullException>(() => AccountsMapper.ToTransaction(null!));
    }
}
