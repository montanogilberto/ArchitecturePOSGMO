IF NOT EXISTS (SELECT * FROM sys.tables WHERE name = 'notificationAudiences')
CREATE TABLE [dbo].[notificationAudiences] (
    notificationAudienceId  INT IDENTITY(1,1) NOT NULL,
    companyId               INT NOT NULL,
    pushNotificationId      INT NOT NULL,
    audience                NVARCHAR(20) NOT NULL,
    excludeUserId           INT NULL,
    created_At              DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME(),
    updated_at              DATETIME2 NULL,
    CONSTRAINT PK_notificationAudiences PRIMARY KEY CLUSTERED (notificationAudienceId ASC),
    CONSTRAINT FK_notificationAudiences_pushNotifications FOREIGN KEY (pushNotificationId) REFERENCES dbo.pushNotifications(pushNotificationId),
    CONSTRAINT UQ_notificationAudiences_CompanyId_PushNotificationId UNIQUE NONCLUSTERED (companyId, pushNotificationId),
    CONSTRAINT CHK_notificationAudiences_Audience CHECK (audience IN ('borrower','lender','juridical'))
);
GO

IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'IX_notificationAudiences_companyId' AND object_id = OBJECT_ID('dbo.notificationAudiences'))
CREATE NONCLUSTERED INDEX IX_notificationAudiences_companyId ON dbo.notificationAudiences (companyId);
GO

IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'IX_notificationAudiences_pushNotificationId' AND object_id = OBJECT_ID('dbo.notificationAudiences'))
CREATE NONCLUSTERED INDEX IX_notificationAudiences_pushNotificationId ON dbo.notificationAudiences (pushNotificationId);
GO

IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'IX_notificationAudiences_audience' AND object_id = OBJECT_ID('dbo.notificationAudiences'))
CREATE NONCLUSTERED INDEX IX_notificationAudiences_audience ON dbo.notificationAudiences (audience);
GO

IF NOT EXISTS (SELECT * FROM sys.indexes WHERE name = 'IX_notificationAudiences_companyId_audience' AND object_id = OBJECT_ID('dbo.notificationAudiences'))
CREATE NONCLUSTERED INDEX IX_notificationAudiences_companyId_audience ON dbo.notificationAudiences (companyId, audience);
GO
CREATE OR ALTER PROCEDURE [dbo].[sp_notificationAudiences]
    @pjsonfile NVARCHAR(MAX)
AS
BEGIN
    SET NOCOUNT ON;
    BEGIN TRY
        DECLARE @action           NVARCHAR(40) = JSON_VALUE(@pjsonfile, '$.notificationAudiences[0].action');
        DECLARE @companyId          INT          = JSON_VALUE(@pjsonfile, '$.notificationAudiences[0].companyId');
        DECLARE @pushNotificationId INT          = JSON_VALUE(@pjsonfile, '$.notificationAudiences[0].pushNotificationId');
        DECLARE @audience           NVARCHAR(20) = JSON_VALUE(@pjsonfile, '$.notificationAudiences[0].audience');
        DECLARE @excludeUserId      INT          = JSON_VALUE(@pjsonfile, '$.notificationAudiences[0].excludeUserId');

        IF @action = 'upsert'
        BEGIN
            BEGIN TRANSACTION;

            -- PRD Hint: verify pushNotifications row exists with the same companyId
            IF NOT EXISTS (SELECT 1 FROM dbo.pushNotifications WHERE pushNotificationId = @pushNotificationId AND companyId = @companyId)
            BEGIN
                ROLLBACK TRANSACTION;
                SELECT '{"error":"notification_not_found"}' AS [jsonResult];
                RETURN;
            END

            MERGE dbo.notificationAudiences AS target
            USING (SELECT
                       @companyId AS companyId,
                       @pushNotificationId AS pushNotificationId,
                       @audience AS audience,
                       @excludeUserId AS excludeUserId
                   ) AS source
            ON (target.companyId = source.companyId AND target.pushNotificationId = source.pushNotificationId)
            WHEN MATCHED THEN
                UPDATE SET
                    audience = source.audience,
                    excludeUserId = source.excludeUserId,
                    updated_at = SYSUTCDATETIME()
            WHEN NOT MATCHED THEN
                INSERT (companyId, pushNotificationId, audience, excludeUserId, created_At)
                VALUES (source.companyId, source.pushNotificationId, source.audience, source.excludeUserId, SYSUTCDATETIME());

            DECLARE @newNotificationAudienceId INT;
            SET @newNotificationAudienceId = ISNULL(
                (SELECT notificationAudienceId FROM dbo.notificationAudiences WHERE companyId = @companyId AND pushNotificationId = @pushNotificationId),
                SCOPE_IDENTITY()
            );

            SELECT (SELECT 'success' AS status, @newNotificationAudienceId AS notificationAudienceId FOR JSON PATH, WITHOUT_ARRAY_WRAPPER) AS [jsonResult];

            COMMIT TRANSACTION;
        END
        ELSE
        BEGIN
            SELECT '{"error":"unsupported_action"}' AS [jsonResult];
        END
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0
            ROLLBACK TRANSACTION;
        SELECT '{"error":"' + REPLACE(ERROR_MESSAGE(), '"', '') + '"}' AS [jsonResult];
    END CATCH
END;
GO