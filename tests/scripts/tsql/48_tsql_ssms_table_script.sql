USE [SalesDB]
GO
/****** Object:  Table [dbo].[Customers]    Script Date: 01/10/2026 09:15:00 ******/
SET ANSI_NULLS ON
GO
SET QUOTED_IDENTIFIER ON
GO
CREATE TABLE [dbo].[Customers](
	[CustomerId] [int] IDENTITY(1,1) NOT NULL,
	[Customer Name] [nvarchar](200) NOT NULL,
	[Order] [int] NULL,
	[Date] [date] NULL,
	[int] [varchar](max) NULL,
	[CreditLimit] [decimal](18, 2) NULL,
	[Contact] [dbo].[EmailAddress] NULL,
 CONSTRAINT [PK_Customers] PRIMARY KEY CLUSTERED 
(
	[CustomerId] ASC
)WITH (PAD_INDEX = OFF, STATISTICS_NORECOMPUTE = OFF, IGNORE_DUP_KEY = OFF, ALLOW_ROW_LOCKS = ON, ALLOW_PAGE_LOCKS = ON) ON [PRIMARY]
) ON [PRIMARY] TEXTIMAGE_ON [PRIMARY]
GO
ALTER TABLE [dbo].[Customers] ADD  CONSTRAINT [DF_Customers_Date]  DEFAULT (getdate()) FOR [Date]
GO
ALTER TABLE [dbo].[Customers]  WITH CHECK ADD  CONSTRAINT [FK_Customers_Regions] FOREIGN KEY([Order])
REFERENCES [dbo].[Regions] ([Primary])
GO
ALTER TABLE [dbo].[Customers] CHECK CONSTRAINT [FK_Customers_Regions]
GO
EXEC sys.sp_addextendedproperty @name=N'MS_Description', @value=N'Customers of the sales team' , @level0type=N'SCHEMA',@level0name=N'dbo', @level1type=N'TABLE',@level1name=N'Customers'
GO
