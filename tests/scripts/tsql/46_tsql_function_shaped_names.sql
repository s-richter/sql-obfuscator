-- Tables, CTEs, columns and functions named like built-in functions, next to the built-ins.
CREATE TABLE dbo.Log (LogId INT NOT NULL, Rank INT NULL, Deleted BIT NOT NULL, Replace VARCHAR(20) NULL);
CREATE INDEX IX_Log_Rank ON Log (Rank);

INSERT INTO Log (LogId, Rank, Deleted) VALUES (1, 2, 0);
INSERT Log (LogId, Rank, Deleted) VALUES (2, LEN('ab'), 1);

WITH Rank (LogId, Position) AS (
    SELECT LogId, RANK() OVER (ORDER BY LogId) FROM Log
), Translate (LogId) AS (
    SELECT LogId FROM Rank
)
SELECT r.LogId, LOG(r.Position) AS Log, dbo.Format(r.Position) AS Formatted,
    FORMAT(r.Position, 'N0') AS Replace
FROM Rank AS r
JOIN Translate AS t ON t.LogId = r.LogId
JOIN Log (NOLOCK) ON Log.LogId = r.LogId
WHERE Log.Deleted = 0;

UPDATE Log SET Deleted = 1, Rank = ABS(Rank)
OUTPUT deleted.Deleted, inserted.Deleted
WHERE Deleted = 0;
