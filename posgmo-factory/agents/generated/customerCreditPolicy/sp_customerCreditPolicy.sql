IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'customerCreditPolicys')
BEGIN
    CREATE TABLE [dbo].[customerCreditPolicys] (
        customerCreditPolicyId    INT IDENTITY(1,1) NOT NULL,
        companyId                 INT NOT NULL,
        policyCode                NVARCHAR(30) NOT NULL,
        name                      NVARCHAR(100) NOT NULL,
        policyDescription         NVARCHAR(500) NULL,
        isActive                  BIT NOT NULL,
        createdByUserId           INT NOT NULL,
        created_At                DATETIME2(3) NOT NULL DEFAULT GETUTCDATE(),
        updated_at                DATETIME2(3) NULL,
        CONSTRAINT PK_customerCreditPolicys PRIMARY KEY CLUSTERED (customerCreditPolicyId ASC)
    );

    ALTER TABLE dbo.customerCreditPolicys ADD CONSTRAINT FK_customerCreditPolicys_companies FOREIGN KEY (companyId) REFERENCES dbo.companies(companyId);

    ALTER TABLE dbo.customerCreditPolicys ADD CONSTRAINT UQ_customerCreditPolicys_CompanyId_PolicyCode UNIQUE (companyId, policyCode);

    CREATE NONCLUSTERED INDEX IX_customerCreditPolicys_CompanyId ON dbo.customerCreditPolicys (companyId);

    CREATE NONCLUSTERED INDEX IX_customerCreditPolicys_IsActive ON dbo.customerCreditPolicys (isActive);
END;
GO
CREATE OR ALTER PROCEDURE [dbo].[sp_customerCreditPolicys]
    @pjsonfile NVARCHAR(MAX)
AS
BEGIN
    SET NOCOUNT ON;
    BEGIN TRY

    DECLARE @action                 NVARCHAR(40) = JSON_VALUE(@pjsonfile, '$.customerCreditPolicys[0].action');
    DECLARE @companyId              INT          = JSON_VALUE(@pjsonfile, '$.customerCreditPolicys[0].companyId');
    DECLARE @customerCreditPolicyId INT          = JSON_VALUE(@pjsonfile, '$.customerCreditPolicys[0].customerCreditPolicyId');

    IF @action = 'create'
    BEGIN
        DECLARE @policyCode         NVARCHAR(30)  = JSON_VALUE(@pjsonfile, '$.customerCreditPolicys[0].policyCode');
        DECLARE @name               NVARCHAR(100) = JSON_VALUE(@pjsonfile, '$.customerCreditPolicys[0].name');
        DECLARE @policyDescription  NVARCHAR(500) = JSON_VALUE(@pjsonfile, '$.customerCreditPolicys[0].policyDescription');
        DECLARE @isActive           BIT           = JSON_VALUE(@pjsonfile, '$.customerCreditPolicys[0].isActive');
        DECLARE @createdByUserId    INT           = JSON_VALUE(@pjsonfile, '$.customerCreditPolicys[0].createdByUserId');

        IF EXISTS (SELECT 1 FROM dbo.customerCreditPolicys WHERE companyId = @companyId AND policyCode = @policyCode AND isActive = 1)
        BEGIN
            SELECT '{"error":"A policy with this code already exists for the company."}' AS [jsonResult];
            RETURN;
        END;

        BEGIN TRANSACTION;

        INSERT INTO dbo.customerCreditPolicys (
            companyId,
            policyCode,
            name,
            policyDescription,
            isActive,
            createdByUserId
        )
        VALUES (
            @companyId,
            @policyCode,
            @name,
            @policyDescription,
            ISNULL(@isActive, 1), -- Default to active if not provided
            @createdByUserId
        );

        DECLARE @newId INT = SCOPE_IDENTITY();

        COMMIT TRANSACTION;

        SELECT (
            SELECT
                customerCreditPolicyId,
                companyId,
                policyCode,
                name,
                ISNULL(policyDescription, '') AS policyDescription,
                isActive,
                createdByUserId,
                CONVERT(NVARCHAR, created_At, 127) AS created_At,
                ISNULL(CONVERT(NVARCHAR, updated_at, 127), '') AS updated_at
            FROM dbo.customerCreditPolicys WHERE customerCreditPolicyId = @newId
            FOR JSON PATH, WITHOUT_ARRAY_WRAPPER
        ) AS [jsonResult];
    END

    ELSE IF @action = 'deactivate'
    BEGIN
        IF @customerCreditPolicyId IS NULL
        BEGIN
            SELECT '{"error":"customerCreditPolicyId is required for deactivation."}' AS [jsonResult];
            RETURN;
        END;

        BEGIN TRANSACTION;

        UPDATE dbo.customerCreditPolicys
        SET
            isActive = 0,
            updated_at = GETUTCDATE()
        WHERE
            customerCreditPolicyId = @customerCreditPolicyId AND companyId = @companyId;

        COMMIT TRANSACTION;

        SELECT (
            SELECT @customerCreditPolicyId AS customerCreditPolicyId, 'deactivated' AS status
            FOR JSON PATH, WITHOUT_ARRAY_WRAPPER
        ) AS [jsonResult];
    END

    ELSE IF @action = 'list'
    BEGIN
        SELECT ISNULL(
            (SELECT
                customerCreditPolicyId,
                companyId,
                policyCode,
                name,
                ISNULL(policyDescription, '') AS policyDescription,
                isActive,
                createdByUserId,
                CONVERT(NVARCHAR, created_At, 127) AS created_At,
                ISNULL(CONVERT(NVARCHAR, updated_at, 127), '') AS updated_at
             FROM dbo.customerCreditPolicys
             WHERE companyId = @companyId
             ORDER BY created_At DESC
             FOR JSON PATH),
            '[]'
        ) AS [jsonResult];
    END

    ELSE IF @action = 'one'
    BEGIN
        IF @customerCreditPolicyId IS NULL
        BEGIN
            SELECT '{"error":"customerCreditPolicyId is required to fetch a single policy."}' AS [jsonResult];
            RETURN;
        END;

        SELECT ISNULL(
            (SELECT
                customerCreditPolicyId,
                companyId,
                policyCode,
                name,
                ISNULL(policyDescription, '') AS policyDescription,
                isActive,
                createdByUserId,
                CONVERT(NVARCHAR, created_At, 127) AS created_At,
                ISNULL(CONVERT(NVARCHAR, updated_at, 127), '') AS updated_at
             FROM dbo.customerCreditPolicys
             WHERE customerCreditPolicyId = @customerCreditPolicyId AND companyId = @companyId
             FOR JSON PATH, WITHOUT_ARRAY_WRAPPER),
            'null'
        ) AS [jsonResult];
    END

    ELSE
    BEGIN
        SELECT '{"error":"Invalid action specified."}' AS [jsonResult];
    END;

    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0
            ROLLBACK TRANSACTION;
        SELECT '{"error":"' + ERROR_MESSAGE() + '"}' AS [jsonResult];
    END CATCH;
END;
GO
-- Feature registration
IF NOT EXISTS (SELECT 1 FROM dbo.uiFeatures WHERE featureCode = 'customerCreditPolicys')
BEGIN
    INSERT INTO dbo.uiFeatures (featureCode, displayName, moduleCode, active, label, section, icon, route, sortOrder)
    VALUES ('customerCreditPolicys', 'Políticas de Crédito', 'customerCreditPolicy', 1, 'Políticas de Crédito', 'Administración', 'documentOutline', '/admin/customerCreditPolicys', 100);
END;
GO