IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'loanRiskSnapshots')
CREATE TABLE [dbo].[loanRiskSnapshots] (
    loanRiskSnapshotId INT IDENTITY(1,1) NOT NULL, 
    CONSTRAINT PK_loanRiskSnapshots PRIMARY KEY CLUSTERED (loanRiskSnapshotId),
    companyId INT NOT NULL,
    loanId INT NOT NULL,
    clientId INT NOT NULL,
    principalMXN DECIMAL(10,2) NOT NULL,
    monthlyRatePct DECIMAL(9,4) NOT NULL,
    termMonths INT NOT NULL,
    paymentFrequency NVARCHAR(20) NOT NULL,
    installmentMXN DECIMAL(10,2) NOT NULL,
    installmentMonthlyMXN DECIMAL(10,2) NOT NULL,
    verifiedMonthlyIncomeMXN DECIMAL(10,2) NULL,
    incomeSource NVARCHAR(20) NULL,
    payFrequency NVARCHAR(16) NULL,
    payrollDebtMonthlyMXN DECIMAL(10,2) NULL,
    declaredExpensesMonthlyMXN DECIMAL(10,2) NULL,
    declaredDebtMonthlyMXN DECIMAL(10,2) NULL,
    maxInstallmentMonthlyMXN DECIMAL(10,2) NULL,
    paymentToIncomePct DECIMAL(9,2) NULL,
    paymentToCapacityPct DECIMAL(9,2) NULL,
    profilePoints INT NULL,
    verifiedItemsJson NVARCHAR(400) NULL,
    priorLoansPaid INT NOT NULL,
    priorLatePayments INT NOT NULL,
    capacityRulesVersion NVARCHAR(32) NULL,
    snapshotAt DATETIME NOT NULL DEFAULT GETDATE(),
    created_At DATETIME NOT NULL DEFAULT GETDATE(),
    updated_at DATETIME NULL,
    CONSTRAINT UQ_loanRiskSnapshots_loanId UNIQUE NONCLUSTERED (loanId),
    CONSTRAINT FK_loanRiskSnapshots_loans FOREIGN KEY (loanId) REFERENCES dbo.loans(loanId),
    CONSTRAINT FK_loanRiskSnapshots_clients FOREIGN KEY (clientId) REFERENCES dbo.clients(clientId),
    CONSTRAINT CK_loanRiskSnapshots_termMonths CHECK (termMonths > 0),
    CONSTRAINT CK_loanRiskSnapshots_principalMXN CHECK (principalMXN > 0),
    CONSTRAINT CK_loanRiskSnapshots_installmentMXN CHECK (installmentMXN > 0),
    CONSTRAINT CK_loanRiskSnapshots_priorLoansPaid CHECK (priorLoansPaid >= 0),
    CONSTRAINT CK_loanRiskSnapshots_priorLatePayments CHECK (priorLatePayments >= 0)
);

CREATE NONCLUSTERED INDEX IX_loanRiskSnapshots_companyId ON dbo.loanRiskSnapshots(companyId);
CREATE NONCLUSTERED INDEX IX_loanRiskSnapshots_created_At ON dbo.loanRiskSnapshots(created_At);
CREATE NONCLUSTERED INDEX IX_loanRiskSnapshots_loanId ON dbo.loanRiskSnapshots(loanId);
CREATE NONCLUSTERED INDEX IX_loanRiskSnapshots_clientId ON dbo.loanRiskSnapshots(clientId);
GO

CREATE OR ALTER PROCEDURE [dbo].[sp_loanRiskSnapshots]
    @pjsonfile NVARCHAR(MAX)
AS
BEGIN
    SET NOCOUNT ON;
    
    DECLARE @action NVARCHAR(40) = JSON_VALUE(@pjsonfile, '$.loanRiskSnapshots[0].action');
    DECLARE @companyId INT = TRY_CONVERT(INT, JSON_VALUE(@pjsonfile, '$.loanRiskSnapshots[0].companyId'));
    DECLARE @loanId INT = TRY_CONVERT(INT, JSON_VALUE(@pjsonfile, '$.loanRiskSnapshots[0].loanId'));
    DECLARE @fromDate NVARCHAR(30) = JSON_VALUE(@pjsonfile, '$.loanRiskSnapshots[0].fromDate');

    IF @action = 'snapshot'
    BEGIN
        BEGIN TRY
            BEGIN TRANSACTION;

            IF @loanId IS NULL OR @companyId IS NULL
            BEGIN
                SELECT (SELECT N'Parámetros inválidos' AS error, 'VALIDATION' AS code FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) AS [jsonResult];
                ROLLBACK TRANSACTION;
                RETURN;
            END;

            -- Verify loan belongs to company
            DECLARE @vClientId INT, @vPrincipal DECIMAL(10,2), @vMonthlyRate DECIMAL(9,4), @vTerm INT, @vPayFreq NVARCHAR(20), @vInstallment DECIMAL(10,2), @vInstallmentMonthly DECIMAL(10,2);
            SELECT TOP 1 
                @vClientId = clientId,
                @vPrincipal = TRY_CONVERT(DECIMAL(10,2), principal), 
                @vMonthlyRate = TRY_CONVERT(DECIMAL(9,4), monthlyRate), 
                @vTerm = TRY_CONVERT(INT, term),
                @vPayFreq = paymentFrequency,
                @vInstallment = TRY_CONVERT(DECIMAL(10,2), installmentAmount),
                @vInstallmentMonthly = TRY_CONVERT(DECIMAL(10,2), ISNULL(installmentMonthly, installmentAmount))
            FROM dbo.loans
            WHERE loanId = @loanId AND companyId = @companyId;

            IF @vClientId IS NULL
            BEGIN
                SELECT (SELECT N'Préstamo no encontrado' AS error, 'NOT_FOUND' AS code FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) AS [jsonResult];
                ROLLBACK TRANSACTION;
                RETURN;
            END;

            -- Check if snapshot already exists (Idempotent)
            IF EXISTS (SELECT 1 FROM dbo.loanRiskSnapshots WHERE loanId = @loanId AND companyId = @companyId)
            BEGIN
                SELECT ISNULL(
                    (SELECT loanRiskSnapshotId, companyId, loanId, clientId, principalMXN, monthlyRatePct, termMonths, paymentFrequency, installmentMXN, installmentMonthlyMXN, verifiedMonthlyIncomeMXN, incomeSource, payFrequency, payrollDebtMonthlyMXN, declaredExpensesMonthlyMXN, declaredDebtMonthlyMXN, maxInstallmentMonthlyMXN, paymentToIncomePct, paymentToCapacityPct, profilePoints, verifiedItemsJson, priorLoansPaid, priorLatePayments, capacityRulesVersion, CONVERT(NVARCHAR, snapshotAt, 127) AS snapshotAt
                     FROM dbo.loanRiskSnapshots
                     WHERE loanId = @loanId AND companyId = @companyId
                     FOR JSON PATH, WITHOUT_ARRAY_WRAPPER),
                    'null'
                ) AS [jsonResult];
                COMMIT TRANSACTION;
                RETURN;
            END;

            -- Gather metrics from related tables
            DECLARE @vIncMonthly DECIMAL(10,2) = NULL;
            DECLARE @vIncSource NVARCHAR(20) = NULL;
            DECLARE @vPayFreqInc NVARCHAR(16) = NULL;
            SELECT TOP 1 
                @vIncMonthly = TRY_CONVERT(DECIMAL(10,2), verifiedMonthlyIncome),
                @vIncSource = incomeSource,
                @vPayFreqInc = payFrequency
            FROM dbo.customerIncomeVerifications
            WHERE clientId = @vClientId AND companyId = @companyId AND (status = 'VERIFIED' OR status = 'verified') AND (expiresAt IS NULL OR expiresAt >= GETDATE())
            ORDER BY incomeVerificationId DESC;

            DECLARE @vPayrollDebt DECIMAL(10,2) = NULL, @vDeclExp DECIMAL(10,2) = NULL, @vDeclDebt DECIMAL(10,2) = NULL, @vMaxInst DECIMAL(10,2) = NULL, @vPayIncPct DECIMAL(9,2) = NULL, @vPayCapPct DECIMAL(9,2) = NULL, @vProfilePts INT = NULL, @vRulesVer NVARCHAR(32) = NULL;
            SELECT TOP 1
                @vPayrollDebt = TRY_CONVERT(DECIMAL(10,2), payrollDebtMonthly),
                @vDeclExp = TRY_CONVERT(DECIMAL(10,2), declaredExpensesMonthly),
                @vDeclDebt = TRY_CONVERT(DECIMAL(10,2), declaredDebtMonthly),
                @vMaxInst = TRY_CONVERT(DECIMAL(10,2), maxInstallmentMonthly),
                @vPayIncPct = TRY_CONVERT(DECIMAL(9,2), paymentToIncomePct),
                @vPayCapPct = TRY_CONVERT(DECIMAL(9,2), paymentToCapacityPct),
                @vProfilePts = TRY_CONVERT(INT, profilePoints),
                @vRulesVer = capacityRulesVersion
            FROM dbo.customerCapacityAssessments
            WHERE clientId = @vClientId AND companyId = @companyId
            ORDER BY assessmentId DESC;

            DECLARE @vPriorPaid INT = 0, @vPriorLate INT = 0;
            SELECT @vPriorPaid = ISNULL(SUM(CASE WHEN loanStatus IN ('paid', 'Paid', 'paid_off') THEN 1 ELSE 0 END), 0),
                   @vPriorLate = ISNULL(SUM(priorLatePayments), 0)
            FROM dbo.loans
            WHERE clientId = @vClientId AND companyId = @companyId AND loanId <> @loanId;

            INSERT INTO dbo.loanRiskSnapshots (
                companyId, loanId, clientId, principalMXN, monthlyRatePct, termMonths, paymentFrequency,
                installmentMXN, installmentMonthlyMXN, verifiedMonthlyIncomeMXN, incomeSource, payFrequency,
                payrollDebtMonthlyMXN, declaredExpensesMonthlyMXN, declaredDebtMonthlyMXN, maxInstallmentMonthlyMXN,
                paymentToIncomePct, paymentToCapacityPct, profilePoints, verifiedItemsJson, priorLoansPaid,
                priorLatePayments, capacityRulesVersion, snapshotAt, created_At
            )
            VALUES (
                @companyId, @loanId, @vClientId, ISNULL(@vPrincipal, 0), ISNULL(@vMonthlyRate, 0), ISNULL(@vTerm, 1), ISNULL(@vPayFreq, 'monthly'),
                ISNULL(@vInstallment, 0), ISNULL(@vInstallmentMonthly, 0), @vIncMonthly, @vIncSource, @vPayFreqInc,
                @vPayrollDebt, @vDeclExp, @vDeclDebt, @vMaxInst, @vPayIncPct, @vPayCapPct, @vProfilePts, NULL, ISNULL(@vPriorPaid, 0),
                ISNULL(@vPriorLate, 0), @vRulesVer, GETDATE(), GETDATE()
            );

            SELECT ISNULL(
                (SELECT loanRiskSnapshotId, companyId, loanId, clientId, principalMXN, monthlyRatePct, termMonths, paymentFrequency, installmentMXN, installmentMonthlyMXN, verifiedMonthlyIncomeMXN, incomeSource, payFrequency, payrollDebtMonthlyMXN, declaredExpensesMonthlyMXN, declaredDebtMonthlyMXN, maxInstallmentMonthlyMXN, paymentToIncomePct, paymentToCapacityPct, profilePoints, verifiedItemsJson, priorLoansPaid, priorLatePayments, capacityRulesVersion, CONVERT(NVARCHAR, snapshotAt, 127) AS snapshotAt
                 FROM dbo.loanRiskSnapshots
                 WHERE loanId = @loanId AND companyId = @companyId
                 FOR JSON PATH, WITHOUT_ARRAY_WRAPPER),
                'null'
            ) AS [jsonResult];

            COMMIT TRANSACTION;
        END TRY
        BEGIN CATCH
            IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
            SELECT (SELECT 'Error interno' AS error, 'INTERNAL' AS code, ERROR_NUMBER() AS errorNumber FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) AS [jsonResult];
        END CATCH
    END

    ELSE IF @action = 'one'
    BEGIN
        SELECT ISNULL(
            (SELECT loanRiskSnapshotId, companyId, loanId, clientId, principalMXN, monthlyRatePct, termMonths, paymentFrequency, installmentMXN, installmentMonthlyMXN, verifiedMonthlyIncomeMXN, incomeSource, payFrequency, payrollDebtMonthlyMXN, declaredExpensesMonthlyMXN, declaredDebtMonthlyMXN, maxInstallmentMonthlyMXN, paymentToIncomePct, paymentToCapacityPct, profilePoints, verifiedItemsJson, priorLoansPaid, priorLatePayments, capacityRulesVersion, CONVERT(NVARCHAR, snapshotAt, 127) AS snapshotAt
             FROM dbo.loanRiskSnapshots
             WHERE loanId = @loanId AND companyId = @companyId
             FOR JSON PATH, WITHOUT_ARRAY_WRAPPER),
            'null'
        ) AS [jsonResult];
    END

    ELSE IF @action = 'dataset'
    BEGIN
        SELECT ISNULL(
            (SELECT 
                s.loanRiskSnapshotId, s.companyId, s.loanId, s.clientId, s.principalMXN, s.monthlyRatePct, s.termMonths, s.paymentFrequency, s.installmentMXN, s.installmentMonthlyMXN, s.verifiedMonthlyIncomeMXN, s.incomeSource, s.payFrequency, s.payrollDebtMonthlyMXN, s.declaredExpensesMonthlyMXN, s.declaredDebtMonthlyMXN, s.maxInstallmentMonthlyMXN, s.paymentToIncomePct, s.paymentToCapacityPct, s.profilePoints, s.verifiedItemsJson, s.priorLoansPaid, s.priorLatePayments, s.capacityRulesVersion, CONVERT(NVARCHAR, s.snapshotAt, 127) AS snapshotAt,
                ISNULL(inst.installmentsDue, 0) AS installmentsDue,
                ISNULL(inst.installmentsPaidOnTime, 0) AS installmentsPaidOnTime,
                ISNULL(inst.installmentsLate, 0) AS installmentsLate,
                ISNULL(inst.maxDaysLate, 0) AS maxDaysLate,
                CASE WHEN LOWER(ISNULL(l.loanStatus, '')) IN ('paid', 'paid_off') THEN 1 ELSE 0 END AS isClosed,
                CASE WHEN inst.hasDefault > 0 THEN 1 ELSE 0 END AS defaulted
             FROM dbo.loanRiskSnapshots s
             INNER JOIN dbo.loans l ON s.loanId = l.loanId AND s.companyId = l.companyId
             OUTER APPLY (
                 SELECT 
                     SUM(CASE WHEN dueDate <= GETDATE() THEN 1 ELSE 0 END) AS installmentsDue,
                     SUM(CASE WHEN paidAt IS NOT NULL AND paidAt <= DATEADD(day, 1, dueDate) THEN 1 ELSE 0 END) AS installmentsPaidOnTime,
                     SUM(CASE WHEN paidAt IS NOT NULL AND paidAt > DATEADD(day, 1, dueDate) THEN 1 ELSE 0 END) AS installmentsLate,
                     MAX(CASE WHEN paidAt IS NOT NULL AND paidAt > dueDate THEN DATEDIFF(day, dueDate, paidAt) WHEN paidAt IS NULL AND dueDate < GETDATE() THEN DATEDIFF(day, dueDate, GETDATE()) ELSE 0 END) AS maxDaysLate,
                     SUM(CASE WHEN paidAt IS NULL AND DATEDIFF(day, dueDate, GETDATE()) > 90 THEN 1 WHEN paidAt IS NOT NULL AND DATEDIFF(day, dueDate, paidAt) > 90 THEN 1 ELSE 0 END) AS hasDefault
                 FROM dbo.loanInstallments li
                 WHERE li.loanId = s.loanId
             ) inst
             WHERE s.companyId = @companyId 
               AND (@fromDate IS NULL OR s.created_At >= TRY_CONVERT(DATETIME, @fromDate))
             FOR JSON PATH),
            '[]'
        ) AS [jsonResult];
    END
END
GO
