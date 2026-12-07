IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'customerProfileScores')
CREATE TABLE [dbo].[customerProfileScores] (
    customerProfileScoreId      INT IDENTITY(1,1) NOT NULL,
    companyId                   INT NOT NULL,
    clientId                    INT NOT NULL,
    verifiedPoints              INT NOT NULL CHECK (verifiedPoints >= 0),
    applicablePoints            INT NOT NULL CHECK (applicablePoints >= 0),
    completionPct               DECIMAL(9,6) NULL,
    coveragePct                 DECIMAL(9,6) NOT NULL CHECK (coveragePct >= 0.0 AND coveragePct <= 100.0),
    componentsJson              NVARCHAR(MAX) NOT NULL,
    inputsHash                  NVARCHAR(64) NOT NULL,
    customerCreditPolicyVersionId INT NOT NULL,
    computedAt                  DATETIME2 NOT NULL,
    created_At                  DATETIME2 NOT NULL DEFAULT GETUTCDATE(),
    updated_at                  DATETIME2 NULL,
    CONSTRAINT PK_customerProfileScores PRIMARY KEY CLUSTERED (customerProfileScoreId ASC),
    CONSTRAINT FK_customerProfileScores_companies FOREIGN KEY (companyId) REFERENCES dbo.companies (companyId),
    CONSTRAINT FK_customerProfileScores_clients FOREIGN KEY (clientId) REFERENCES dbo.clients (clientId),
    CONSTRAINT FK_customerProfileScores_customerCreditPolicyVersions FOREIGN KEY (customerCreditPolicyVersionId) REFERENCES dbo.customerCreditPolicyVersions (customerCreditPolicyVersionId),
    CONSTRAINT CK_customerProfileScores_Points_Order CHECK (verifiedPoints <= applicablePoints)
);
GO

IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'IX_customerProfileScores_companyId' AND object_id = OBJECT_ID('dbo.customerProfileScores'))
CREATE NONCLUSTERED INDEX IX_customerProfileScores_companyId ON dbo.customerProfileScores (companyId);
GO

IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'IX_customerProfileScores_clientId' AND object_id = OBJECT_ID('dbo.customerProfileScores'))
CREATE NONCLUSTERED INDEX IX_customerProfileScores_clientId ON dbo.customerProfileScores (clientId);
GO

IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'IX_customerProfileScores_customerCreditPolicyVersionId' AND object_id = OBJECT_ID('dbo.customerProfileScores'))
CREATE NONCLUSTERED INDEX IX_customerProfileScores_customerCreditPolicyVersionId ON dbo.customerProfileScores (customerCreditPolicyVersionId);
GO

IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'IX_customerProfileScores_inputsHash' AND object_id = OBJECT_ID('dbo.customerProfileScores'))
CREATE NONCLUSTERED INDEX IX_customerProfileScores_inputsHash ON dbo.customerProfileScores (inputsHash);
GO

IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'IX_customerProfileScores_companyId_clientId_customerCreditPolicyVersionId_inputsHash' AND object_id = OBJECT_ID('dbo.customerProfileScores'))
CREATE NONCLUSTERED INDEX IX_customerProfileScores_companyId_clientId_customerCreditPolicyVersionId_inputsHash ON dbo.customerProfileScores (companyId, clientId, customerCreditPolicyVersionId, inputsHash);
GO

CREATE OR ALTER PROCEDURE [dbo].[sp_customerProfileScores]
    @pjsonfile NVARCHAR(MAX)
AS
BEGIN
    SET NOCOUNT ON;
    BEGIN TRY

    DECLARE @action                     NVARCHAR(40)  = JSON_VALUE(@pjsonfile, '$.customerProfileScores[0].action');
    DECLARE @companyId                  INT           = JSON_VALUE(@pjsonfile, '$.customerProfileScores[0].companyId');
    DECLARE @clientId                   INT           = JSON_VALUE(@pjsonfile, '$.customerProfileScores[0].clientId');
    DECLARE @customerProfileScoreId     INT           = JSON_VALUE(@pjsonfile, '$.customerProfileScores[0].customerProfileScoreId');
    DECLARE @customerCreditPolicyVersionId INT        = JSON_VALUE(@pjsonfile, '$.customerProfileScores[0].customerCreditPolicyVersionId');

    IF @action = 'compute'
    BEGIN
        DECLARE @verifiedPoints         INT           = JSON_VALUE(@pjsonfile, '$.customerProfileScores[0].verifiedPoints');
        DECLARE @applicablePoints       INT           = JSON_VALUE(@pjsonfile, '$.customerProfileScores[0].applicablePoints');
        DECLARE @completionPct          DECIMAL(9,6)  = JSON_VALUE(@pjsonfile, '$.customerProfileScores[0].completionPct');
        DECLARE @coveragePct            DECIMAL(9,6)  = JSON_VALUE(@pjsonfile, '$.customerProfileScores[0].coveragePct');
        DECLARE @componentsJson         NVARCHAR(MAX) = JSON_VALUE(@pjsonfile, '$.customerProfileScores[0].componentsJson');
        DECLARE @inputsHash             NVARCHAR(64)  = JSON_VALUE(@pjsonfile, '$.customerProfileScores[0].inputsHash');
        DECLARE @computedAt             DATETIME2     = GETUTCDATE();

        IF @companyId IS NULL OR @clientId IS NULL OR @customerCreditPolicyVersionId IS NULL OR @inputsHash IS NULL
        BEGIN
             SELECT (SELECT 'Missing required parameters for compute' AS error, 'VALIDATION' AS code FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) AS [jsonResult];
             RETURN;
        END;

        BEGIN TRANSACTION;

        -- Deduplication logic: if same inputsHash exists, return it instead of inserting
        DECLARE @existingId INT;
        SELECT TOP 1 @existingId = customerProfileScoreId
        FROM dbo.customerProfileScores WITH (UPDLOCK, HOLDLOCK)
        WHERE companyId = @companyId
          AND clientId = @clientId
          AND customerCreditPolicyVersionId = @customerCreditPolicyVersionId
          AND inputsHash = @inputsHash;

        IF @existingId IS NOT NULL
        BEGIN
            SELECT (
                SELECT
                    customerProfileScoreId,
                    companyId,
                    clientId,
                    verifiedPoints,
                    applicablePoints,
                    ISNULL(completionPct, 0.0) AS completionPct,
                    coveragePct,
                    componentsJson,
                    inputsHash,
                    customerCreditPolicyVersionId,
                    CONVERT(NVARCHAR, computedAt, 127) AS computedAt,
                    CONVERT(NVARCHAR, created_At, 127) AS created_At,
                    ISNULL(CONVERT(NVARCHAR, updated_at, 127), '') AS updated_at
                FROM dbo.customerProfileScores
                WHERE customerProfileScoreId = @existingId
                FOR JSON PATH, WITHOUT_ARRAY_WRAPPER
            ) AS [jsonResult];
        END
        ELSE
        BEGIN
            INSERT INTO dbo.customerProfileScores (
                companyId, clientId, verifiedPoints, applicablePoints, completionPct,
                coveragePct, componentsJson, inputsHash, customerCreditPolicyVersionId, computedAt, created_At
            )
            VALUES (
                @companyId, @clientId, @verifiedPoints, @applicablePoints, @completionPct,
                @coveragePct, @componentsJson, @inputsHash, @customerCreditPolicyVersionId, @computedAt, GETUTCDATE()
            );

            DECLARE @newId INT = SCOPE_IDENTITY();

            SELECT (
                SELECT
                    customerProfileScoreId,
                    companyId,
                    clientId,
                    verifiedPoints,
                    applicablePoints,
                    ISNULL(completionPct, 0.0) AS completionPct,
                    coveragePct,
                    componentsJson,
                    inputsHash,
                    customerCreditPolicyVersionId,
                    CONVERT(NVARCHAR, computedAt, 127) AS computedAt,
                    CONVERT(NVARCHAR, created_At, 127) AS created_At,
                    ISNULL(CONVERT(NVARCHAR, updated_at, 127), '') AS updated_at
                FROM dbo.customerProfileScores
                WHERE customerProfileScoreId = @newId
                FOR JSON PATH, WITHOUT_ARRAY_WRAPPER
            ) AS [jsonResult];
        END;

        COMMIT TRANSACTION;
    END

    ELSE IF @action = 'latest'
    BEGIN
        IF @companyId IS NULL OR @clientId IS NULL
        BEGIN
             SELECT (SELECT 'Missing companyId or clientId for latest action' AS error, 'VALIDATION' AS code FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) AS [jsonResult];
             RETURN;
        END;

        SELECT ISNULL(
            (SELECT TOP 1
                customerProfileScoreId,
                companyId,
                clientId,
                verifiedPoints,
                applicablePoints,
                ISNULL(completionPct, 0.0) AS completionPct,
                coveragePct,
                componentsJson,
                inputsHash,
                customerCreditPolicyVersionId,
                CONVERT(NVARCHAR, computedAt, 127) AS computedAt,
                CONVERT(NVARCHAR, created_At, 127) AS created_At,
                ISNULL(CONVERT(NVARCHAR, updated_at, 127), '') AS updated_at
            FROM dbo.customerProfileScores
            WHERE companyId = @companyId AND clientId = @clientId
            ORDER BY computedAt DESC
            FOR JSON PATH, WITHOUT_ARRAY_WRAPPER),
            'null'
        ) AS [jsonResult];
    END

    ELSE IF @action = 'list'
    BEGIN
        IF @companyId IS NULL OR @clientId IS NULL
        BEGIN
             SELECT (SELECT 'Missing companyId or clientId for list action' AS error, 'VALIDATION' AS code FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) AS [jsonResult];
             RETURN;
        END;

        SELECT ISNULL(
            (SELECT
                customerProfileScoreId,
                companyId,
                clientId,
                verifiedPoints,
                applicablePoints,
                ISNULL(completionPct, 0.0) AS completionPct,
                coveragePct,
                componentsJson,
                inputsHash,
                customerCreditPolicyVersionId,
                CONVERT(NVARCHAR, computedAt, 127) AS computedAt,
                CONVERT(NVARCHAR, created_At, 127) AS created_At,
                ISNULL(CONVERT(NVARCHAR, updated_at, 127), '') AS updated_at
            FROM dbo.customerProfileScores
            WHERE companyId = @companyId AND clientId = @clientId
            ORDER BY computedAt DESC
            FOR JSON PATH),
            '[]'
        ) AS [jsonResult];
    END

    ELSE IF @action = 'one'
    BEGIN
        IF @companyId IS NULL OR @customerProfileScoreId IS NULL
        BEGIN
             SELECT (SELECT 'Missing companyId or customerProfileScoreId for one action' AS error, 'VALIDATION' AS code FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) AS [jsonResult];
             RETURN;
        END;

        SELECT ISNULL(
            (SELECT
                customerProfileScoreId,
                companyId,
                clientId,
                verifiedPoints,
                applicablePoints,
                ISNULL(completionPct, 0.0) AS completionPct,
                coveragePct,
                componentsJson,
                inputsHash,
                customerCreditPolicyVersionId,
                CONVERT(NVARCHAR, computedAt, 127) AS computedAt,
                CONVERT(NVARCHAR, created_At, 127) AS created_At,
                ISNULL(CONVERT(NVARCHAR, updated_at, 127), '') AS updated_at
            FROM dbo.customerProfileScores
            WHERE customerProfileScoreId = @customerProfileScoreId AND companyId = @companyId
            FOR JSON PATH, WITHOUT_ARRAY_WRAPPER),
            'null'
        ) AS [jsonResult];
    END

    ELSE
    BEGIN
        SELECT (SELECT 'Invalid action specified' AS error, 'VALIDATION' AS code FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) AS [jsonResult];
    END;

    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
        SELECT (SELECT 'Error interno' AS error, 'INTERNAL' AS code, ERROR_NUMBER() AS errorNumber
                FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) AS [jsonResult];
    END CATCH
END;
GO
-- feature_registration content (placeholder: this should be provided by feature_registry stage)
-- INSERT INTO dbo.uiFeatures (featureCode, displayName, moduleCode, active, label, section, icon, route, sortOrder) VALUES ('customerProfileScores', 'Customer Profile Scores', 'customerProfileScore', 1, 'Customer Profile Scores', 'Clients', 'ribbonOutline', '/customerProfileScores', 100);