-- An orchestrator: it only calls other procedures, so extraction finds no loads of its own.
CREATE PROCEDURE dbo.usp_nightly_load
AS
BEGIN
    DECLARE @today DATE = CAST(GETDATE() AS DATE);
    EXEC dbo.usp_load_dim_customer;
    EXEC dbo.usp_load_fact_orders @load_date = @today;
END
GO
