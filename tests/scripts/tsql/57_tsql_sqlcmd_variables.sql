:setvar DatabaseName SalesDB
:setvar DataPath "C:\Customer's Data\"
:r .\Customers\Setup.sql
:on error exit
GO
USE [$(DatabaseName)];
GO
CREATE TABLE $(DatabaseName).dbo.Customers (CustomerId INT NOT NULL);
SELECT c.CustomerId FROM [$(DatabaseName)].dbo.Customers AS c;
SELECT a.Id FROM $(DatabaseName)_Archive.dbo.Customers AS a;
PRINT N'Files are in $(DataPath)';
PRINT 'not a directive:
:setvar Hidden Value';
GO
