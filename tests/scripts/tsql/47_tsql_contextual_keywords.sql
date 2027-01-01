-- Words T-SQL uses as keywords but does not reserve, as keywords and as names.
CREATE TABLE dbo.Plans (
    Try INT NULL,
    Catch INT NULL,
    Target INT NULL,
    Source INT NULL,
    Level INT NULL,
    Day INT NULL,
    Next INT NULL,
    Matched INT NULL,
    Range INT NULL,
    Output INT NULL
);
GO

CREATE PROCEDURE dbo.usp_MergePlans
    @Level INT,
    @Changed INT OUTPUT
AS
BEGIN
    SET NOCOUNT, XACT_ABORT ON;
    SET TRANSACTION ISOLATION LEVEL READ COMMITTED;

    BEGIN TRY
        MERGE dbo.Plans AS Target
        USING dbo.NewPlans AS Source
            ON Target.Level = Source.Level
        WHEN MATCHED AND Source.Matched = 1 THEN
            UPDATE SET Target.Day = DATEADD(DAY, 1, Source.Day), Target.Next = Source.Next
        WHEN NOT MATCHED BY TARGET THEN
            INSERT (Level, Day, Next) VALUES (Source.Level, Source.Day, Source.Next)
        WHEN NOT MATCHED BY SOURCE THEN
            DELETE
        OUTPUT $action, inserted.Level, deleted.Level;
        SET @Changed = @@ROWCOUNT;
    END TRY
    BEGIN CATCH
        THROW;
    END CATCH

    SELECT p.Try, p.Catch, p.Output,
        CASE p.Level WHEN Matched THEN 1 ELSE 0 END AS Flag,
        SUM(p.Day) OVER (PARTITION BY p.Target ORDER BY p.Next
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS Running
    FROM dbo.Plans AS p
    CROSS APPLY (SELECT MAX(Next) AS Apply FROM dbo.Plans) AS x
    WHERE Range BETWEEN 1 AND 5 AND p.Level = @Level
    ORDER BY p.Day OFFSET 0 ROWS FETCH NEXT 10 ROWS ONLY;
END
GO
