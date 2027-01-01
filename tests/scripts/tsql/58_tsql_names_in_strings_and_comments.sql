-- Customers are loaded nightly by LoadCustomers
/* harmless remark */
SELECT c.Region, 'Customers' AS SourceTable, 'plain text' AS Remark -- Region of the customer
FROM dbo.Customers AS c; -- also harmless

/* Customers /* nested: Region */ end */
EXEC sp_rename 'dbo.Customers.Region', 'SalesRegion', 'COLUMN';
IF OBJECT_ID('dbo.LoadCustomers') IS NOT NULL -- drop it first
    DROP PROCEDURE dbo.LoadCustomers;
